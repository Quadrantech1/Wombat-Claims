from IPython.display import display


RAPID_OCR = None


def run_preprocessing():
    """Run the original notebook preprocessing cells and return their namespace."""
    # 2. LOCAL INPUT / OUTPUT CONFIGURATION
    
    from pathlib import Path
    import re, json, time, hashlib, logging, shutil
    import copy
    
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    import pandas as pd
    import pymupdf as fitz
    from PIL import Image
    
    # Run the notebook with the VS Code workspace folder as the working directory.
    ROOT = Path.cwd()
    INPUT_DIR = ROOT / "inputs"
    OUTPUT_DIR = ROOT / "outputs"
    SAVE_RAW_OCR = False
    RAW_DIR = OUTPUT_DIR / "raw_ocr"
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s"
    )
    logger = logging.getLogger("orca-line-items")
    
    SUPPORTED_EXTENSIONS = {
        ".pdf", ".png", ".jpg", ".jpeg",
        ".tif", ".tiff", ".webp"
    }
    
    for folder in (INPUT_DIR, OUTPUT_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    
    if SAVE_RAW_OCR:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
    
    input_files = sorted(
        p for p in INPUT_DIR.rglob("*")
        if p.is_file()
        and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    
    print("ORCA BPI - INPUT INITIALIZATION")
    print("Input directory:", INPUT_DIR)
    print("Output directory:", OUTPUT_DIR)
    if SAVE_RAW_OCR:
        print("Raw OCR directory:", RAW_DIR)
    
    print("\nDocuments found:", len(input_files))
    for file in input_files:
        print(" -", file.relative_to(INPUT_DIR))
    
    if not input_files:
        raise RuntimeError(
            "No supported PDF/image documents found. "
            f"Add documents to {INPUT_DIR}."
        )
    
    print("\nInput initialization completed successfully.")
    
    def load_pages(path,dpi=200):
        pages=[]
        if path.suffix.lower()=='.pdf':
            doc=fitz.open(path)
            try:
                for n,page in enumerate(doc,1):
                    max_render_pixels = 39_000_000
                    render_scale = dpi / 72
                    requested_pixels = page.rect.width * page.rect.height * render_scale ** 2
                    downsized = requested_pixels > max_render_pixels
                    if requested_pixels > max_render_pixels:
                        render_scale *= (max_render_pixels / requested_pixels) ** 0.5
                        logger.warning(
                            "Reducing render resolution for oversized page %s (%s, page %s) to %.1f DPI.",
                            page.number + 1, path.name, n, render_scale * 72
                        )
                    pix=page.get_pixmap(matrix=fitz.Matrix(render_scale,render_scale),alpha=False)
                    img=Image.frombytes('RGB',[pix.width,pix.height],pix.samples)
                    pages.append({
                        'source_file':path.name,
                        'page_number':n,
                        'image':img,
                        'page_count':len(doc),
                        'source_path':str(path),
                        'pdf_page_index':n - 1,
                        'low_dpi_downsized':downsized,
                        'low_render_dpi':round(render_scale * 72, 1),
                    })
            finally: doc.close()
        else:
            with Image.open(path) as im: img=im.convert('RGB').copy()
            pages.append({'source_file':path.name,'page_number':1,'image':img,'page_count':1})
        return pages
    all_pages=[]
    for f in input_files:
        try: all_pages.extend(load_pages(f))
        except Exception as e: logger.exception('Cannot read %s: %s',f.name,e)

    # Repeated-page reuse: compare the stable document area while ignoring
    # browser/page-number headers and footers. This is still byte-exact on
    # the rendered region, not OCR-text similarity.
    seen_page_images = {}
    seen_page_fingerprints = {}
    for p in all_pages:
        image_hash = hashlib.sha256(p["image"].tobytes()).hexdigest()
        thumbnail = p["image"].convert("L").resize((425, 550), Image.Resampling.BILINEAR)
        thumbnail = thumbnail.crop((
            0,
            int(thumbnail.height * 0.12),
            thumbnail.width,
            int(thumbnail.height * 0.94),
        ))
        fingerprint = thumbnail.tobytes()
        p["image_hash"] = image_hash
        source_file = p["source_file"]
        key = (source_file, image_hash)
        if key in seen_page_images:
            p["duplicate_of"] = {
                "source_file": source_file,
                "page_number": seen_page_images[key],
            }
        else:
            seen_page_images[key] = p["page_number"]
            p["page_fingerprint"] = fingerprint
            for seen_page, seen_fingerprint in seen_page_fingerprints.setdefault(source_file, []):
                difference = sum(
                    abs(a - b)
                    for a, b in zip(fingerprint, seen_fingerprint)
                ) / (len(fingerprint) * 255)
                if difference <= 0.0025:
                    p["duplicate_of"] = {
                        "source_file": source_file,
                        "page_number": seen_page,
                    }
                    break
            seen_page_fingerprints[source_file].append((p["page_number"], fingerprint))

    print('Pages:',len(all_pages))
    if not all_pages:
        raise RuntimeError('No readable pages found.')
    
    # RapidOCR CPU primary extraction + BPI rule-based page classification.
    # Running OCR here ensures classification uses the same primary OCR evidence as extraction.
    
    def _collect_ocr_text(x):
        out=[]
        if isinstance(x,str):
            if x.strip(): out.append(x.strip())
        elif isinstance(x,dict):
            for k,v in x.items():
                if str(k).lower() in {"text","rec_text","content","ocr_text","markdown","label"} and isinstance(v,str):
                    if v.strip(): out.append(v.strip())
                else: out.extend(_collect_ocr_text(v))
        elif isinstance(x,(list,tuple)):
            for v in x: out.extend(_collect_ocr_text(v))
        return out
    
    def _has(pattern, text):
        return bool(re.search(pattern,text,re.I|re.S))
    
    def classify_bpi_text(text, submitted_pages=1):
        """Return canonical BPI class, rule, evidence and review state from available page text."""
        t=re.sub(r'\s+',' ',text or '').strip()
        lower=t.lower()
        if re.search(r'\bthis\s+is\s+not\s+a\s+bill\b', t, re.I):
            is_eob = _has(r'\bexplanation\s+of\s+benefits\b', t)
            is_planned = _has(
                r'\b(?:estimate|treatment\s+plan|draft|proposed|planned|quote)\b',
                t
            )
            final = (
                'CLAIM_FORM' if is_eob
                else 'ESTIMATE' if is_planned
                else 'OTHER_UNKNOWN'
            )
            reason = (
                'An Explanation of Benefits explicitly states that it is not a bill.'
                if is_eob else
                'A planned-treatment document explicitly states that it is not a bill.'
                if is_planned else
                'The document explicitly states that it is not a bill.'
            )
            review = final == 'OTHER_UNKNOWN'
            return {
                "predicted_class": final, "model_class": "BPI_RULES",
                "final_class": final, "display_label": final,
                "confidence": 0.96 if not review else 0.75,
                "processing_type": final,
                "decision": "HUMAN_REVIEW" if review else "RULE_CLASSIFIED",
                "review_required": review,
                "review_reasons": [reason] if review else [],
                "rule_applied": (
                    "R0_EOB_NOT_A_BILL" if is_eob else
                    "R0_NOT_A_BILL_PLANNED_TREATMENT" if is_planned else
                    "R0_EXPLICIT_NOT_A_BILL"
                ),
                "rule_reason": reason,
                "evidence": {
                    "explicit_not_a_bill": True,
                    "explanation_of_benefits": is_eob,
                    "planned_treatment": is_planned,
                },
                "ocr_status": "TEXT_AVAILABLE" if t else "EMPTY",
                "ocr_words": len(t.split()), "classifier_ocr_text": t[:6000]
            }
        claim_form_heading = _has(
            r'(?im)^\s*(?:pet\s+insurance\s+)?claim\s+form\b|'
            r'^\s*insurance\s+claim\s+summary\b',
            text or '',
        )
        if claim_form_heading:
            reason = "An explicit claim-form heading identifies the document as a claim form."
            return {
                "predicted_class": "CLAIM_FORM", "model_class": "BPI_RULES",
                "final_class": "CLAIM_FORM", "display_label": "CLAIM_FORM",
                "confidence": 0.98, "processing_type": "CLAIM_FORM",
                "decision": "RULE_CLASSIFIED", "review_required": False,
                "review_reasons": [], "rule_applied": "R0_EXPLICIT_CLAIM_FORM",
                "rule_reason": reason,
                "evidence": {"explicit_claim_form": True},
                "ocr_status": "TEXT_AVAILABLE" if t else "EMPTY",
                "ocr_words": len(t.split()), "classifier_ocr_text": t[:6000]
            }
        # Business rule requested: any page explicitly containing the word "invoice" is classified as INVOICE.
        if re.search(r'\binvoice\b', t, re.I):
            return {
                "predicted_class": "INVOICE", "model_class": "BPI_RULES",
                "final_class": "INVOICE", "display_label": "INVOICE",
                "confidence": 0.98, "processing_type": "INVOICE",
                "decision": "RULE_CLASSIFIED", "review_required": False,
                "review_reasons": [], "rule_applied": "R0_EXPLICIT_INVOICE_KEYWORD",
                "rule_reason": "The word invoice is explicitly present in the document text.",
                "evidence": {"invoice_keyword": True},
                "ocr_status": "TEXT_AVAILABLE" if t else "EMPTY",
                "ocr_words": len(t.split()), "classifier_ocr_text": t[:6000]
            }
        transaction_alert = _has(
            r'\byou\s+(?:made|have\s+made)\s+a\b.{0,50}\btransaction\b|'
            r'\btransaction\s+(?:alert|notification)\b',
            t,
        )
        payment_card = _has(
            r'\b(?:visa|mastercard|amex|american\s+express)\b',
            t,
        )
        invoice_rows = _has(
            r'\b(?:subtotal|quantity|qty|unit\s+price|description)\b',
            t,
        )
        if transaction_alert and payment_card and not invoice_rows:
            reason = (
                "A card transaction alert is present without invoice table evidence."
            )
            return {
                "predicted_class": "INCOMPLETE", "model_class": "BPI_RULES",
                "final_class": "INCOMPLETE", "display_label": "INCOMPLETE",
                "confidence": 0.96, "processing_type": "INCOMPLETE",
                "decision": "RULE_CLASSIFIED", "review_required": False,
                "review_reasons": [], "rule_applied": "R1_PAYMENT_TRANSACTION_ALERT",
                "rule_reason": reason,
                "evidence": {
                    "payment_transaction_alert": True,
                    "payment_card": True,
                    "invoice_table": False,
                },
                "ocr_status": "TEXT_AVAILABLE" if t else "EMPTY",
                "ocr_words": len(t.split()), "classifier_ocr_text": t[:6000]
            }
        evidence={
          "claim": [p for p in [r'claim\s*form',r'claimant',r'policy\s*(?:no|number|#|holder)',r'insured',r'date\s+of\s+(?:loss|illness|injury|accident)'] if _has(p,t)],
          "billing": [p for p in [r'\binvoice\b',r'\binvoice\s*(?:no|number|#)',r'\bsubtotal\b',r'\btotal\s+(?:due|charges|amount)\b',r'\bqty\b|\bquantity\b',r'\bunit\s+price\b',r'\bamount\b|\bprice\b',r'\bbalance\s+due\b'] if _has(p,t)],
          "planned": [p for p in [r'\bestimate\b',r'treatment\s+plan',r'\bdraft\b',r'\bproposed\b',r'\bplanned\b',r'\bquote\b',r'\blow\b.{0,30}\bhigh\b',r'\bhigh\b.{0,30}\blow\b'] if _has(p,t)],
          "clinical": [p for p in [r'medical\s+(?:record|history)',r'\bdiagnos\w*',r'\bassessment\b',r'\bsubjective\b',r'\bobjective\b',r'physical\s+exam',r'\bvital signs\b',r'\btemperature\b',r'\bprognosis\b',r'\brecommend(?:ation|ed|s)?\b'] if _has(p,t)],
          "pharmacy": [p for p in [r'\bpharmacy\b',r'\bprescription\b',r'\bRx\s*(?:no|number|#)?\b',r'\bNDC\b',r'\bdispensed\b',r'\brefills?\b',r'\bpharmacist\b'] if _has(p,t)],
          "online": [p for p in [r'\border\s*(?:no|number|#|id)\b',r'\bshipping\b',r'\btracking\b',r'\border\s+summary\b',r'\bitems?\s+ordered\b',r'\bwww\.|https?://',r'\be-?receipt\b',r'\btrack\s+package\b',r'\bitems?\s+subtotal\b',r'\border\s+total\b',r'\border\s+placed\b',r'\bbuy\s+again\b'] if _has(p,t)],
          "payment": [p for p in [r'payment\s+(?:slip|receipt|received|method)',r'amount\s+tendered',r'authorization\s+(?:code|#)',r'\bvisa\b|\bmastercard\b|\bamex\b',r'thank\s+you\s+for\s+your\s+payment'] if _has(p,t)]
        }
        money_count=len(re.findall(r'(?<!\w)\$?\d[\d,]*\.\d{2}(?!\w)',t))
        pharmacy_transaction = (
            _has(r'\bpharmacy\b|\bRx\s*(?:no|number|#)\b|\bNDC\b|\bdispensed\b|\bpharmacist\b', t)
            or (
                _has(r'\bprescription\b', t)
                and bool(evidence['billing'])
                and money_count >= 1
            )
        )
        page_refs=re.findall(r'\bpage\s*(\d+)\s*(?:of|/)\s*(\d+)\b',t,re.I)
        reasons=[]; rule='R8_UNRESOLVED'; final='OTHER_UNKNOWN'; confidence=0.45
        # R1: explicit missing pages or payment slip without any bill in the submitted file.
        missing=[(int(a),int(b)) for a,b in page_refs if int(b)>submitted_pages]
        if missing:
            final='INCOMPLETE'; rule='R1_MISSING_PAGES'; confidence=.99
            reasons.append(f"Document indicates page {missing[0][0]} of {missing[0][1]}, but only {submitted_pages} page(s) were submitted.")
        elif evidence['payment'] and not _has(r'\binvoice\b|\bsubtotal\b|\bqty\b|\bquantity\b|\btotal\s+(?:due|charges|amount)\b|\bbalance\s+due\b',t) and money_count <= 2:
            final='INCOMPLETE'; rule='R1_PAYMENT_SLIP_WITHOUT_INVOICE'; confidence=.88
            reasons.append('Payment-slip/payment evidence is present without sufficient invoice billing evidence.')
        # R2: claim form and invoice on the same page -> invoice.
        elif evidence['claim'] and evidence['billing'] and not evidence['pharmacy'] and not evidence['online']:
            final='INVOICE'; rule='R2_CLAIM_FORM_PLUS_INVOICE'; confidence=.94
            reasons.append('Claim-form and billing indicators occur together; BPI rule routes the page as an invoice.')
        # R3: pharmacy and online-provider documents.
        elif evidence['pharmacy'] and evidence['online'] and pharmacy_transaction:
            final='OTHER_UNKNOWN'; rule='R3_CONFLICT_PHARMACY_ONLINE'; confidence=.40
            reasons.append('Both pharmacy and online-provider indicators are present; manual review is required.')
        elif evidence['online'] and not pharmacy_transaction:
            final='ONLINE_PROVIDER'; rule='R3_ONLINE_PROVIDER'; confidence=.90
            reasons.append('Online order, shipping, tracking, or electronic receipt indicators were found.')
        elif pharmacy_transaction:
            final='PHARMACY'; rule='R3_PHARMACY'; confidence=.91
            reasons.append('Prescription/pharmacy-specific indicators were found.')
        # R4: estimate/planned treatment versus completed bill.
        elif evidence['planned'] and not (evidence['billing'] and money_count>=2 and not _has(r'\b(?:draft|estimate|treatment\s+plan|proposed|planned)\b',t)):
            final='ESTIMATE'; rule='R4_PLANNED_TREATMENT'; confidence=.90
            reasons.append('Estimate, draft, quote, proposed/planned treatment, or LOW/HIGH pricing evidence was found.')
        elif evidence['billing'] and money_count>=2:
            final='INVOICE'; rule='R4_COMPLETED_BILLING'; confidence=.88
            reasons.append('Completed billing indicators and multiple monetary values were found.')
        # R5: clinical records versus claim forms.
        elif evidence['clinical'] and not evidence['billing']:
            final='MEDICAL_RECORD'; rule='R5_CLINICAL_WITHOUT_BILLING'; confidence=.86
            reasons.append('Clinical/medical-record indicators are present without sufficient billing evidence.')
        elif evidence['claim'] and not evidence['billing']:
            final='CLAIM_FORM'; rule='R5_CLAIM_FORM_WITHOUT_BILLING'; confidence=.88
            reasons.append('Claim/policy/insured fields are present without invoice billing evidence.')
        elif evidence['clinical'] and evidence['billing'] and money_count>=2:
            final='INVOICE'; rule='R5_BILLING_DOCUMENT_WITH_CLINICAL_DETAILS'; confidence=.82
            reasons.append('Clinical content is accompanied by sufficient billing evidence; treated as the bill.')
        else:
            reasons.append('Available text does not provide enough reliable evidence for one BPI class.')
        review=(final in {'INCOMPLETE','OTHER_UNKNOWN'} or confidence<.80 or len(t.split())<8)
        if review: reasons.append('Human review required: class confidence/evidence is insufficient or the class is inherently exceptional.')
        return {'predicted_class':final,'model_class':'BPI_RULES','final_class':final,
                'display_label':'Online Store' if final=='ONLINE_PROVIDER' else final,
                'confidence':confidence,'processing_type':'INVOICE' if final in {'INVOICE','PHARMACY','ONLINE_PROVIDER'} else final,
                'decision':'HUMAN_REVIEW' if review else 'RULE_CLASSIFIED','review_required':review,
                'review_reasons':reasons if review else [],'rule_applied':rule,'rule_reason':' '.join(reasons),
                'evidence':evidence,'ocr_status':'TEXT_AVAILABLE' if t else 'EMPTY','ocr_words':len(t.split()),
                'classifier_ocr_text':t[:6000]}
    
    # Initialize RapidOCR once on CPU, process every page once, and classify using the same OCR evidence.
    RAPID_OCR = None
    def load_extractor():
        global RAPID_OCR
        if RAPID_OCR is None:
            try:
                from rapidocr import RapidOCR
                RAPID_OCR = RapidOCR(
                    params={"EngineConfig.onnxruntime.use_cuda": False}
                )
            except Exception as e:
                raise RuntimeError(
                    "RapidOCR initialization failed. Install rapidocr and onnxruntime in the selected VS Code environment."
                ) from e
        return RAPID_OCR
    
    def _prepare_for_ocr(img):
        """Invert dark-mode screenshots before OCR; return (image, was_inverted)."""
        try:
            from PIL import ImageOps
            g = img.convert("L")
            small = g.resize((max(1, g.width // 8), max(1, g.height // 8)))
            px = list(small.getdata())
            if sum(px) / max(1, len(px)) < 100:
                return ImageOps.invert(img.convert("RGB")), True
        except Exception:
            pass
        return img, False

    def _recover_downsized_low_confidence(page, result, engine):
        """Re-render only weak text regions at higher DPI for oversized PDFs."""
        if not page.get("low_dpi_downsized") or page.get("source_path") is None:
            return []
        if page.get("ocr_rotation_degrees"):
            return []
        if result is None:
            return []

        texts = result.txts if result.txts is not None else ()
        scores = result.scores if result.scores is not None else ()
        boxes = result.boxes
        if boxes is None:
            return []

        weak = []
        heights = []
        for index, box in enumerate(boxes):
            points = box.tolist() if hasattr(box, "tolist") else box
            try:
                xs = [float(point[0]) for point in points]
                ys = [float(point[1]) for point in points]
                score = float(scores[index]) if index < len(scores) else 1.0
            except (TypeError, ValueError, IndexError):
                continue
            height = max(ys) - min(ys)
            heights.append(max(height, 1.0))
            if score < 0.82:
                weak.append({
                    "x0": min(xs),
                    "y0": min(ys),
                    "x1": max(xs),
                    "y1": max(ys),
                })
        if not weak:
            return []

        median_height = sorted(heights)[len(heights) // 2]
        weak.sort(key=lambda item: (item["y0"], item["x0"]))
        clusters = []
        for item in weak:
            matching = [
                cluster for cluster in clusters
                if (
                    item["y0"] <= cluster["y1"] + 1.5 * median_height
                    and item["y1"] >= cluster["y0"] - 1.5 * median_height
                    and (
                        item["x0"] <= cluster["x1"] + 0.20 * page["image"].width
                        or item["x1"] >= cluster["x0"] - 0.20 * page["image"].width
                    )
                )
            ]
            if not matching:
                clusters.append({
                    "x0": item["x0"], "y0": item["y0"],
                    "x1": item["x1"], "y1": item["y1"],
                })
                continue
            cluster = matching[0]
            cluster["x0"] = min(cluster["x0"], item["x0"])
            cluster["y0"] = min(cluster["y0"], item["y0"])
            cluster["x1"] = max(cluster["x1"], item["x1"])
            cluster["y1"] = max(cluster["y1"], item["y1"])
            for other in matching[1:]:
                cluster["x0"] = min(cluster["x0"], other["x0"])
                cluster["y0"] = min(cluster["y0"], other["y0"])
                cluster["x1"] = max(cluster["x1"], other["x1"])
                cluster["y1"] = max(cluster["y1"], other["y1"])
                clusters.remove(other)

        doc = fitz.open(page["source_path"])
        try:
            pdf_page = doc.load_page(page["pdf_page_index"])
            low_scale_x = page["image"].width / max(pdf_page.rect.width, 1.0)
            low_scale_y = page["image"].height / max(pdf_page.rect.height, 1.0)
            recovered = []
            for cluster in clusters:
                pad_x = max(12, 0.04 * (cluster["x1"] - cluster["x0"]))
                pad_y = max(10, 0.35 * median_height)
                clip = fitz.Rect(
                    max(0.0, (cluster["x0"] - pad_x) / low_scale_x),
                    max(0.0, (cluster["y0"] - pad_y) / low_scale_y),
                    min(pdf_page.rect.width, (cluster["x1"] + pad_x) / low_scale_x),
                    min(pdf_page.rect.height, (cluster["y1"] + pad_y) / low_scale_y),
                )
                if clip.width <= 2 or clip.height <= 2:
                    continue
                pix = pdf_page.get_pixmap(
                    matrix=fitz.Matrix(300 / 72, 300 / 72),
                    clip=clip,
                    alpha=False,
                )
                crop = Image.frombytes(
                    "RGB",
                    [pix.width, pix.height],
                    pix.samples,
                )
                import numpy as np
                crop_result = engine(np.asarray(crop))
                if crop_result is None:
                    continue
                crop_texts = crop_result.txts if crop_result.txts is not None else ()
                crop_scores = crop_result.scores if crop_result.scores is not None else ()
                crop_boxes = crop_result.boxes
                if crop_boxes is None:
                    continue
                for index, text in enumerate(crop_texts):
                    text = str(text).strip()
                    if not text:
                        continue
                    score = float(crop_scores[index]) if index < len(crop_scores) else 1.0
                    if score < 0.82:
                        continue
                    points = crop_boxes[index].tolist() if hasattr(crop_boxes[index], "tolist") else crop_boxes[index]
                    xs = [float(point[0]) for point in points]
                    ys = [float(point[1]) for point in points]
                    low_x0 = clip.x0 * low_scale_x + min(xs) / max(pix.width, 1) * clip.width * low_scale_x
                    low_y0 = clip.y0 * low_scale_y + min(ys) / max(pix.height, 1) * clip.height * low_scale_y
                    low_x1 = clip.x0 * low_scale_x + max(xs) / max(pix.width, 1) * clip.width * low_scale_x
                    low_y1 = clip.y0 * low_scale_y + max(ys) / max(pix.height, 1) * clip.height * low_scale_y
                    recovered.append({
                        "text": text,
                        "score": score,
                        "box": [
                            [low_x0, low_y0], [low_x1, low_y0],
                            [low_x1, low_y1], [low_x0, low_y1],
                        ],
                        "_high_dpi_recovered": True,
                    })
            return recovered
        finally:
            doc.close()
    
    def extract_page(page):
        engine = load_extractor()
        ocr_img, inverted = _prepare_for_ocr(page["image"])
        page["ocr_image_inverted"] = inverted
        def run_ocr(image):
            import numpy as np
            result = engine(np.asarray(image.convert("RGB")))
            return result
        result = run_ocr(ocr_img)
        boxes = result.boxes if result is not None else None
        tall_boxes = 0
        wide_boxes = 0
        if boxes is not None:
            for box in boxes:
                points = box.tolist() if hasattr(box, "tolist") else box
                width = max(point[0] for point in points) - min(point[0] for point in points)
                height = max(point[1] for point in points) - min(point[1] for point in points)
                if height > width * 1.3:
                    tall_boxes += 1
                elif width > height * 1.3:
                    wide_boxes += 1
        rotated = tall_boxes >= 5 and tall_boxes > wide_boxes * 1.5
        if rotated:
            ocr_img = ocr_img.rotate(270, expand=True)
            result = run_ocr(ocr_img)
        page["ocr_rotation_degrees"] = 270 if rotated else 0
        if result is None:
            return []

        texts = result.txts if result.txts is not None else ()
        scores = result.scores if result.scores is not None else ()
        boxes = result.boxes
        records = []
        for index, text in enumerate(texts):
            text = str(text).strip()
            if not text:
                continue
            record = {"text": text}
            if index < len(scores):
                record["score"] = float(scores[index])
            if boxes is not None and index < len(boxes):
                box = boxes[index]
                record["box"] = box.tolist() if hasattr(box, "tolist") else box
            records.append(record)
        return records
    
    page_runs = []
    reuse_runs_by_page = {}
    for p in all_pages:
        started = time.perf_counter()
        source_run = None
        duplicate_of = p.get("duplicate_of")
        if duplicate_of:
            reuse_key = (
                duplicate_of["source_file"],
                duplicate_of["page_number"],
            )
            source_run = reuse_runs_by_page.get(reuse_key)
            raw = (
                copy.deepcopy(source_run["raw_output"])
                if source_run is not None else extract_page(p)
            )
        else:
            raw = extract_page(p)
        elapsed = round(time.perf_counter() - started, 3)
        rec = {k: v for k, v in p.items() if k != "image"}
        rec.update({
            "raw_output": raw,
            "elapsed_seconds": elapsed,
            "ocr_reused": bool(duplicate_of and source_run is not None),
        })
        page_runs.append(rec)
        reuse_runs_by_page[(rec["source_file"], rec["page_number"])] = rec
        safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(p["source_file"]).stem)
        if SAVE_RAW_OCR:
            (RAW_DIR / f"{safe_stem}_p{p['page_number']}.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8"
            )

    reused_page_count = sum(
        1 for run in page_runs if run.get("ocr_reused")
    )
    if reused_page_count:
        print(
            f"Exact rendered-page reuse: {reused_page_count} page(s) "
            "skipped full RapidOCR reruns."
        )
    
    # Show the OCR detections before classification and line-item parsing.
    raw_ocr_rows = []
    raw_ocr_sections = []
    for run in page_runs:
        page_rows = []
        for engine_order, item in enumerate(run.get("raw_output", []), start=1):
            box = item.get("box")
            if box:
                top = min(point[1] for point in box)
                left = min(point[0] for point in box)
            else:
                top, left = engine_order, 0
            page_rows.append({
                "source_file": run["source_file"],
                "page_number": run["page_number"],
                "top_px": round(top, 1),
                "left_px": round(left, 1),
                "confidence": item.get("score"),
                "text": item["text"],
                "engine_order": engine_order
            })
        page_rows.sort(key=lambda row: (row["top_px"], row["left_px"], row["engine_order"]))
        raw_ocr_rows.extend(page_rows)
        raw_ocr_sections.append(
            f"=== {run['source_file']} | page {run['page_number']} ===\n"
            + "\n".join(
                f"{index:03d} [y={row['top_px']}, x={row['left_px']}, "
                f"confidence={row['confidence']}] {row['text']}"
                for index, row in enumerate(page_rows, start=1)
            )
        )
    
    raw_ocr_text_path = OUTPUT_DIR / "rapidocr_raw_text_by_page.txt"
    raw_ocr_text_path.write_text("\n\n".join(raw_ocr_sections), encoding="utf-8")
    print("RapidOCR detections (sorted by image position):", raw_ocr_text_path)
    display(pd.DataFrame(raw_ocr_rows))
    
    classification_results = []
    for filename in sorted({p["source_file"] for p in all_pages}):
        file_pages = [p for p in all_pages if p["source_file"] == filename]
        for page in file_pages:
            run = next(
                r for r in page_runs
                if r["source_file"] == filename and r["page_number"] == page["page_number"]
            )
            text = "\n".join(_collect_ocr_text(run.get("raw_output", [])))
            result = classify_bpi_text(text, submitted_pages=len(file_pages))
            result.update({
                "source_file": filename,
                "page_number": page["page_number"],
                "page_count": page.get("page_count", len(file_pages))
            })
            classification_results.append(result)
    
    classification_df = pd.DataFrame([
        {k: v for k, v in r.items() if k != "evidence"}
        for r in classification_results
    ])
    display(classification_df[[
        c for c in [
            "source_file", "page_number", "final_class", "display_label",
            "confidence", "processing_type", "decision", "review_required",
            "rule_applied"
        ]
        if c in classification_df.columns
    ]])
    classification_by_page = {
        (r["source_file"], r["page_number"]): r
        for r in classification_results
    }
    print(
        "RapidOCR CPU pages:", len(page_runs),
        "| Rule-classified pages:", len(classification_results)
    )
    return dict(locals())
