import hashlib
import math
import re
from difflib import SequenceMatcher
from decimal import Decimal


_EMBEDDED_PHOTO_OCR_CACHE_LIMIT = 8
_CROP_OCR_CACHE_LIMIT = 32


def _crop_ocr_cached(ocr_engine, crop, cache, cache_variant):
    """Reuse repeated crop OCR within one page-processing run."""
    import hashlib

    if cache is None:
        return ocr_engine(crop)
    key = (
        id(ocr_engine),
        str(cache_variant),
        hashlib.blake2b(crop.tobytes(), digest_size=16).digest(),
    )
    cached = cache.get(key)
    if cached is not None:
        return cached
    result = ocr_engine(crop)
    if len(cache) >= _CROP_OCR_CACHE_LIMIT:
        cache.pop(next(iter(cache)))
    cache[key] = result
    return result


_MONEY_RE = re.compile(r"^\s*\$?\(?-?\d[\d,]*(?:\.\d+)?\)?\s*$")
_SUMMARY_RE = re.compile(
    r"^\s*(?:sub\s*total|subtotal|invoice\s+total|grand\s+total|"
    r"total|amount\s+due|balance\s+due)\b",
    re.IGNORECASE,
)
_TABLE_END_RE = re.compile(
    r"^\s*(?:comments?|reminders?|upcoming\s+appointments?|"
    r"(?:(?:patient|invoice|items?|item\s*\(\s*s\s*\))\s*)?sub\s*-?\s*total|"
    r"invoice\s+total|grand\s+total|total|amount\s+due|balance\s+due)\b",
    re.IGNORECASE,
)
_FOOTER_SECTION_RE = re.compile(
    r"(?i)^\s*(?:sent\s+to|ship(?:ped)?\s+to|"
    r"clinic\s*(?:\(\s*s\s*\))?|shipping\s+speed|"
    r"pet(?:s|\s*\(\s*s\s*\))?\s+information)\s*:?\s*$"
)
_LAB_RESULT_PAGE_RE = re.compile(
    r"(?i)\b(?:companion\s+animal\s+susceptibility|isolate\s*#|"
    r"lowest\s+value.{0,80}highest\s+value|mic\b.{0,40}ug/?ml)\b"
)
_INVOICE_MARKERS_RE = re.compile(
    r"(?i)\b(?:qty|quantity|subtotal|invoice\s+total)\b|\$\d"
)
def _is_lab_result_page(text):
    text = text or ""
    return bool(_LAB_RESULT_PAGE_RE.search(text)) and not _INVOICE_MARKERS_RE.search(
        text
    )


def _records(raw_output):
    records = []
    for item in raw_output or []:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        box = item.get("box")
        if not box:
            continue
        try:
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
        except (TypeError, ValueError, IndexError):
            continue
        try:
            score = float(item.get("score", 1.0))
        except (TypeError, ValueError):
            score = 1.0
        records.append({
            "text": str(item["text"]).strip(),
            "score": score,
            "left": min(xs),
            "right": max(xs),
            "top": min(ys),
            "bottom": max(ys),
            "x": min(xs),
            "y": min(ys),
        })
    return records


def _embedded_photo_records(records, image, ocr_engine, photo_ocr_cache=None):
    """Re-read a photo shown inside a mail or document-preview screenshot."""
    if image is None or ocr_engine is None:
        return []

    anchors = [
        record for record in records
        if re.search(r"(?i)\bphoto\s+\d+\s+of\s+\d+\b", record["text"])
    ]
    if not anchors:
        return []

    import numpy as np
    from PIL import Image, ImageOps

    median_height = sorted(
        max(record["bottom"] - record["top"], 1.0) for record in records
    )[len(records) // 2]
    recovered = []
    for anchor in anchors:
        center_x = (anchor["left"] + anchor["right"]) / 2
        crop_width = min(image.width, max(
            6 * (anchor["right"] - anchor["left"]),
            0.34 * image.width,
        ))
        crop_top = min(
            image.height,
            int(anchor["bottom"] + max(2 * median_height, 0.02 * image.height)),
        )
        crop_height = min(
            image.height - crop_top,
            max(18 * median_height, 0.42 * image.height),
        )
        crop_box = (
            max(0, int(center_x - crop_width / 2)),
            crop_top,
            min(image.width, int(center_x + crop_width / 2)),
            int(crop_top + crop_height),
        )
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            continue

        # One targeted upscale is enough for most embedded invoice photos.
        # It avoids repeated full-page OCR and is bounded to the photo region.
        scale = 3
        crop = ImageOps.autocontrast(image.crop(crop_box).convert("L"))
        crop = crop.resize(
            (crop.width * scale, crop.height * scale),
            Image.Resampling.LANCZOS,
        )
        cache_key = (
            id(ocr_engine),
            crop.size,
            hashlib.blake2b(crop.tobytes(), digest_size=16).digest(),
        )
        cached = (
            photo_ocr_cache.get(cache_key)
            if photo_ocr_cache is not None else None
        )
        if cached is None:
            result = ocr_engine(np.asarray(crop))
            boxes = getattr(result, "boxes", None)
            scores = getattr(result, "scores", None)
            cached = tuple(
                (
                    str(text).strip(),
                    (
                        float(scores[index])
                        if scores is not None and index < len(scores)
                        else 1.0
                    ),
                    (np.asarray(boxes[index], dtype=float) / scale).tolist(),
                )
                for index, text in enumerate(getattr(result, "txts", None) or ())
                if boxes is not None and index < len(boxes)
            )
            if photo_ocr_cache is not None:
                if len(photo_ocr_cache) >= _EMBEDDED_PHOTO_OCR_CACHE_LIMIT:
                    photo_ocr_cache.pop(next(iter(photo_ocr_cache)))
                photo_ocr_cache[cache_key] = cached
        for text, score, local_box in cached:
            points = np.asarray(local_box, dtype=float)
            points[:, 0] += crop_box[0]
            points[:, 1] += crop_box[1]
            recovered.append({
                "text": text,
                "score": score,
                "box": points.tolist(),
            })
    return recovered


def _number(text, decimal_parser):
    if not _MONEY_RE.fullmatch(text):
        return None
    value = decimal_parser(text)
    return value if isinstance(value, Decimal) else None


_SPECIES_TAIL = re.compile(
    r"(?:\s+|[,(-]\s*)(?:dog|canine|cat|feline|pet|animal|"
    r"male|female|spayed|neutered)\b.*$",
    re.IGNORECASE,
)
_PET_LABEL = re.compile(
    r"^\s*(?:animal(?:\s+name)?|patient(?:\s+name)?|paticnt(?:\s+name)?|"
    r"patant(?:\s+name)?|padant(?:\s+name)?|pationt(?:\s+name)?|"
    r"patonc(?:\s+name)?|"
    r"patlent(?:\s+name)?|pet(?:\s+name)?|"
    r"patient\s*/\s*pet(?:\s+identification)?(?:\s+name)?)"
    r"\s*(?::|#|-|\bin\b|\s)\s*(.*?)\s*$",
    re.IGNORECASE,
)


def _pet_label_value(value):
    text = str(value or "").strip()
    match = _PET_LABEL.match(text)
    if match:
        name = match.group(1).strip()
        label = text[:len(text) - len(name)].strip() if name else text
        return label, name

    match = re.match(
        r"^\s*(?P<label>[A-Za-z]{5,})\s*(?::|#|-|\s)\s*(?P<value>.+?)\s*$",
        text,
    )
    if (
        match
        and match.group("label").casefold().startswith("pat")
        and SequenceMatcher(
            None, match.group("label").casefold(), "patient"
        ).ratio() >= 0.60
    ):
        return match.group("label"), match.group("value")
    return None


_PET_FOR_LABEL = re.compile(
    r"^\s*(?:ordered\s+for|services?\s+for|frequently\s+seen\s+for)"
    r"\s*[:#-]?\s*[\"“']?(.+?)[\"”']?\s*$",
    re.IGNORECASE,
)


def _pet_name(value):
    value = str(value or "").strip()
    if value.endswith(":"):
        return None
    value = value.strip("[]{} \t:;,.\"'“”")
    if not value:
        return None
    value = re.sub(
        r"\s*\(\s*(?:aka|a\.k\.a\.)\b.*$",
        "",
        value,
        flags=re.IGNORECASE,
    )

    bracket = re.fullmatch(
        r"\[?\s*([A-Za-z][A-Za-z.'’-]*(?:\s+[A-Za-z][A-Za-z.'’-]*)?)"
        r"\s*,\s*(?:dog|canine|cat|feline)\s*\]?",
        value,
        re.IGNORECASE,
    )
    if bracket:
        value = bracket.group(1)
    else:
        value = re.split(r"\s*\(#?\s*[A-Z0-9][A-Z0-9-]*\s*\)", value, maxsplit=1)[0]
        value = re.sub(r"\s*\(\s*#?\s*[A-Z0-9][A-Z0-9-]*\s*\)\s*$", "", value)
        value = _SPECIES_TAIL.sub("", value)

    value = re.sub(r"\s+", " ", value).strip(" []{}() \t:;,.")
    if not re.fullmatch(r"[A-Za-z][A-Za-z.'’-]*(?:\s+[A-Za-z][A-Za-z.'’-]*)?", value):
        return None
    if re.search(r"(?i)\b(?:clinic|hospital|veterinary|veterinarian|vet)\b", value):
        return None
    if value.casefold() in {
        "name", "patient", "animal", "pet", "account", "visit", "details",
        "dog", "cat", "canine", "feline",
        "male", "female", "spayed", "neutered", "unknown", "clinical",
        "clinical summary", "patient description", "client details",
        "patient details", "description", "invoice", "customer", "client",
        "qty", "quantity", "total", "amount", "date", "staff", "order",
        "staff member", "medical group", "phone", "balance", "subtotal",
        "price", "unit", "tax", "payment", "species", "breed", "age",
        "sex", "weight", "provider", "name",
        "dob", "veterinarian", "address", "email", "owner", "breed",
        "hospital", "hospitals", "veterinary", "clinic", "services",
        "laptop", "fn", "ref", "inbox", "photo", "yahoo", "org",
        "recommendations", "charges", "total charges", "invoice summary",
        "summary", "provider", "description", "client", "customer",
        "pound", "pounds", "lb", "lbs", "services by", "old balance",
        "bordetella", "heartworm", "reminders", "microchip", "court",
    }:
        return None
    return value


def _continued_patient_heading(records):
    continuation_re = re.compile(
        r"(?i)^\s*(?P<name>.+?)\s*\(\s*#?\s*[A-Z0-9][A-Z0-9-]*\s*\)"
        r"\s*[-–—:]\s*continued\b"
    )
    for record in sorted(records, key=lambda item: item["y"]):
        match = continuation_re.match(record["text"])
        name = _pet_name(match.group("name")) if match else None
        if name:
            return name, record["text"]
    return None, None


def _pet_alias_combines_patient_names(alias, patient_names):
    alias_tokens = frozenset(re.findall(r"[a-z0-9]+", str(alias or "").casefold()))
    represented = {
        frozenset(re.findall(r"[a-z0-9]+", str(name or "").casefold()))
        for name in patient_names
    }
    return sum(bool(tokens) and tokens.issubset(alias_tokens) for tokens in represented) > 1


def _pet_case_aliases(names):
    canonical_by_casefold = {}
    aliases = {}
    for name in names:
        value = str(name)
        normalized = re.sub(r"\s+", " ", value).strip()
        if not normalized:
            continue
        canonical = canonical_by_casefold.setdefault(
            normalized.casefold(), normalized
        )
        if value != canonical:
            aliases[value] = canonical
    return aliases


def _ocr_aligned_image(image, rotation=0, inverted=False):
    if image is None:
        return None
    if inverted:
        from PIL import ImageOps

        image = ImageOps.invert(image.convert("RGB"))
    if rotation:
        image = image.rotate(int(rotation), expand=True)
    return image


def _pet_ocr_spelling_aliases(name_counts, protected_names=(), evidence_text=""):
    protected = {str(name).casefold() for name in protected_names}
    names = [(str(name), int(count)) for name, count in name_counts.items()]
    evidence_counts = {}
    for candidate in re.findall(r"(?<!\w)[A-Za-z][A-Za-z'’-]{2,}(?!\w)", str(evidence_text)):
        evidence_counts[candidate] = evidence_counts.get(candidate, 0) + 1
    aliases = {}
    for alias, count in names:
        normalized = re.sub(r"[^a-z0-9]", "", alias.casefold())
        if (
            count < 1
            or len(normalized) < 3
            or len(re.findall(r"[a-z0-9]+", alias.casefold())) != 1
        ):
            continue
        candidates = []
        candidate_names = {name: frequency for name, frequency in names}
        for name, frequency in evidence_counts.items():
            candidate_names[name] = max(candidate_names.get(name, 0), frequency)
        for canonical, canonical_count in candidate_names.items():
            candidate = re.sub(r"[^a-z0-9]", "", canonical.casefold())
            explicit_patient_context = bool(
                re.search(
                    r"(?i)\b(?:reminders?\s+for|patient\s+name|pet\s+name)"
                    r"\s*[:#-]?\s*" + re.escape(canonical) + r"\b",
                    str(evidence_text),
                )
                or re.search(
                    r"(?i)\b" + re.escape(canonical)
                    + r"(?:'s|’s)\s+(?:weight|patient|medical)\s+history\b",
                    str(evidence_text),
                )
            )
            evidence_supported = (
                explicit_patient_context
                or (
                    evidence_counts.get(canonical, 0) >= 2
                    and evidence_counts.get(canonical, 0)
                    >= 3 * evidence_counts.get(alias, 0)
                )
            )
            if (
                canonical.casefold() == alias.casefold()
                or len(candidate) < 4
                or (canonical.casefold() in protected and not evidence_supported)
                or len(re.findall(r"[a-z0-9]+", canonical.casefold())) != 1
            ):
                continue
            similarity = SequenceMatcher(None, normalized, candidate).ratio()
            threshold = (
                0.55 if len(normalized) == 3 and evidence_supported
                else 0.72 if len(normalized) < 6 else 0.8
            )
            if (
                similarity >= threshold
                and (canonical_count >= 3 * count or evidence_supported)
            ):
                candidates.append((canonical, canonical_count))
        if candidates:
            highest_count = max(candidate[1] for candidate in candidates)
            strongest = [
                candidate for candidate in candidates
                if candidate[1] == highest_count
            ]
            next_count = max(
                (candidate[1] for candidate in candidates if candidate[1] < highest_count),
                default=0,
            )
            if len(strongest) == 1 and highest_count >= 3 * next_count:
                aliases[alias] = strongest[0][0]
    return aliases


def _patient_provider_bounds(records):
    """Return the patient-column interval when Patient/Provider structure is clear."""
    patient_headers = [
        record for record in records
        if re.fullmatch(
            r"(?i)\s*patient(?:\s*/\s*pet)?(?:\s+name)?\s*:??\s*",
            record["text"],
        )
    ]
    provider_headers = [
        record for record in records
        if re.fullmatch(r"(?i)\s*provider\s*:??\s*", record["text"])
    ]
    combined_headers = [
        record for record in records
        if re.search(r"(?i)\bpatient\b", record["text"])
        and re.search(r"(?i)\bprovider\b", record["text"])
    ]

    if not patient_headers and not combined_headers:
        return None

    candidates = []
    for patient in patient_headers + combined_headers:
        patient_x = patient["x"]
        provider_x = None

        same_row_provider = [
            record for record in provider_headers
            if abs(record["y"] - patient["y"]) <= 45
            and record["x"] > patient_x
        ]
        if same_row_provider:
            provider_x = min(record["x"] for record in same_row_provider)

        # For a merged ``Patient Provider`` OCR box, use a provider marker
        # in the table body when available.  This is document-relative and
        # avoids treating the whole merged box as the patient column.
        if provider_x is None and patient in combined_headers:
            provider_markers = [
                record for record in records
                if record["y"] > patient["y"]
                and record["y"] - patient["y"] <= 500
                and record["x"] > patient_x
                and re.search(
                    r"(?i)\b(?:d\.?\s*v\.?\s*m\.?|v\.?\s*m\.?\s*d\.?|"
                    r"veterinarian)\b",
                    record["text"],
                )
            ]
            if provider_markers:
                provider_x = min(record["x"] for record in provider_markers)

        # If the OCR kept both words in one record and no body marker was
        # detected, estimate the provider token's start from that box.
        if provider_x is None and patient in combined_headers:
            text = patient["text"]
            provider_match = re.search(r"(?i)\bprovider\b", text)
            if provider_match and patient.get("right", patient_x) > patient_x:
                width = patient["right"] - patient_x
                provider_x = patient_x + width * (
                    provider_match.start() / max(len(text), 1)
                )

        if provider_x is None or provider_x <= patient_x:
            continue

        gap = provider_x - patient_x
        candidates.append({
            "left": patient_x - max(50.0, gap * 0.45),
            "right": (patient_x + provider_x) / 2.0,
            "patient_x": patient_x,
            "provider_x": provider_x,
            "header_y": patient["y"],
        })

    if not candidates:
        return None

    return min(candidates, key=lambda item: item["header_y"])


def _patient_card_identity(records):
    """Find the first identity line inside a bounded Patient information card."""
    heading_re = re.compile(
        r"(?i)^\s*patient(?:\s+(?:details|information))?\s*:??\s*$"
    )
    attribute_re = re.compile(
        r"(?i)\b(?:species|breed|sex|gender|color|birth|birthday|dob|"
        r"age|weight|patient\s*id|patient\s*#)\b"
    )
    section_re = re.compile(
        r"(?i)^\s*(?:detailed\s+visit|preventive\s+care|invoice\s+summary|"
        r"procedure|description|services?|reminders?|payment\s+history)\b"
    )

    headings = [record for record in records if heading_re.fullmatch(record["text"])]
    geometry_scale = sorted(
        max(record["bottom"] - record["top"], 1.0) for record in records
    )[len(records) // 2] if records else 1.0
    for heading in sorted(headings, key=lambda record: record["y"]):
        # A Patient/Provider table is handled by the column path instead.
        if _patient_provider_bounds(records):
            return None

        client_headers = [
            record for record in records
            if re.fullmatch(r"(?i)\s*client(?:\s+details)?\s*:??\s*", record["text"])
            and abs(record["y"] - heading["y"]) <= 55
            and record["x"] < heading["x"]
        ]
        left_bound = (
            (max(record["right"] for record in client_headers) + heading["x"]) / 2
            if client_headers
            else heading["x"] - 80
        )

        next_section_y = min(
            (
                record["y"] for record in records
                if record["y"] > heading["y"]
                and section_re.search(record["text"])
            ),
            default=heading["y"] + 260,
        )
        card_records = [
            record for record in records
            if heading["y"] < record["y"] < next_section_y
            and record["x"] >= left_bound
        ]
        if not card_records:
            continue

        # Require supporting patient attributes in the same bounded card.
        if not any(attribute_re.search(record["text"]) for record in card_records):
            continue

        name_headers = [
            record for record in card_records
            if re.fullmatch(r"(?i)\s*name\s*:?\s*", record["text"])
        ]
        for name_header in name_headers:
            label_center = (name_header["left"] + name_header["right"]) / 2
            values = []
            for record in card_records:
                if record is name_header or attribute_re.search(record["text"]):
                    continue
                name = _pet_name(record["text"])
                if not name:
                    continue
                center = (record["left"] + record["right"]) / 2
                vertical = abs(
                    (record["top"] + record["bottom"]
                     - name_header["top"] - name_header["bottom"]) / 2
                )
                if (
                    record["left"] >= name_header["right"]
                    and vertical <= max(
                        1.5 * max(
                            name_header["bottom"] - name_header["top"],
                            record["bottom"] - record["top"],
                        ),
                        24.0,
                    )
                ):
                    values.append((vertical + record["left"] - name_header["right"], record))
                elif (
                    record["top"] >= name_header["bottom"]
                    and record["top"] - name_header["bottom"]
                    <= max(4 * geometry_scale, 70.0)
                    and abs(center - label_center)
                    <= max(8 * geometry_scale, 180.0)
                ):
                    values.append((
                        record["top"] - name_header["bottom"]
                        + abs(center - label_center),
                        record,
                    ))
            if values:
                identity = min(values, key=lambda item: item[0])[1]
                return identity, heading, left_bound, next_section_y

        identity = next(
            (
                record for record in sorted(card_records, key=lambda item: item["y"])
                if _pet_name(record["text"])
                and not attribute_re.search(record["text"])
            ),
            None,
        )
        if identity:
            return identity, heading, left_bound, next_section_y

    return None


def _extract_pet_evidence(records):
    names = []
    evidence = []
    evidence_scores = []
    median_height = sorted(
        max(record["bottom"] - record["top"], 1.0) for record in records
    )[len(records) // 2] if records else 1.0
    continued_patient, continuation_source = _continued_patient_heading(records)
    if continued_patient:
        return [continued_patient], [f"Continuation heading -> {continuation_source}"]
    pet_table = _table_layout(records)
    pet_table_header_y = pet_table["header_y"] if pet_table else float("inf")
    clinic_brand_word = re.compile(
        r"(?i)\b(?:clinic|hospital|veterinary|vet|wellness|surgery|paws?)\b"
    )

    def evidence_score(source):
        """Rank structural patient evidence; text shape alone is weak."""
        source = str(source or "")
        if re.search(
            r"(?i)\b(?:patient\s+details|patient\s+section|"
            r"animal(?:\s+name)?|pet\s+name|patient\s+name)\b",
            source,
        ):
            return 100
        if re.search(r"(?i)\bpatient\s+column\b", source):
            return 90
        if re.search(r"(?i)\b(?:ordered\s+for|services?\s+for|for\s+column)\b", source):
            return 80
        if re.search(r"(?i)\bspecies\s+context\b", source):
            return 70
        if re.search(r"(?i)\b(?:owner|tagged|bracket)\b", source):
            return 65
        return 20

    def add(value, source):
        name = _pet_name(value)
        if name and name.casefold() not in {item.casefold() for item in names}:
            names.append(name)
            evidence.append(source)
            evidence_scores.append(evidence_score(source))

    # Resolve a reliable Patient/Provider table before running any nearby
    # text rules.  This prevents provider names from entering pet_names when
    # OCR has placed both columns in one row or merged the headers.
    patient_provider = _patient_provider_bounds(records)
    if patient_provider:
        patient_records = [
            record for record in records
            if record["y"] > patient_provider["header_y"]
            and patient_provider["left"] <= record["x"] < patient_provider["right"]
            and not re.fullmatch(r"(?i)\s*(?:patient|provider)\s*:??\s*", record["text"])
        ]
        patient_records.sort(key=lambda record: (record["y"], record["x"]))
        table_candidates = []
        for record in patient_records:
            name = _pet_name(record["text"])
            if not name:
                continue
            previous = table_candidates[-1] if table_candidates else None
            if (
                previous
                and 0 < record["y"] - previous["y"] <= 35
                and abs(record["x"] - previous["x"]) <= 45
            ):
                combined = _pet_name(f'{previous["name"]} {name}')
                if combined:
                    previous["name"] = combined
                    previous["source"] += f' / {record["text"]}'
                    continue
            table_candidates.append({
                "name": name,
                "x": record["x"],
                "y": record["y"],
                "source": record["text"],
            })
        for candidate in table_candidates:
            add(candidate["name"], f'Patient column -> {candidate["source"]}')
        if names:
            return names, evidence

    # A side-by-side Client/Patient information card is a bounded identity
    # block, not a general nearby-text region.  Keep only its first identity
    # line and ignore the supporting attributes and later document sections.
    patient_card = _patient_card_identity(records)
    if patient_card:
        identity, heading, _, _ = patient_card
        add(identity["text"], f'Patient card -> {identity["text"]}')
        return names, evidence

    labels = []
    for record in records:
        text = record["text"].strip()
        if re.fullmatch(r"(?i)patient\s+details\s*:?", text):
            continue
        patient_label = _pet_label_value(text)
        if patient_label:
            label, value = patient_label
            labels.append((record, label))
            if value:
                add(value, text)
            continue

        for_label = _PET_FOR_LABEL.match(text)
        if for_label:
            add(for_label.group(1), text)
            continue

        if re.fullmatch(r"(?i)animal(?:\s+name)?", text):
            is_clinic_heading = text.casefold() == "animal" and any(
                nearby is not record
                and clinic_brand_word.search(nearby["text"])
                and abs(nearby["x"] - record["x"]) <= max(4 * median_height, 120)
                and abs(nearby["y"] - record["y"]) <= max(6 * median_height, 100)
                for nearby in records
            )
            is_after_table = (
                text.casefold() == "animal"
                and record["y"] >= pet_table_header_y
            )
            if not is_clinic_heading and not is_after_table:
                labels.append((record, text))

        species_bracket = re.search(
            r"\[\s*([A-Za-z][A-Za-z'’-]*(?:\s+[A-Za-z][A-Za-z'’-]*)?)"
            r"\s*,\s*(?:dog|canine|cat|feline)\s*\]",
            text,
            re.IGNORECASE,
        )
        if species_bracket:
            add(species_bracket.group(0), text)
            continue

        tagged_name = re.fullmatch(
            r"([A-Za-z][A-Za-z'’-]*(?:\s+[A-Za-z][A-Za-z'’-]*)?)"
            # A short alphabetic tag is a patient identifier (for example
            # ``Teddy (#A)``).  Long numeric tags are normally client/account
            # identifiers and must not turn an owner into a pet.
            r"\s*\(\s*#\s*[A-Z]{1,4}\s*\)",
            text,
        )
        if tagged_name:
            add(tagged_name.group(1), text)

    for label, label_text in labels:
        nearby = [
            record for record in records
            if record is not label
            and abs(record["y"] - label["y"]) <= 115
            and record["y"] >= label["y"] - 35
            and (
                abs(record["x"] - label["x"]) <= 180
                or (
                    abs(record["y"] - label["y"]) <= 35
                    and -30 <= record["x"] - label["x"] <= 450
                )
                or (
                    label_text.casefold().startswith("patient / pet identification")
                    and record["x"] - label["x"] <= 1000
                    and abs(record["y"] - label["y"]) <= 80
                )
            )
        ]
        nearby.sort(
            key=lambda record: (
                3 * abs(record["y"] - label["y"])
                + abs(record["x"] - label["x"]),
                abs(record["y"] - label["y"]),
            )
        )
        for candidate in nearby:
            name = _pet_name(candidate["text"])
            if name:
                add(name, f"{label_text} -> {candidate['text']}")
                break

    detail_words = re.compile(
        r"(?i)\b(?:species|breed|sex|gender|birth|dob|age|weight|"
        r"canine|feline|dog|cat|puppy|kitten|rabbit|bird|horse)\b"
    )

    # Patient blocks are commonly headed either ``Patient Details`` or just
    # ``Patient``.  Use the header's x-position and nearby animal attributes
    # so a following heading such as ``Total charges`` is never selected.
    for section_index, section in enumerate(records):
        if not re.fullmatch(r"(?i)\s*patient(?:\s+details)?\s*:?\s*", section["text"]):
            continue
        name_header = min(
            (
                record for record in records
                if record is not section
                and re.fullmatch(r"(?i)\s*name\s*:?\s*", record["text"])
                and 0 <= record["y"] - section["y"] <= 120
                and abs(record["x"] - section["x"]) <= 350
            ),
            key=lambda record: (
                record["y"] - section["y"],
                abs(record["x"] - section["x"]),
            ),
            default=None,
        )
        if name_header is None:
            continue
        value = min(
            (
                record for record in records
                if record is not name_header
                and _pet_name(record["text"])
                and (
                    (
                        record["x"] > name_header["x"]
                        and abs(record["y"] - name_header["y"]) <= 35
                    )
                    or (
                        0 < record["y"] - name_header["y"] <= 55
                        and abs(record["x"] - name_header["x"]) <= 200
                    )
                )
            ),
            key=lambda record: (
                abs(record["y"] - name_header["y"])
                + abs(record["x"] - name_header["x"]),
                abs(record["y"] - name_header["y"]),
            ),
            default=None,
        )
        if value:
            add(value["text"], f"Patient Details / Name -> {value['text']}")

        section_records = [
            record for record in records[section_index + 1:section_index + 10]
            if 0 <= record["y"] - section["y"] <= 260
            and abs(record["x"] - section["x"]) <= 260
        ]
        for position, candidate in enumerate(section_records):
            candidate_text = candidate["text"].strip()
            if not re.search(r"\(\s*#?\s*\d{2,}\s*\)", candidate_text):
                continue
            context = " ".join(item["text"] for item in section_records[position:])
            if detail_words.search(context):
                add(candidate_text, f"Patient section -> {candidate_text}")
                break
            if not re.search(
                r"(?i)\b(?:charges?|subtotal|total|invoice|summary|description|provider)\b",
                context[:120],
            ):
                add(candidate_text, f"Patient section -> {candidate_text}")
                break

    # Some forms place the pet name immediately above a standalone PATIENT
    # marker (for example a boxed patient card).  Require animal attributes
    # below the marker to distinguish it from an ordinary table heading.
    for section_index, section in enumerate(records):
        if not re.fullmatch(r"(?i)\s*patient\s*:?\s*", section["text"]):
            continue
        preceding = [
            record for record in records[max(0, section_index - 4):section_index]
            if 0 <= section["y"] - record["y"] <= 100
            and abs(record["x"] - section["x"]) <= 260
        ]
        following = records[section_index + 1:section_index + 7]
        context = " ".join(item["text"] for item in following)
        if not detail_words.search(context):
            continue
        for candidate in reversed(preceding):
            if _pet_name(candidate["text"]):
                add(candidate["text"], f"Patient section -> {candidate['text']}")
                break

    # The section may have no explicit Name label.  Handle that case
    # independently of the label-based block above.
    for section_index, section in enumerate(records):
        if not re.fullmatch(r"(?i)\s*patient(?:\s+details)?\s*:?\s*", section["text"]):
            continue
        nearby = [
            record for record in records[section_index + 1:section_index + 10]
            if 0 < record["y"] - section["y"] <= 260
            and abs(record["x"] - section["x"]) <= 260
        ]
        for position, candidate in enumerate(nearby):
            candidate_text = candidate["text"].strip()
            if not re.search(r"\(\s*#?\s*\d{2,}\s*\)", candidate_text):
                continue
            context = " ".join(item["text"] for item in nearby[position:])
            if detail_words.search(context):
                add(candidate_text, f"Patient section -> {candidate_text}")
                break

    # Patient sections may omit a separate Name label and place the pet
    # directly above Species, Sex, Birth, Age, or Weight details.
    detail_words = re.compile(
        r"(?i)\b(?:species|breed|sex|gender|birth|dob|age|weight|"
        r"canine|feline|dog|cat|puppy|kitten|rabbit|bird|horse)\b"
    )
    for i, section in enumerate(records):
        if not re.fullmatch(r"(?i)\s*patient\s+details\s*:?\s*", section["text"]):
            continue
        nearby = records[i + 1:i + 8]
        for offset, candidate in enumerate(nearby):
            candidate_text = candidate["text"].strip()
            if not re.search(r"\(\s*#?\s*\d{2,}\s*\)", candidate_text):
                continue
            context = " ".join(item["text"] for item in nearby[offset:])
            if detail_words.search(context):
                add(candidate_text, f"Patient Details -> {candidate_text}")
                break

    # Accept owner-reference layouts such as Nova (Mccullough) only when
    # nearby text confirms a species, avoiding ordinary owner names.
    owner_species = re.compile(
        r"^\s*([A-Za-z][A-Za-z'-]{1,30})\s*\(\s*"
        r"[A-Za-z][A-Za-z'-]{1,30}\s*\)"
        r"(?=.*\b(?:dog|cat|canine|feline|puppy|kitten|rabbit|bird|horse)\b)",
        re.IGNORECASE,
    )
    for i, record in enumerate(records):
        context = " ".join(item["text"] for item in records[i:i + 3])
        match = owner_species.match(context)
        if match:
            add(match.group(1), record["text"])

    # Recombine adjacent OCR fragments in the patient column, such as
    # Captain + Hook, before deduplicating repeated line-item rows.
    table = pet_table
    if table and table.get("patient") and not names:
        _, _, _, patient_rows, _, _ = _table_data(records, table)
        patient_rows = sorted(patient_rows, key=lambda row: (row["y"], row["x"]))
        fragments = []
        for row in patient_rows:
            fragment = _pet_name(row["text"])
            if not fragment:
                continue
            if (
                fragments
                and 0 <= row["y"] - fragments[-1]["y"] <= 35
                and abs(row["x"] - fragments[-1]["x"]) <= 80
                and len(fragments[-1]["text"].split()) < 2
            ):
                combined = f'{fragments[-1]["text"]} {fragment}'
                if _pet_name(combined):
                    fragments[-1] = {
                        "text": combined,
                        "x": fragments[-1]["x"],
                        "y": row["y"],
                        "source": f'{fragments[-1]["source"]} / {row["text"]}',
                    }
                    continue
            fragments.append({
                "text": fragment,
                "x": row["x"],
                "y": row["y"],
                "source": row["text"],
            })
        for fragment in fragments:
            add(fragment["text"], f'Patient column -> {fragment["source"]}')

    # Coordinate OCR may represent a table header and each provider as
    # separate records, so _table_layout() is not always able to form a full
    # table.  Use the stable Patient/Provider relationship directly and join
    # only fragments in the patient column before the provider's DVM/VMD.
    patient_headers = [] if names else [
        record for record in records
        if re.fullmatch(r"(?i)\s*patient\s*:?\s*", record["text"])
    ]
    for header in patient_headers:
        provider_headers = [
            record for record in records
            if re.fullmatch(r"(?i)\s*(?:provider|description)\s*:?\s*", record["text"])
            and abs(record["y"] - header["y"]) <= 55
        ]
        if not provider_headers:
            continue
        provider_positions = [item["x"] for item in provider_headers if item["x"] > header["x"]]
        if not provider_positions:
            continue
        provider_x = min(provider_positions)
        patient_records = [
            record for record in records
            if header["x"] - 40 <= record["x"] <= header["x"] + 180
            and record["y"] > header["y"]
            and record["text"] != header["text"]
        ]
        for provider in sorted(
            (
                record for record in records
                if re.search(r"(?i)\bD\.?\s*V\.?\s*M\.?\b|\bV\.?\s*M\.?\s*D\.?\b", record["text"])
                and abs(record["x"] - provider_x) <= 90
                and record["y"] > header["y"]
            ),
            key=lambda record: record["y"],
        ):
            fragments = [record for record in patient_records if record["y"] <= provider["y"] + 8]
            if not fragments:
                continue
            fragments.sort(key=lambda record: (record["y"], record["x"]))
            words = []
            previous_y = None
            for fragment in fragments[-3:]:
                piece = _pet_name(fragment["text"])
                if not piece:
                    continue
                if previous_y is None or fragment["y"] - previous_y <= 55:
                    words.append(piece)
                previous_y = fragment["y"]
            if words:
                candidate = " ".join(words)
                if _pet_name(candidate):
                    add(candidate, f"Patient column -> {candidate}")
                    break

    # Some invoices use a For column instead of Patient.  Require the
    # surrounding invoice-table headers before treating values below For as
    # pet names, so ordinary uses of the word "for" are ignored.
    for header in records:
        if not re.fullmatch(r"(?i)\s*for\s*:??\s*", header["text"]):
            continue
        nearby_headers = " ".join(
            record["text"] for record in records
            if abs(record["y"] - header["y"]) <= 55
        )
        if not re.search(r"(?i)\b(?:date|description|qty|quantity|price|amount)\b", nearby_headers):
            continue
        table_end = min(
            (
                record["y"] for record in records
                if record["y"] > header["y"] and _END_RE.match(record["text"])
            ),
            default=float("inf"),
        )
        table_patient_rows = (
            _table_data(records, table)[3]
            if table and table.get("patient") is header
            else None
        )
        candidates = [
            record for record in (
                table_patient_rows
                if table_patient_rows is not None
                else records
            )
            if record["y"] > header["y"]
            and record["y"] < table_end
            and 0 < record["y"] - header["y"] <= 900
            and abs(record["x"] - header["x"]) <= 45
        ]
        for candidate in sorted(candidates, key=lambda record: record["y"]):
            name = _pet_name(candidate["text"])
            if (
                name
                and len(name.split()) <= 2
                and not re.search(
                    r"(?i)\b(?:services?|old\s+balance|bordetella|heartworm|"
                    r"reminders?|microchip|subtotal|charges?|payment|balance)\b",
                    candidate["text"],
                )
            ):
                add(name, f"For column -> {candidate['text']}")
                break

    # Some invoices print the pet name and species together, with the
    # remaining patient attributes in the same OCR record.
    species_prefix = re.compile(
        r"^\s*([A-Za-z][A-Za-z.'’-]*(?:\s+[A-Za-z][A-Za-z.'’-]*)?)"
        r"\s+(?:canine|feline|dog|cat)\b(?P<details>.*)$",
        re.IGNORECASE,
    )
    patient_attribute = re.compile(
        r"(?i)\b(?:breed|age|weight|sex|gender|dob|birthday|"
        r"male|female|spayed|neutered|mn|fs|fn|"
        r"years?\s+old|yrs?\s+old|kgs?|lbs?)\b"
    )
    for record in records:
        match = species_prefix.match(record["text"])
        if match and (
            len(patient_attribute.findall(match.group("details"))) >= 2
            or re.search(
                r"(?i)\bpatient\s*(?:id|number|no\.?|#)\b",
                match.group("details"),
            )
        ):
            add(match.group(1), f"Species context -> {record['text']}")

    # A species line can be beside the pet name rather than below it.
    species_records = [
        record for record in records
        if _SPECIES_VALUE_RE.fullmatch(record["text"])
    ]
    page_width = (
        max(record["right"] for record in records)
        - min(record["left"] for record in records)
        if records else 0
    )
    patient_species_records = [
        record for record in records
        if re.search(
            r"(?i)\b(?:species\s*[:=-]?\s*)?(?:canine|feline|dog|cat)\b"
            r".*\bpatient\s*(?:id|number|no\.?|#)\b",
            record["text"],
        )
    ]
    for species_record in patient_species_records:
        candidates = []
        for candidate in records:
            if candidate is species_record:
                continue
            vertical = abs(candidate["y"] - species_record["y"])
            horizontal = abs(candidate["x"] - species_record["x"])
            if (
                vertical > max(12 * median_height, 240)
                or horizontal > max(page_width * 0.5, 20 * median_height)
            ):
                continue
            name = _pet_name(candidate["text"])
            if name:
                distance = (
                    vertical / max(median_height, 1.0)
                    + horizontal / max(page_width, 1.0)
                )
                candidates.append((distance, name, candidate["text"]))
        candidates.sort()
        if candidates and (
            len(candidates) == 1
            or candidates[0][0] < candidates[1][0] * 0.5
        ):
            _, name, source = candidates[0]
            add(name, f"Species context -> {source} / {species_record['text']}")

    partial_tag = re.compile(
        r"^\s*([A-Za-z][A-Za-z.'’-]*(?:\s+[A-Za-z][A-Za-z.'’-]*)?)"
        r"\s*\(\s*#?\s*$"
    )
    for species_record in species_records:
        nearby = [
            record for record in records
            if record is not species_record
            and abs(record["y"] - species_record["y"]) <= 35
            and abs(record["x"] - species_record["x"]) <= 1000
        ]
        for candidate in sorted(nearby, key=lambda record: abs(record["x"] - species_record["x"])):
            name = _pet_name(candidate["text"])
            if name:
                add(name, f"Species context -> {candidate['text']}")
        tagged_candidates = []
        for candidate in records:
            match = partial_tag.fullmatch(candidate["text"])
            if (
                not match
                or candidate["y"] > species_record["y"]
                or species_record["y"] - candidate["y"] > max(8 * median_height, 160)
                or abs(candidate["x"] - species_record["x"])
                > max(page_width * 0.2, 12 * median_height)
            ):
                continue
            tagged_candidates.append((candidate, match.group(1)))
        for candidate, name in sorted(
            tagged_candidates,
            key=lambda item: (
                species_record["y"] - item[0]["y"],
                abs(species_record["x"] - item[0]["x"]),
            ),
        ):
            add(name, f"Species context -> {candidate['text']} / {species_record['text']}")

    # OCR may split an Animal Name label and its value across records.  When
    # the value follows a client identifier on the next line, capture only the
    # trailing name after that identifier.
    for index, record in enumerate(records):
        if not re.fullmatch(r"(?i)\s*animal\s+name\s*:??\s*", record["text"]):
            continue
        for following in records[index + 1:index + 4]:
            match = re.search(
                r"\(\s*#?\s*\d{3,}\s*\)\s+([A-Za-z][A-Za-z'-]{1,30})\s*$",
                following["text"],
            )
            if match:
                add(match.group(1), f"Animal Name -> {match.group(1)}")
                break

    # A structurally identified patient field is authoritative for this
    # page.  Do not append shape-valid nearby words from weaker fallbacks
    # such as provider, description, price, or summary columns.
    if names:
        strongest = max(evidence_scores)
        threshold = strongest if strongest >= 90 else 65 if strongest >= 65 else strongest
        keep = [score >= threshold for score in evidence_scores]
        names = [name for name, include in zip(names, keep) if include]
        evidence = [item for item, include in zip(evidence, keep) if include]

    return names, evidence


def _table_layout(records):
    patterns = {
        "description": re.compile(
            r"^\s*(?:description|item\s*(?:name|description)?|"
            r"product\s*/?\s*service|product|service|medication|"
            r"procedure|treatment|details)\s*:?\s*$",
            re.I,
        ),
        "quantity": re.compile(
            r"^\s*(?:quantity(?:\s+subtotal|\s*[/\-]?\s*(?:units?|hours?))?|"
            r"qty(?:\s*[/\-]?\s*(?:units?|hours?))?)\s*:?\s*$",
            re.I,
        ),
        "price": re.compile(
            r"^\s*(?:(?:net|unit)\s+)?(?:price|rate)(?:\s*\([^)]*\))?\s*:?\s*$",
            re.I,
        ),
        "subtotal": re.compile(r"^\s*subtotal\s*:?\s*$", re.I),
        "discount": re.compile(
            r"^\s*(?:disc(?:ount)?\.?(?:\s*\([^)]*\))?|discount)\s*:?\s*$",
            re.I,
        ),
        "amount": re.compile(
            r"^\s*(?:line\s+(?:total|amount)|extended\s+(?:price|amount)|"
            r"net\s+(?:price|total)|amount|total(?:\s+(?:price|amount))?|"
            r"(?:(?:net|unit)\s+)?price(?:\s*\([^)]*\))?|cost|subtotal)\s*:?\s*$",
            re.I,
        ),
        "patient": re.compile(
            r"^\s*(?:patient(?:\s*/\s*pet)?(?:\s+name)?(?:\s+provider)?|"
            r"pet(?:\s+name)?|animal(?:\s+name)?|"
            r"ordered\s+for|services?\s+for|frequently\s+seen\s+for|for)\s*:?\s*$",
            re.I,
        ),
        "tax": re.compile(r"^\s*tax\s*:?\s*$", re.I),
    }
    candidates = {
        field: [record for record in records if pattern.search(record["text"])]
        for field, pattern in patterns.items()
    }
    tables = []
    amount_headers = [
        amount for amount in candidates["amount"]
        if any(
            abs(amount["y"] - description["y"]) <= 100
            for description in candidates["description"]
        )
    ]
    if not amount_headers:
        description_y = min(
            (record["y"] for record in candidates["description"]),
            default=float("inf"),
        )
        inline_prices = [
            record for record in records
            if record["y"] > description_y
            and "$" in record["text"]
            and _MONEY_RE.fullmatch(record["text"])
            and any(
                description["x"] < record["x"]
                for description in candidates["description"]
            )
        ]
        if inline_prices:
            median_x = sorted(record["x"] for record in inline_prices)[
                len(inline_prices) // 2
            ]
            amount_headers = [{
                "text": "Inferred Price",
                "x": median_x,
                "y": description_y,
            }]

    for description in candidates["description"]:
        quantities = [
            quantity for quantity in candidates["quantity"]
            if abs(quantity["y"] - description["y"]) <= 100
        ] or [None]
        for quantity in quantities:
            for amount in amount_headers:
                headings = [description, quantity, amount]
                headings = [record for record in headings if record is not None]
                if max(r["y"] for r in headings) - min(r["y"] for r in headings) > 100:
                    continue
                if quantity and abs(quantity["x"] - amount["x"]) < 60:
                    continue
                header_y = sum(r["y"] for r in headings) / len(headings)
                price = min(
                    candidates["price"],
                    key=lambda r: abs(r["y"] - header_y),
                    default=None,
                )
                if price and abs(price["y"] - header_y) > 180:
                    price = None
                subtotal = min(
                    candidates["subtotal"],
                    key=lambda r: abs(r["y"] - header_y),
                    default=None,
                )
                if subtotal and abs(subtotal["y"] - header_y) > 180:
                    subtotal = None
                discount = min(
                    candidates["discount"],
                    key=lambda r: abs(r["y"] - header_y),
                    default=None,
                )
                if discount and abs(discount["y"] - header_y) > 180:
                    discount = None
                tax = min(
                    candidates["tax"],
                    key=lambda r: abs(r["y"] - header_y),
                    default=None,
                )
                if tax and abs(tax["y"] - header_y) > 180:
                    tax = None
                patient = min(
                    candidates["patient"],
                    key=lambda r: abs(r["y"] - header_y),
                    default=None,
                )
                if patient and abs(patient["y"] - header_y) > 180:
                    patient = None
                tables.append({
                    "description": description,
                    "quantity": quantity,
                    "amount": amount,
                    "price": price,
                    "subtotal": subtotal,
                    "discount": discount,
                    "tax": tax,
                    "patient": patient,
                    "header_y": header_y,
                    "spread": max(r["y"] for r in headings)
                    - min(r["y"] for r in headings),
                    "amount_inferred": amount["text"] == "Inferred Price",
                })
    if not tables:
        return None

    def amount_priority(table):
        text = table["amount"]["text"].strip().casefold()
        if re.search(
            r"\b(?:line\s+total|extended\s+(?:price|amount)|net\s+total|"
            r"total(?:\s+(?:price|amount))?|amount)\b",
            text,
        ):
            return 0
        if text in {"net price", "price", "cost"} or "price (" in text:
            return 1
        if text == "unit price":
            return 2
        if text == "inferred price":
            return 3
        return 4

    return min(
        tables,
        key=lambda table: (
            amount_priority(table),
            table["spread"],
            -table["header_y"],
        ),
    )


def _table_data(records, table):
    header_y = max(
        table[field]["y"]
        for field in ("description", "quantity", "amount")
        if table.get(field)
    )
    description_x = table["description"]["x"]
    quantity_x = (
        table["quantity"]["x"] if table.get("quantity")
        else table["amount"]["x"]
    )
    description_limit = (description_x + quantity_x) / 2

    patient_provider = _patient_provider_bounds(records)
    patient_x = (
        patient_provider["patient_x"]
        if patient_provider
        else (table["patient"]["x"] if table["patient"] else None)
    )
    description_floor = (
        (patient_x + description_x) / 2
        if patient_x is not None and patient_x < description_x
        else float("-inf")
    )
    section_ends = []
    for record in records:
        footer_section = bool(_FOOTER_SECTION_RE.fullmatch(record["text"]))
        if (
            record["y"] <= header_y
            or not (
                _TABLE_END_RE.search(record["text"])
                or footer_section
            )
            or not (
                record["x"] > description_limit
                or footer_section
                or re.match(
                    r"(?i)^\s*(?:comments?|reminders?|upcoming\s+appointments?)\b",
                    record["text"],
                )
            )
        ):
            continue
        section_ends.append(record["y"])
        if _SUMMARY_RE.search(record["text"]):
            summary_amounts = [
                candidate for candidate in records
                if candidate["x"] > record["x"]
                and abs(candidate["y"] - record["y"]) <= 20
                and _MONEY_RE.fullmatch(candidate["text"])
            ]
            section_ends.extend(
                min(record["y"], amount["y"]) - 0.1
                for amount in summary_amounts
            )
    table_end = min(section_ends, default=float("inf"))
    data = [
        record for record in records
        if header_y < record["y"] < table_end
    ]

    numeric_fields = [
        field for field in (
            "quantity", "price", "discount", "subtotal", "tax", "amount"
        )
        if table.get(field)
        and not (
            field in {"price", "subtotal"}
            and abs(table[field]["x"] - table["amount"]["x"]) < 60
        )
    ]
    columns = {field: table[field]["x"] for field in numeric_fields}
    ordered_columns = sorted(columns, key=columns.get)

    def numeric_field(record):
        index = min(
            range(len(ordered_columns)),
            key=lambda i: abs(record["x"] - columns[ordered_columns[i]]),
        )
        field = ordered_columns[index]
        lower = (
            description_limit
            if index == 0
            else (columns[ordered_columns[index - 1]] + columns[field]) / 2
        )
        upper = (
            float("inf")
            if index == len(ordered_columns) - 1
            else (columns[field] + columns[ordered_columns[index + 1]]) / 2
        )
        return field if lower <= record["x"] < upper else None

    descriptions = [
        record for record in data
        if description_floor < record["x"] < description_limit
        and re.search(r"[A-Za-z].*[A-Za-z]", record["text"])
        and not _TABLE_END_RE.fullmatch(record["text"])
    ]
    numeric_description_tokens = [
        record for record in data
        if description_floor < record["x"] < description_limit
        and re.fullmatch(r"\d{1,3}", record["text"].strip())
    ]
    for token in numeric_description_tokens:
        preceding = [
            record for record in descriptions
            if 0 < token["y"] - record["y"] <= 55
            and abs(token["x"] - record["x"]) <= 100
        ]
        if preceding:
            description = max(preceding, key=lambda record: record["y"])
            merged = description.copy()
            merged["text"] = f'{description["text"].rstrip()} {token["text"].strip()}'
            descriptions[descriptions.index(description)] = merged
            descriptions.sort(key=lambda record: record["y"])
    amount_rows = [
        record for record in data
        if (
            table.get("amount_inferred")
            and "$" in record["text"]
            and _MONEY_RE.fullmatch(record["text"])
        )
        or (
            not table.get("amount_inferred")
            and numeric_field(record) == "amount"
        )
    ]
    if patient_provider:
        patient_header_y = patient_provider["header_y"]
        patient_rows = [
            record for record in data
            if record["y"] > patient_header_y
            if patient_provider["left"] <= record["x"] < patient_provider["right"]
            and _pet_name(record["text"])
        ]
    else:
        patient_header_y = (
            table["patient"]["y"] if table.get("patient") else header_y
        )
        patient_rows = [
            record for record in data
            if record["y"] > patient_header_y
            if table.get("patient")
            and abs(record["x"] - patient_x)
            <= max(100, abs(description_x - patient_x) * 0.35)
            and _pet_name(record["text"])
        ]
    patient_rows.sort(key=lambda record: record["y"])
    merged_patient_rows = []
    for record in patient_rows:
        previous = merged_patient_rows[-1] if merged_patient_rows else None
        line_gap = record["y"] - previous["y"] if previous else float("inf")
        if (
            previous
            and 0 < line_gap <= 40
            and abs(record["x"] - previous["x"]) <= 35
        ):
            merged_patient_rows[-1] = {
                **previous,
                "text": f'{previous["text"]} {record["text"]}',
                "y": (previous["y"] + record["y"]) / 2,
            }
        else:
            merged_patient_rows.append(record)
    patient_rows = merged_patient_rows
    return data, descriptions, amount_rows, patient_rows, numeric_field, columns


# ============================================================
# LAYOUT-BASED LINE-ITEM ENGINE
# Column roles come from the table header; rows are anchored on the amount
# column. No clinic names, file names or fixed coordinates are used.
# ============================================================

# Order matters: each pattern masks what it matched ("Total Price" before "Price").
_ROLE_PATTERNS = [(role, re.compile(r"(?<![a-z])(?:" + pattern + r")(?![a-z])", re.I)) for role, pattern in (
    ("date", r"(?:service\s*)?date(?:\s*of\s*service)?"),
    ("amount0", r"total\s*(?:w\s*/\s*|with\s+)discount|line\s*(?:total|amount)|"
                r"total\s*(?:price|amount|charges?)|net\s*(?:total|price|amount)|"
                r"ext(?:ended|\.)?\s*(?:price|amount)"),
    ("subtotal", r"sub\s*-?\s*total"),
    ("amount1", r"tota(?:l)?"),
    ("amount2", r"amount|(?<!description of )charges?|extension"),
    ("price", r"(?:unit|list)\s*(?:price|cost)|pric(?:e)?(?:\s*\([^)]*\))?|rate|fee|cost"),
    ("discount", r"disc(?:ount)?\.?(?:\s*[%$])?"),
    ("tax", r"tax(?:\s*[%$])?"),
    ("quantity", r"qty\.?|quantity|ounty|units?|items"),
    ("description", r"description(?:\s*of\s*(?:services?|charges?))?|pr[oe]ducts?\s*/\s*services?|item(?:\s*(?:name|description))?|"
                    r"orders?|services?|procedure|medication|treatment|products?|details"),
    ("staff", r"staff(?:\s*(?:name|member))?|provider|doctor|member"),
    ("patient", r"patient(?:\s*name)?|pet(?:\s*name)?|for"),
    ("code", r"code"),
)]
# A line that starts like this closes the item table.
_END_RE = re.compile(
    r"(?i)^\W*(?:(?:(?:patient|invoice|items?|item\s*\(\s*s\s*\))\s*)?sub\s*-?\s*total|(?:invoice|grand|order)\s*total|"
    r"total\s+(?:for|discount|charges?)\b|total(?:\s*(?:due|amount|invoice|paid|tax))?\s*(?:[:$\d]|$)|"
    r"(?:sales\s*)?tax\s*(?:[:$\d(]|$)|"
    r"(?:old|new|previous|prior|invoice|account)?\s*balance|amount\s*(?:due|paid|remaining)|"
    r"payments?\s*(?:[:$\d]|$|history|method)|paid\s+(?:in|to)\b|reminders?\b|instructions?\s*:?\s*$|"
    r"comments?\s*:?\s*$|notes?\s*:?\s*$|manual\s*:?\s*$|upcoming\s|invoice\s+summary|"
    r"rebill\s+generated\b|patient\s+name\s+not\s+on\s+original\s+invoice|checked\s+by\b|"
    r"sent\s+to\s*:|ship(?:ped)?\s+to\s*:|clinic\s*(?:\(\s*s\s*\))?\s*:|"
    r"shipping\s+speed\s*:|pet(?:s|\s*\(\s*s\s*\))?\s+information\s*:)"
)
_NOT_PROCEDURE_RE = re.compile(
    r"(?i)\b(?:payment|visa|master\s*card|amex|american\s+express|care\s*credit|scratch\s*pay|"
    r"balance|baliance|deposit|change\s+due|(?:customer|account)\s+credit|credit\s+used|tender(?:ed)?|"
    r"credit\s+card(?!\s+transaction\s+fee)|manual(?=\s*:)|payjunction|thank\s+you|sub\s*-?\s*total|"
    r"your\s+(?:tech|doctor|veterinarian|vet)\s+today\s+was)\b"
)
_NUMBER_RE = re.compile(r"\(?-?\$?-?\s?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?\)?-?")
_FLAG_SUFFIX_RE = re.compile(
    r"(?<=[\d)])\s*(?:\+\s*(?i:tx|tax|x)|\+|\(\s*[TtXx]\s*\)|[TtXx]|\*+|"
    r"(?i:each|ea|services?|vials?|ml(?:\(s\))?|tab(?:let)?(?:s|\(s\))?|"
    r"cap(?:sule)?(?:s|\(s\))?|bottles?|doses?))\s*$"
)
_QUANTITY_CELL_RE = re.compile(
    r"^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"[A-Za-z][A-Za-z0-9./()\-]*(?:\s+[A-Za-z][A-Za-z0-9./()\-]*)*\s*$"
)
_QUANTITY_PREFIX_RE = re.compile(
    # Keep the first numeric token when a quantity cell also contains a
    # unit/annotation, e.g. ``1 10ml vial`` or ``100 each``.  The old
    # expression only handled a number immediately followed by letters and
    # therefore missed numeric prefixes followed by another numeric token.
    r"^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?=(?:\s*(?:\d+\s*[A-Za-z]|[A-Za-z]))|\s*$)"
)
_QUANTITY_SUFFIX_RE = re.compile(
    r"(?i)(?<![\w.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(?:ea(?:ch)?|units?|bags?(?:\s*\(\s*s\s*\))?|bottles?|tubes?|vials?|"
    r"services?|doses?|tabs?(?:lets?)?(?:\s*\(\s*s\s*\))?|"
    r"caps?(?:ules?)?(?:\s*\(\s*s\s*\))?)\s*$"
)
_DATE_CELL_RE = re.compile(
    r"(?i)^\s*(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}[ -][a-z]{3}[ -]\d{2,4}|"
    r"[a-z]{3}\.? \d{1,2},? \d{4})"
)
_CALLOUT_RE = re.compile(r"(?i)\bsmart\s*tag\b|\bwww\.|https?://|\bregister\b|\bidtag\.com\b")
_PROSE_RE = re.compile(
    r"(?i)\b(?:shake\s+well|give\s+\S+|keep\s+in\s+the|expires?\s+\d+|"
    r"please\s+(?:give|call|allow)|directed\s+(?:otherwise|by)|refrigerat|"
    r"mixing\s+with\s+water|until\s+(?:gone|finished)|side[- ]effects?|feed\s+at\s+least|"
    r"do\s+not\s+(?:use|return)|thank\s+you)\b"
)
_PATIENT_WEIGHT_RE = re.compile(
    r"(?i)^\s*(?:(?:animal|today'?s)\s+)?weight\s*(?:\([^)]*\))?\s*:?"
    r"\s*(?:\d+(?:[.,]\d+)?\s*(?:lbs?|ibs?|kgs?|g|kg)?)?\s*$"
)
_SPECIES_VALUE_RE = re.compile(
    r"(?i)^\s*(?:(?:species|animal\s+type)\s*[:=-]?\s*)?"
    r"(?:canine|feline|dog|cat|puppy|kitten|rabbit|bird|horse)"
    r"(?:\s*[,(/-].*)?\s*$"
)
_TABLE_HEADER_ONLY_RE = re.compile(
    r"(?i)^\s*(?:description(?:\s+of\s+(?:charges|services))?|"
    r"item(?:\s+(?:description|name))?|pr[oe]ducts?(?:\s*/\s*services?)?|"
    r"services?|qty|quantity|units?|items?|unit\s+price|price|amount|"
    r"total|tax|date|staff(?:\s+member)?|patient|provider)\s*:?\s*$"
)


def _is_patient_weight_description(text):
    return bool(_PATIENT_WEIGHT_RE.fullmatch(str(text or "")))


def _is_table_header_description(text):
    return bool(_TABLE_HEADER_ONLY_RE.fullmatch(str(text or "")))


def _strip_instruction_fragments(text, preserve_billed_row=False):
    if preserve_billed_row:
        return str(text or "").strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", str(text or "").strip())
    return " ".join(
        part.strip() for part in parts
        if part.strip() and not _PROSE_RE.search(part)
    ).strip()


def _numeric(text):
    """Return (Decimal, printed_number) for a pure number cell, else None."""
    token = _FLAG_SUFFIX_RE.sub("", str(text).strip()).strip()
    token = re.sub(r"(?i)^s(?=\s*\d)", "$", token, count=1)
    if not any(c.isdigit() for c in token) or not _NUMBER_RE.fullmatch(token):
        return None
    negative = "(" in token or "-" in token
    printed = re.sub(r"[^\d.]", "", token)
    try:
        value = Decimal(printed)
    except ArithmeticError:
        return None
    return (-value if negative else value), ("-" if negative else "") + printed


def _is_complete_total_line_item(description, quantity, amount):
    return bool(
        re.search(r"\btotal\b", str(description or ""), re.I)
        and _numeric(quantity) is not None
        and _numeric(amount) is not None
    )


def _overlapping_description_fragments(left, right):
    a = re.findall(r"[a-z0-9]+", str(left or "").casefold())
    b = re.findall(r"[a-z0-9]+", str(right or "").casefold())
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < 2:
        return False
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return any(long[i:i + len(short)] == short for i in range(len(long) - len(short) + 1))


def _cell(source, text, x0, x1):
    return {**source, "text": text.strip(), "x0": x0, "x1": x1, "cx": (x0 + x1) / 2}


def _slice(cell, start, end):
    """Cut part of a detection, placing it proportionally along the box."""
    unit = (cell["x1"] - cell["x0"]) / max(1, len(cell["text"]))
    return _cell(cell, cell["text"][start:end], cell["x0"] + unit * start, cell["x0"] + unit * end)


def _page_slant(quads):
    """Angle (within 6 degrees) at which box centres line up best into text rows."""
    if len(quads) < 6:
        return 0.0
    centres = [(sum(p[0] for p in q) / len(q), sum(p[1] for p in q) / len(q)) for q in quads]
    heights = sorted(min(math.dist(q[0], q[1]), math.dist(q[1], q[2])) for q in quads)
    tolerance = max(2.0, 0.4 * heights[len(heights) // 2])

    def alignment(degrees):
        slope = math.tan(math.radians(degrees))
        points = sorted((y - x * slope, x) for x, y in centres)
        total = 0.0
        for index, (y, x) in enumerate(points):
            for other_y, other_x in points[index + 1:]:
                if other_y - y >= tolerance:
                    break
                total += (1 - (other_y - y) / tolerance) * math.sqrt(abs(other_x - x))
        return total

    best = max((step / 4 for step in range(-24, 25)), key=lambda a: (alignment(a), -abs(a)))
    return math.radians(best)


def _cells(raw_output, turn, skew=None):
    """Boxes -> upright, de-skewed cells. ``turn`` is 0/90/180/270 degrees."""
    cos_t, sin_t = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[turn]
    boxes = []
    for item in raw_output or []:
        if not isinstance(item, dict) or not str(item.get("text", "")).strip() or not item.get("box"):
            continue
        points = [(float(x) * cos_t - float(y) * sin_t, float(x) * sin_t + float(y) * cos_t)
                  for x, y in item["box"]]
        boxes.append((str(item["text"]).strip(), points, float(item.get("score", 1.0))))
    if skew is None:
        skew = _page_slant([points for _, points, _ in boxes])
    cos_s, sin_s = math.cos(-skew), math.sin(-skew)
    cells = []
    for text, points, score in boxes:
        points = [(x * cos_s - y * sin_s, x * sin_s + y * cos_s) for x, y in points]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        height = max(ys) - min(ys)
        if len(points) == 4:  # true text height, unaffected by residual slant
            sides = [math.dist(points[i], points[(i + 1) % 4]) for i in (0, 1)]
            height = min(height, min(sides))
        cell = {"text": text, "x0": min(xs), "x1": max(xs), "cx": (min(xs) + max(xs)) / 2,
                "cy": (min(ys) + max(ys)) / 2, "h": max(1.0, height), "score": score}
        # Split adjacent currency values even when OCR omits the space between them.
        money_parts = list(re.finditer(r"\$\s*\d[\d,]*\.\d{2}", text))
        adjacent_money = (
            len(money_parts) > 1
            and not text[:money_parts[0].start()].strip()
            and not text[money_parts[-1].end():].strip()
            and all(
                not text[left.end():right.start()].strip()
                for left, right in zip(money_parts, money_parts[1:])
            )
        )
        parts = list(re.finditer(r"\S+", text))
        if adjacent_money:
            cells.extend(_slice(cell, part.start(), part.end()) for part in money_parts)
        elif len(parts) > 1 and all(re.search(r"\d\.\d\d", p.group()) and _numeric(p.group()) for p in parts):
            cells.extend(_slice(cell, p.start(), p.end()) for p in parts)
        else:
            cells.append(cell)
    for cell in cells:
        cell["warped"] = turn != 0 or abs(skew) > 0.005
        cell["turn"], cell["skew"] = turn, skew
    return sorted(cells, key=lambda c: (c["cy"], c["x0"]))


def _header_roles(cell):
    """Column headers inside one detection; [] if it is ordinary text."""
    text = cell["text"]
    if len(text) > 60:
        return []
    chars, offsets = [], []
    for i, char in enumerate(text):
        if i and text[i - 1].islower() and char.isupper():
            chars.append(" ")
            offsets.append(i)
        chars.append(char)
        offsets.append(i)
    masked, found = "".join(chars), []
    for role, pattern in _ROLE_PATTERNS:
        for match in pattern.finditer(masked):
            found.append((role, offsets[match.start()], offsets[match.end() - 1] + 1))
        masked = pattern.sub(lambda m: " " * len(m.group()), masked)
    remainder = re.sub(r"\([^)]*\)", " ", masked)
    if len(re.findall(r"[a-z]", remainder, re.I)) > 3 or re.search(r"\d", remainder):
        compact_masked, compact_found = "".join(chars), []
        for role, pattern in _ROLE_PATTERNS:
            compact_pattern = re.compile(
                pattern.pattern[len("(?<![a-z])(?:"):-len(")(?![a-z])")],
                pattern.flags,
            )
            for match in compact_pattern.finditer(compact_masked):
                compact_found.append(
                    (role, offsets[match.start()], offsets[match.end() - 1] + 1)
                )
            compact_masked = compact_pattern.sub(
                lambda m: " " * len(m.group()), compact_masked
            )
        compact_remainder = re.sub(r"\([^)]*\)", " ", compact_masked)
        if len(compact_found) < 2 or re.search(r"[a-z\d]", compact_remainder, re.I):
            return []
        found = compact_found
    if len(found) == 1:
        return [(found[0][0], cell)]
    return [(role, _slice(cell, start, end)) for role, start, end in sorted(found, key=lambda f: f[1])]


def _find_headers(cells):
    """Every header band holding a description column and an amount column."""
    headers, used_until = [], float("-inf")
    for anchor in cells:
        if anchor["cy"] <= used_until or not (
                {"description", "quantity", "amount0", "amount1", "amount2", "subtotal", "price"}
                & {r for r, _ in _header_roles(anchor)}):
            continue
        if any(
            _numeric(cell["text"]) and re.search(r"\d\.\d\d", cell["text"])
            and abs(cell["cy"] - anchor["cy"]) <= 0.4 * anchor["h"]
            for cell in cells
        ):
            continue
        # A photographed page can be slanted more here than elsewhere (perspective),
        # so look along a narrow cone and then level this table by its own header.
        band, edges = [], [anchor, anchor]
        for cell in sorted(cells, key=lambda c: abs(c["cx"] - anchor["cx"])):
            side = cell["cx"] >= anchor["cx"]
            last = edges[side]
            # A line that carries money is a data row, never part of the header.
            priced = any(re.search(r"\d\.\d\d", c["text"]) and _numeric(c["text"])
                         and abs(c["cy"] - cell["cy"]) <= 0.4 * anchor["h"] for c in cells)
            if (_header_roles(cell) and not priced and abs(cell["cy"] - last["cy"])
                    <= 1.4 * anchor["h"] + 0.07 * abs(cell["cx"] - last["cx"])):
                band.append(cell)
                edges[side] = cell
        slope = _header_slope(band, anchor["h"])
        columns = sorted((pair for c in band for pair in _header_roles(c)), key=lambda p: p[1]["x0"])
        for index in range(len(columns) - 1, 0, -1):
            (role, cell), (before, head) = columns[index], columns[index - 1]
            if role == before == "description" and cell["x0"] - head["x1"] <= 2 * head["h"]:
                columns[index - 1:index + 1] = [(role, {**head, "x1": cell["x1"], "cx": (head["x0"] + cell["x1"]) / 2})]
        roles = [r for r, _ in columns]
        if "description" not in roles and "quantity" not in roles:
            amount_role = next((r for r in ("amount0", "amount1", "amount2", "subtotal") if r in roles), None)
            amount_head = next((c for r, c in columns if r == amount_role), None)
            if amount_head is None:
                continue
            body, end_y = [], float("inf")
            for cell in cells:
                if cell["cy"] <= anchor["cy"] + 0.5 * anchor["h"]:
                    continue
                if _END_RE.search(cell["text"]):
                    end_y = min(end_y, cell["cy"])
                elif cell["cy"] < end_y:
                    body.append(cell)
            amounts = [c for c in body if _numeric(c["text"])
                       and c["cx"] >= amount_head["x0"] - 2 * anchor["h"]]
            numbers = [c for c in body if "$" not in c["text"] and _numeric(c["text"])
                       and c["cx"] < amount_head["x0"] - anchor["h"]]
            texts = [c for c in body if _numeric(c["text"]) is None
                     and re.search(r"[A-Za-z]{2}", c["text"])
                     and c["cx"] < amount_head["x0"] - anchor["h"]
                     and not _DATE_CELL_RE.fullmatch(c["text"])]

            def clusters(values, key, tolerance):
                groups = []
                for cell in sorted(values, key=key):
                    if not groups or key(cell) - key(groups[-1][-1]) > tolerance:
                        groups.append([])
                    groups[-1].append(cell)
                return groups

            numeric_groups = clusters(numbers, lambda c: c["cx"], max(2 * anchor["h"], 0.012 * amount_head["cx"]))
            text_groups = clusters(texts, lambda c: c["x0"], max(2 * anchor["h"], 0.012 * amount_head["cx"]))
            if len(amounts) >= 2 and numeric_groups and len(max(numeric_groups, key=len)) >= 2 and text_groups:
                quantity_cells = max(numeric_groups, key=len)
                quantity_head = _cell(
                    anchor, "", min(c["x0"] for c in quantity_cells) - anchor["h"],
                    max(c["x1"] for c in quantity_cells) + anchor["h"],
                )
                description_cells = text_groups[0]
                description_end = (text_groups[1][0]["x0"] - anchor["h"] if len(text_groups) > 1
                                   else quantity_head["x0"] - anchor["h"])
                columns.append(("description", _cell(
                    anchor, "", min(c["x0"] for c in description_cells) - anchor["h"], description_end,
                )))
                for group in text_groups[1:]:
                    center = sorted(c["cx"] for c in group)[len(group) // 2]
                    columns.append(("staff", _cell(
                        anchor, "", min(c["x0"] for c in group) - anchor["h"], center + anchor["h"],
                    )))
                columns.append(("quantity", quantity_head))
                columns.sort(key=lambda pair: pair[1]["x0"])
                roles = [r for r, _ in columns]
        if ("description" not in roles and "quantity" in roles
                and {"amount0", "amount1", "amount2", "subtotal", "price"} & set(roles)):
            # The unnamed text column is the widest gap left of Quantity.
            starts = [0.0] + [c["x1"] for _, c in columns]
            gaps = [(columns[i][1]["x0"] - starts[i], i) for i in range(roles.index("quantity") + 1)]
            _, slot = max(gaps)
            high = columns[slot][1]["x0"] - anchor["h"]
            virtual = _cell(columns[slot][1], "", min(starts[slot] + anchor["h"], high - 1), high)
            columns.insert(slot, ("description", virtual))
            roles.insert(slot, "description")
        if "description" not in roles:
            continue
        amount = next((r for r in ("amount0", "amount1", "amount2", "subtotal", "price") if r in roles), None)
        if not amount:
            continue
        target = max((c for r, c in columns if r == amount), key=lambda c: c["cx"])
        named = next(c for r, c in columns if r == "description")
        if target["cx"] <= named["x0"]:
            continue
        levels = [c["cy"] - slope * (c["cx"] - anchor["cx"]) for _, c in columns]
        if max(levels) - min(levels) > 2.8 * anchor["h"]:
            continue
        used_until = max(c["cy"] for _, c in columns)
        headers.append({"columns": columns, "amount": target, "bottom": max(levels), "slope": slope,
                        "origin": anchor["cx"], "top": min(levels), "h": anchor["h"]})
    return headers


def _header_slope(band, h):
    """Slope of a straight header line; 0 unless three or more headers clearly agree."""
    if len(band) < 3:
        return 0.0
    mean_x = sum(c["cx"] for c in band) / len(band)
    mean_y = sum(c["cy"] for c in band) / len(band)
    spread = sum((c["cx"] - mean_x) ** 2 for c in band)
    if not spread:
        return 0.0
    slope = sum((c["cx"] - mean_x) * (c["cy"] - mean_y) for c in band) / spread
    straight = all(abs(c["cy"] - mean_y - slope * (c["cx"] - mean_x)) <= 0.6 * h for c in band)
    return slope if straight and 0.012 < abs(slope) < 0.1 else 0.0


def _column_of(cell, columns):
    """Index of the header column a data cell belongs to (by boundaries, not nearest point)."""
    for index, (_, head) in enumerate(columns[:-1]):
        following = columns[index + 1][1]
        if cell["cx"] < (head["x1"] + following["x0"]) / 2:
            return index
    return len(columns) - 1


def _table_rows(cells, header, limit_y, strict_description_boundary=False):
    """Reconstruct complete rows below one header."""
    columns, h = header["columns"], header["h"]
    if header.get("slope"):
        cells = [{**c, "cy": c["cy"] - header["slope"] * (c["cx"] - header["origin"])} for c in cells]
    description = next(i for i, (r, _) in enumerate(columns) if r == "description")
    head = columns[description][1]
    left = head["x0"] - (0.5 if strict_description_boundary else 2) * h
    if description:
        previous_role, previous = columns[description - 1]
        left = (previous["x0"] - 2 * h if previous_role == "code" else
                head["x0"] - max(h * 0.5, 0.35 * (head["x0"] - previous["x1"])))
    later = columns[description + 1:]
    right = later[0][1]["x0"] - 0.4 * h if later else header["amount"]["x0"]
    has_quantity = any(r == "quantity" for r, _ in columns)
    quantity_head = next((c for r, c in columns if r == "quantity"), None)

    def quantity_token_in_column(cell, start, end):
        if quantity_head is None or not cell["text"]:
            return False
        center = cell["x0"] + (
            (start + end) / (2 * len(cell["text"]))
        ) * (cell["x1"] - cell["x0"])
        return (
            quantity_head["x0"] - 3 * h
            <= center
            <= quantity_head["x1"] + 3 * h
        )

    body, last_y = [], header["bottom"]
    for cell in cells:
        if not header["bottom"] + 0.5 * h < cell["cy"] < limit_y:
            continue
        if _END_RE.search(cell["text"]):
            limit_y = min(limit_y, cell["cy"] - 0.6 * cell["h"])
            continue
        body.append(cell)
    body = [c for c in body if c["cy"] < limit_y]

    anchors, quantities, texts, others, description_numbers = [], [], [], [], []
    staff_names = {
        re.sub(r"\s+", " ", cell["text"]).strip()
        for cell in body
        if columns[_column_of(cell, columns)][0] == "staff"
        and re.search(r"[A-Za-z]{2}", cell["text"])
        and not re.search(r"\d", cell["text"])
    }
    for cell in body:
        number = _numeric(cell["text"])
        role, column_head = columns[_column_of(cell, columns)]
        if (
            number is not None
            and has_quantity
            and role in {"amount0", "amount1", "amount2", "subtotal", "price"}
            and column_head is header["amount"]
            and "$" not in cell["text"]
            and not re.match(r"^\s*#\s*\d", cell["text"])
            and quantity_token_in_column(cell, 0, len(cell["text"]))
            and abs(cell["cx"] - quantity_head["cx"])
            <= abs(cell["cx"] - column_head["cx"]) + 1.5 * h
        ):
            role, column_head = "quantity", quantity_head
        text_in_description = left <= cell["cx"] < right
        if description and columns[description - 1][0] == "code":
            text_in_description = cell["x0"] < right and cell["x1"] > head["x0"]
        quantity_cell = None
        if has_quantity and role == "staff" and quantity_head is not None:
            trailing_number = re.search(
                r"(?<![\d.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*$",
                cell["text"],
            )
            if trailing_number and cell["x1"] > quantity_head["x0"]:
                token_center = cell["x0"] + (
                    (trailing_number.start(1) + trailing_number.end(1))
                    / (2 * max(1, len(cell["text"])))
                ) * (cell["x1"] - cell["x0"])
                if quantity_head["x0"] - 0.5 * h <= token_center <= quantity_head["x1"] + 0.5 * h:
                    quantities.append(_slice(
                        cell, trailing_number.start(1), trailing_number.end(1)
                    ))
                    prefix = cell["text"][:trailing_number.start(1)].strip()
                    if prefix:
                        others.append(_slice(cell, 0, trailing_number.start(1)))
                    continue
        suffix_quantity = _QUANTITY_SUFFIX_RE.search(cell["text"]) if has_quantity else None
        if (
            suffix_quantity
            and quantity_head is not None
            and not re.match(r"^\s*#\s*\d", cell["text"])
            and cell["x1"] >= quantity_head["x0"] - 2 * h
            and cell["x0"] < right
        ):
            quantity_cell = _slice(
                cell, suffix_quantity.start(1), suffix_quantity.end(1)
            )
            quantities.append(quantity_cell)
            if cell["text"][:suffix_quantity.start()].strip():
                texts.append(_slice(cell, 0, suffix_quantity.start()))
            continue
        # "1 Exam" style cells: quantity and description read as one detection.
        merged = re.match(
            r"^(\d{1,4}(?:\.\d+)?)(?:\s+(?=\S*[A-Za-z:(*])|(?=[A-Za-z:(*]))",
            cell["text"],
        )
        if (has_quantity and merged and cell["x0"] < right and cell["x1"] > left
                and any(r == "quantity" and c["x0"] < head["x1"] and c["x1"] > cell["x0"] - 2 * h for r, c in columns)):
            link = id(cell)
            quantity_part = _slice(cell, 0, merged.end(1))
            description_part = _slice(cell, merged.end(), len(cell["text"]))
            quantity_part["_merged_quantity_link"] = link
            description_part["_merged_quantity_link"] = link
            quantities.append(quantity_part)
            texts.append(description_part)
        elif (
            number is not None
            and role == "description"
            and text_in_description
            and re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", cell["text"])
        ):
            description_numbers.append(cell)
        elif number and column_head is header["amount"] and cell["x1"] >= column_head["x0"] - 1.5 * h:
            anchors.append(cell)
        elif role == "quantity" and "$" not in cell["text"]:
            quantity_match = (_QUANTITY_CELL_RE.fullmatch(cell["text"])
                              or _QUANTITY_PREFIX_RE.match(cell["text"]))
            if not quantity_match:
                numeric_tokens = list(re.finditer(
                    r"(?<![\d.])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\d.])",
                    cell["text"],
                ))
                if len(numeric_tokens) == 1:
                    quantity_match = numeric_tokens[0]
            if not number and not quantity_match:
                others.append(cell)
                continue
            quantity_span = (
                (quantity_match.start(1), quantity_match.end(1))
                if quantity_match else (0, len(cell["text"]))
            )
            if not quantity_token_in_column(cell, *quantity_span):
                others.append(cell)
                continue
            quantities.append(
                _slice(cell, quantity_match.start(1), quantity_match.end(1))
                if quantity_match and not number else cell
            )
        elif (not number and re.search(r"[A-Za-z]{2}", cell["text"]) and text_in_description
              and not (_DATE_CELL_RE.fullmatch(cell["text"]))
              and (role != "code" or re.match(r"^\S+\s+\S+", cell["text"]))):
            texts.append(cell)
        else:
            others.append(cell)

    for numeric_cell in description_numbers:
        preceding = [
            text for text in texts
            if -0.5 * h <= numeric_cell["cy"] - text["cy"] <= 2 * h
            and re.search(
                r"(?i)(?:\bof|\bx|\bcount|\bct|\bquantity)\s*[,;:.-]*$",
                text["text"],
            )
        ]
        context = min(
            preceding,
            key=lambda text: abs(numeric_cell["cy"] - text["cy"]),
            default=None,
        )
        if context:
            texts.append(numeric_cell)
        else:
            others.append(numeric_cell)

    texts = [
        cell for cell in texts
        if not re.search(r"(?i)\bwww\.|https?://|\bidtag\.com\b", cell["text"])
        and not (
            _PROSE_RE.search(cell["text"])
            and not any(
                abs(cell["cy"] - anchor["cy"])
                <= 0.85 * min(cell["h"], anchor["h"])
                for anchor in anchors
            )
        )
        and not (
            _CALLOUT_RE.search(cell["text"])
            and not any(abs(cell["cy"] - anchor["cy"]) <= 0.85 * min(cell["h"], anchor["h"])
                        for anchor in anchors)
        )
    ]

    anchors.sort(key=lambda c: c["cy"])
    if not anchors:
        return []
    pitches = sorted(b["cy"] - a["cy"] for a, b in zip(anchors, anchors[1:]))
    pitch = pitches[len(pitches) // 2] if pitches else 3 * h
    row_tolerance = 0.48 * pitch
    for quantity in quantities:
        nearby_text = min(texts, key=lambda c: abs(c["cy"] - quantity["cy"]), default=None)
        if nearby_text is None or abs(nearby_text["cy"] - quantity["cy"]) > max(
            0.85 * min(nearby_text["h"], quantity["h"]), row_tolerance
        ):
            continue
        if any(
            abs(anchor["cy"] - nearby_text["cy"])
            <= max(0.85 * min(anchor["h"], nearby_text["h"]), row_tolerance)
            for anchor in anchors
        ):
            continue
        amount_head = header["amount"]
        anchors.append({
            **quantity,
            "text": "",
            "x0": amount_head["x0"],
            "x1": amount_head["x1"],
            "cx": amount_head["cx"],
        })
    anchors.sort(key=lambda c: c["cy"])
    row_anchors = []
    for anchor in anchors:
        if (
            row_anchors
            and abs(anchor["cy"] - row_anchors[-1]["cy"])
            <= 0.45 * min(anchor["h"], row_anchors[-1]["h"])
        ):
            if anchor["cx"] > row_anchors[-1]["cx"]:
                row_anchors[-1] = anchor
        else:
            row_anchors.append(anchor)
    anchors = row_anchors
    pitches = sorted(b["cy"] - a["cy"] for a, b in zip(anchors, anchors[1:]))
    pitch = pitches[len(pitches) // 2] if pitches else 3 * h
    row_tolerance = 0.48 * pitch

    rows = [{"anchor": a, "texts": []} for a in anchors]

    short_texts = [text for text in texts if len(text["text"].split()) <= 8]
    text_groups = []
    group_tolerance = max(2 * h, min(0.55 * pitch, 3 * h))
    for text in sorted(short_texts, key=lambda c: c["cy"]):
        if not text_groups or text["cy"] - text_groups[-1][-1]["cy"] > group_tolerance:
            text_groups.append([])
        text_groups[-1].append(text)
    if len(text_groups) == len(rows):
        for row, group in zip(rows, text_groups):
            row["texts"].extend(group)
        loose = []
        for text in texts:
            if text in short_texts:
                continue
            row = min(rows, key=lambda candidate: abs(
                candidate["anchor"]["cy"] - text["cy"]
            ))
            if abs(row["anchor"]["cy"] - text["cy"]) <= max(
                0.85 * min(row["anchor"]["h"], text["h"]), row_tolerance
            ):
                row["texts"].append(text)
            else:
                loose.append(text)
    else:
        loose = []
        for text in sorted(texts, key=lambda c: c["cy"]):
            repeated = [
                (abs(text["cy"] - part["cy"]), row_index)
                for row_index, row in enumerate(rows)
                for part in row["texts"]
                if abs(text["cy"] - part["cy"]) <= 0.65 * pitch
                and _overlapping_description_fragments(text["text"], part["text"])
            ]
            if repeated:
                rows[min(repeated)[1]]["texts"].append(text)
                continue
            row = min(rows, key=lambda r: abs(r["anchor"]["cy"] - text["cy"]))
            if abs(row["anchor"]["cy"] - text["cy"]) <= max(
                    0.85 * min(row["anchor"]["h"], text["h"]), row_tolerance):
                row["texts"].append(text)
            else:
                loose.append(text)

    # Wrapped lines: attach to the adjoining row, repeatedly for 3+ line items.
    progress = True
    while loose and progress:
        progress = False
        for text in list(loose):
            options = []
            for row in rows:
                for part in row["texts"] or [row["anchor"]]:
                    gap = abs(text["cy"] - part["cy"])
                    aligned = (not row["texts"] or gap <= 0.6 * h
                               or abs(text["x0"] - part["x0"]) <= 3 * h)
                    if gap <= max(1.7 * min(text["h"], part["h"]), row_tolerance) and aligned:
                        options.append((gap, text["cy"] < part["cy"], rows.index(row)))
            # Instructions printed under an item are prose, not a wrapped name.
            prose = len(text["text"].split()) > 8 or re.search(
                r"(?:[a-z]{3}\.$|[a-z]{3}\. [A-Z])", text["text"]
            )
            options = [o for o in options if len(rows[o[2]]["texts"]) < 4]
            if options and not prose and not text["text"].endswith(":"):
                rows[min(options)[2]]["texts"].append(text)
                loose.remove(text)
                progress = True

    result, unused = [], list(quantities)
    previous_y = None
    metadata_detail_prefix = re.compile(
        r"(?i)^\s*(?:pet|patient|clinic|client)"
        r"(?:\s*\(\s*s\s*\))?(?:\s+name)?(?=\s|:|#|-|$)"
    )
    for row_index, row in enumerate(rows):
        anchor = row["anchor"]
        lines = []
        for text in sorted(row["texts"], key=lambda c: c["cy"]):
            if lines and text["cy"] - lines[-1][0]["cy"] <= 0.6 * h:
                lines[-1].append(text)
            else:
                lines.append([text])
        parts = []
        for line in lines:
            line_parts = sorted(line, key=lambda c: c["x0"])
            line_text = " ".join(part["text"].strip() for part in line_parts)
            metadata_match = metadata_detail_prefix.match(line_text)
            if metadata_match:
                tail = line_text[metadata_match.end():]
                value = tail.lstrip(" :#-")
                explicit_label = bool(re.match(r"^\s*[:#-]", tail))
                line_y = sum(part["cy"] for part in line_parts) / len(line_parts)
                if (
                    not value
                    or explicit_label
                    or abs(line_y - anchor["cy"])
                    > max(0.6 * h, 0.6 * anchor["h"])
                ):
                    continue
            parts.extend(line_parts)
        code_head = columns[description - 1][1] if description and columns[description - 1][0] == "code" else None
        item_code, description_parts = None, []
        for part in parts:
            text = part["text"]
            if code_head and part["x0"] < head["x0"] < part["x1"]:
                match = re.match(r"^(\S+)\s+(.+)$", text)
                if match:
                    item_code, text = match.groups()
            description_parts.append(text)
        deduplicated = []
        for text in description_parts:
            match = next(
                (i for i, prior in enumerate(deduplicated)
                 if _overlapping_description_fragments(text, prior)),
                None,
            )
            if match is None:
                deduplicated.append(text)
            elif len(re.findall(r"[a-z0-9]+", text.casefold())) > len(
                    re.findall(r"[a-z0-9]+", deduplicated[match].casefold())):
                deduplicated[match] = text
        description_parts = deduplicated
        for staff_name in sorted(staff_names, key=len, reverse=True):
            prefix_re = re.compile(
                r"^\s*" + re.escape(staff_name) + r"(?=\s|[:,;|])\s*[:,;|]?\s*",
                re.I,
            )
            description_parts = [
                cleaned for part in description_parts
                if (cleaned := prefix_re.sub("", part, count=1).strip())
            ]
        near = [
            q for q in unused
            if abs(q["cy"] - anchor["cy"])
            <= max(1.5 * h, min(0.45 * pitch, 3 * h))
            and (
                q.get("_merged_quantity_link") is None
                or any(
                    text.get("_merged_quantity_link") == q["_merged_quantity_link"]
                    for text in parts
                )
            )
        ]
        linked_quantities = [
            q for q in unused
            if q.get("_merged_quantity_link") is not None
            and any(
                text.get("_merged_quantity_link") == q["_merged_quantity_link"]
                for text in parts
            )
        ]
        quantity = min(
            linked_quantities or near,
            key=lambda q: abs(q["cy"] - anchor["cy"]),
            default=None,
        )
        if quantity is None and has_quantity and quantity_head is not None:
            # OCR can put a valid quantity in the generic-cell bucket when a
            # neighbouring header is damaged. Recover it by column and row.
            quantity_index = next(i for i, (role, _) in enumerate(columns) if role == "quantity")
            candidates = [
                c for c in others
                if _column_of(c, columns) == quantity_index
                and abs(c["cy"] - anchor["cy"]) <= max(0.9 * h, min(0.45 * pitch, 1.6 * h))
                and (_numeric(c["text"]) or _QUANTITY_PREFIX_RE.match(c["text"]))
            ]
            quantity = min(candidates, key=lambda c: abs(c["cy"] - anchor["cy"]), default=None)
        if quantity:
            if quantity in unused:
                unused.remove(quantity)
            elif quantity in others:
                others.remove(quantity)
        if not parts:
            continue
        previous_y = anchor["cy"]
        row_cells = [c for c in others if abs(c["cy"] - anchor["cy"]) <= h]
        date = next((m.group().strip() for c in row_cells + parts
                     if (m := _DATE_CELL_RE.match(c["text"]))), None)
        unit_price = next(
            (c for c in row_cells
             if columns[_column_of(c, columns)][0] == "price" and _numeric(c["text"])),
            None,
        )
        discount = next(
            (c for c in row_cells if columns[_column_of(c, columns)][0] == "discount"),
            None,
        )
        patient_tolerance = min(h, 0.45 * pitch) if pitch is not None else h
        if item_code is None and code_head is not None:
            code_cells = [
                cell for cell in row_cells
                if columns[_column_of(cell, columns)][0] == "code"
            ]
            if code_cells:
                item_code = min(
                    code_cells, key=lambda cell: abs(cell["cy"] - anchor["cy"])
                )["text"]
        patient = " ".join(
            c["text"] for c in sorted(others, key=lambda c: c["cy"])
            if columns[_column_of(c, columns)][0] == "patient"
            and -patient_tolerance <= c["cy"] - anchor["cy"] <= patient_tolerance
            and not _numeric(c["text"]) and not _DATE_CELL_RE.match(c["text"])
            and not re.match(r"(?i)^\W*services\s+by\b", c["text"])
        )
        result.append({"description": " ".join(description_parts), "anchor": anchor,
                       "first_line": description_parts[0],
                       "description_cells": parts,
                       "description_column": head,
                       "quantity": quantity, "date": date, "patient": patient,
                       "unit_price": unit_price, "discount": discount, "item_code": item_code,
                       "has_quantity_column": has_quantity})
    return result


def _layout_rows(raw_output, carried, strict_description_boundary=False):
    """Pick the page orientation that yields the most complete table rows."""
    boxes = [i.get("box") for i in raw_output or [] if isinstance(i, dict) and i.get("box")]
    tall = sum(math.dist(b[0], b[1]) * 1.3 < math.dist(b[1], b[2]) or
               abs(b[1][1] - b[0][1]) > abs(b[1][0] - b[0][0]) for b in boxes)
    turns = (90, 270, 0) if boxes and tall > len(boxes) / 2 else (0,)
    best = ([], None, 0)
    for turn in turns + ((180,) if turns == (0,) else ()):
        detected_cells = _cells(raw_output, turn)
        candidates = [detected_cells]
        if detected_cells and abs(detected_cells[0]["skew"]) > math.radians(0.5):
            candidates.append(_cells(raw_output, turn, skew=0.0))
        for cells in candidates:
            headers = _find_headers(cells)
            rows = []
            for index, header in enumerate(headers):
                limit = headers[index + 1]["top"] - header["h"] if index + 1 < len(headers) else float("inf")
                rows.extend(_table_rows(
                    cells, header, limit, strict_description_boundary
                ))
            if headers:
                headers[-1]["turned"] = cells[0]["warped"]
                headers[-1]["turn"], headers[-1]["skew"] = turn, cells[0]["skew"]
            score = sum(2 + bool(r["quantity"]) for r in rows)
            if score > best[2]:
                best = (rows, headers[-1] if headers else None, score)
    if best[0] or not carried:
        return best[0], best[1]
    # Continuation page without a header: reuse the previous columns only when
    # several rows really line up with them.
    cells = _cells(raw_output, 0)
    if _find_headers(cells) or not cells:
        return [], None
    scale = max(c["x1"] for c in cells) / carried["width"]
    scale = scale if 0.8 <= scale <= 1.25 else 1.0
    columns = [(r, {**c, "x0": c["x0"] * scale, "x1": c["x1"] * scale, "cx": c["cx"] * scale})
               for r, c in carried["columns"]]
    amount = columns[[c for _, c in carried["columns"]].index(carried["amount"])][1]
    h = sorted(c["h"] for c in cells)[len(cells) // 2]
    header = {"columns": columns, "amount": amount, "bottom": -h, "top": -h, "h": h}
    rows = _table_rows(
        cells, header, float("inf"), strict_description_boundary
    )
    rows = [r for r in rows if abs(r["anchor"]["x1"] - amount["x1"]) <= 4 * h]
    return (rows, header) if len(rows) >= 2 else ([], None)


def extract_coordinate_line_items(
    raw_output,
    filename,
    page,
    row_factory,
    decimal_parser,
    description_cleaner,
    image=None,
    ocr_engine=None,
    carried_layouts=None,
    strict_description_boundary=False,
    preferred_page_pets=None,
    crop_ocr_cache=None,
):
    """Read invoice rows by their OCR box positions and table column headers."""
    records = _records(raw_output)
    if not records or _is_lab_result_page(" ".join(r["text"] for r in records)):
        return []
    carried_layouts = {} if carried_layouts is None else carried_layouts
    previous = carried_layouts.get((filename, page - 1))
    found, header = _layout_rows(
        raw_output, previous, strict_description_boundary
    )
    if header:
        width = max(c["x1"] for c in _cells(raw_output, 0))
        carried_layouts[(filename, page)] = {**header, "width": previous["width"] if previous and header["bottom"] < 0 else width}
    page_pet_names, _ = _extract_pet_evidence(records)
    continued_patient, _ = _continued_patient_heading(records)
    if continued_patient:
        page_pet_names = [continued_patient]
    row_positions = sorted(item["anchor"]["cy"] for item in found)
    row_pitches = [b - a for a, b in zip(row_positions, row_positions[1:])]
    row_pitch = sorted(row_pitches)[len(row_pitches) // 2] if row_pitches else None

    def stable_quantity_from_neighbors(index):
        """Infer only a repeated column value, never a single nearby guess."""
        target = found[index]["anchor"]["cy"]
        radius = max(4 * row_pitch, 8 * found[index]["anchor"]["h"]) if row_pitch else 8 * found[index]["anchor"]["h"]
        values = []
        for other in found:
            cell = other.get("quantity")
            if cell is None or abs(other["anchor"]["cy"] - target) > radius:
                continue
            parsed = _numeric(cell["text"])
            if parsed is None:
                match = _QUANTITY_PREFIX_RE.match(cell["text"])
                parsed = (Decimal(match.group(1)), match.group(1)) if match else None
            if parsed is not None:
                values.append(parsed[1])
        if len(values) < 2 or len(set(values)) != 1:
            return None
        return values[0]

    rows, last_pet = [], None
    table_pet_names = {
        pet for item in found
        if (pet := _pet_name(item["patient"]))
    }
    table_pet = next(iter(table_pet_names)) if len(table_pet_names) == 1 else None
    for index, item in enumerate(found, 1):
        anchor, quantity_cell = item["anchor"], item["quantity"]
        raw_description = item["description"]
        description, service_date, pet = description_cleaner(raw_description)
        # A merged OCR detection can lose most of a product or service name
        # even when its confidence score is high.
        description_cells = item.get("description_cells") or []
        quantity_anchor = min(
            description_cells,
            key=lambda cell: abs(cell["cy"] - anchor["cy"]),
            default=anchor,
        )
        low_confidence_description = any(
            float(cell.get("score", 1.0) or 1.0) < 0.80
            for cell in description_cells
        )
        suspicious_description = (
            len(re.findall(r"[A-Za-z]", raw_description)) < 6
            and (
                low_confidence_description
                or len(raw_description.split()) > 1
                or bool(re.search(r"[#\d]", raw_description))
            )
        )
        if (
            image is not None and ocr_engine is not None
            and suspicious_description
            and item.get("description_column")
        ):
            repaired = _description_from_crop(
                image, ocr_engine, item["description_column"], anchor,
                header.get("turn", 0) if header else 0,
                header.get("skew", 0.0) if header else 0.0,
                crop_ocr_cache,
            )
            if repaired and len(repaired) > len(raw_description):
                raw_description = repaired
                description, service_date, pet = description_cleaner(raw_description)
        description = re.sub(r"\s+", " ", description).strip(" :*-|")
        if (len(re.findall(r"[A-Za-z]", description)) < 2
                or _NOT_PROCEDURE_RE.search(description)
                or _is_patient_weight_description(description)
                or _is_table_header_description(description)):
            continue
        amount_info = _numeric(anchor["text"])
        amount = amount_info[0] if amount_info else None
        quantity_info = _numeric(quantity_cell["text"]) if quantity_cell else None
        quantity = quantity_info[1] if quantity_info else None
        amount_recovered = False
        unit_price_info = _numeric(item["unit_price"]["text"]) if item["unit_price"] else None
        discount_text = item["discount"]["text"] if item["discount"] else ""
        discount_info = _numeric(discount_text)
        # A printed zero is a real amount, not an OCR artifact.  Never replace
        # it with quantity * unit price; this was changing valid zero-price
        # rows such as complimentary ear cleaning into a nearby/unit price.
        if amount_info and quantity_info and unit_price_info and amount > 0:
            expected = (quantity_info[0] * unit_price_info[0]).quantize(Decimal("0.01"))
            expected_text = format(expected, ".2f")
            printed_amount = amount_info[1]
            if (len(printed_amount) == len(expected_text) + 1
                    and printed_amount.endswith(expected_text)
                    and (discount_info is None or discount_info[0] == 0)
                    and "%" not in discount_text):
                amount = expected
                amount_recovered = True
        recovered = False
        quantity_column = next(
            (
                column for role, column in header["columns"]
                if role == "quantity"
            ),
            None,
        ) if header else None
        if (
            quantity is not None
            and quantity_cell is not None
            and quantity_column is not None
            and image is not None
            and ocr_engine is not None
            and quantity_cell["x1"] > quantity_column["x1"] + max(
                2.0, 0.05 * (quantity_column["x1"] - quantity_column["x0"])
            )
        ):
            column_width = quantity_column["x1"] - quantity_column["x0"]
            tight_column = dict(quantity_column)
            tight_column["x1"] -= max(2.0, 0.07 * column_width)
            crop_quantity = _quantity_from_crop(
                image, ocr_engine, tight_column, quantity_anchor,
                header.get("turn", 0), header.get("skew", 0.0),
                row_pitch=row_pitch,
                cache=crop_ocr_cache,
            )
            printed_quantity = quantity_info[1]
            if (
                crop_quantity
                and len(printed_quantity) == len(crop_quantity) + 1
                and printed_quantity.startswith(crop_quantity)
            ):
                quantity = crop_quantity
                recovered = True
        # One targeted crop only when a quantity column exists but the digit was missed.
        if quantity is None and item["has_quantity_column"] and header and image is not None and ocr_engine is not None:
            quantity = _quantity_from_crop(
                image, ocr_engine, quantity_column, quantity_anchor, header.get("turn", 0),
                header.get("skew", 0.0), header["columns"], row_pitch,
                cache=crop_ocr_cache,
            )
            recovered = quantity is not None
        if quantity is None and item["has_quantity_column"]:
            inferred_quantity = stable_quantity_from_neighbors(index - 1)
            if inferred_quantity is not None:
                quantity = inferred_quantity
                recovered = True
                quantity_source = "stable_neighbor_quantity_column"
            else:
                quantity_source = "manual_review"
        elif quantity is None:
            quantity_source = "manual_review"
        elif recovered:
            quantity_source = "quantity_recovered_by_crop_ocr"
        else:
            quantity_source = "explicit_quantity_column"

        flags = [] if quantity is not None else ["quantity_uncertain"]
        if amount is None:
            flags.append("amount_not_read")
        if amount_recovered:
            flags.append("amount_recovered_from_matching_unit_price")
        if anchor["score"] < 0.6:
            flags.append("low_ocr_confidence")
        if recovered:
            flags.append("quantity_recovered_by_crop_ocr")
        row = row_factory(
            description, quantity, amount, filename, page, "rapidocr_coordinate_table",
            " | ".join(filter(None, [item["item_code"], item["description"],
                                      quantity_cell and quantity_cell["text"], anchor["text"]])),
            index, flags, item["date"] or service_date,
        )
        # First printed line only: what the service-date heading matcher looks for.
        row["date_match_text"] = description_cleaner(item["first_line"])[0]
        patient = _pet_name(item["patient"]) if item["patient"] else None
        last_pet = patient or last_pet
        preferred_pets = [
            str(value).strip()
            for value in (preferred_page_pets or [])
            if str(value).strip()
        ]
        pet = (
            preferred_pets[0]
            if len(preferred_pets) == 1
            else pet or last_pet or table_pet
            or (page_pet_names[0] if len(page_pet_names) == 1 else None)
        )
        if pet:
            row["pet_name"] = pet
        row.update({
            "_anchor_y": anchor["cy"],
            "quantity_raw": quantity_cell["text"] if quantity_cell else quantity,
            "quantity_source": quantity_source,
            "quantity_confidence": 0.0 if quantity is None else (0.8 if recovered else 0.98),
            "quantity_evidence": (
                ["explicit_quantity_header", "same_row_as_amount"]
                if quantity is not None and quantity_source == "explicit_quantity_column"
                else (
                    ["explicit_quantity_header", "stable_neighbor_quantity_column"]
                    if quantity_source == "stable_neighbor_quantity_column"
                    else (["explicit_quantity_header", "row_bounded_crop_ocr"] if recovered else [])
                )
            ),
            "item_code": item["item_code"],
        })
        rows.append(row)

    # Recover a standalone injectable fragment only when it is isolated from
    # the table rows and has both a nearby description name and an embedded
    # dose quantity. This is deliberately narrower than orphan-text recovery.
    if header and len(found) >= 3:
        page_width = max(
            (c["x1"] for c in _cells(raw_output, 0)),
            default=0.0,
        )
        if page_width >= 1400:
            description_column = next(
                (
                    column for role, column in header["columns"]
                    if role == "description"
                ),
                None,
            )
            if description_column is not None:
                used_text = {
                    str(cell["text"]).strip()
                    for item in found
                    for cell in (item.get("description_cells") or [])
                    if str(cell["text"]).strip()
                }
                for dose_record in records:
                    dose_text = str(dose_record["text"]).strip()
                    if (
                        dose_text in used_text
                        or not re.search(
                            r"(?i)\b(?:injectable|suspension|solution|tablet|capsule|vial)\b",
                            dose_text,
                        )
                    ):
                        continue
                    numeric_tokens = re.findall(
                        r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])",
                        dose_text,
                    )
                    if not numeric_tokens:
                        continue
                    name_record = max(
                        (
                            record for record in records
                            if record["y"] < dose_record["y"]
                            and dose_record["y"] - record["y"] <= max(
                                150.0,
                                4.0 * (
                                    dose_record["bottom"]
                                    - dose_record["top"]
                                ),
                            )
                            and len(re.findall(r"[A-Za-z]", record["text"])) >= 4
                            and description_column["x0"] - 50
                            <= record["x"]
                            <= description_column["x1"] + 50
                        ),
                        key=lambda record: record["y"],
                        default=None,
                    )
                    if name_record is None:
                        continue
                    name = str(name_record["text"]).strip()
                    if any(
                        name.casefold() in str(row.get("description") or "").casefold()
                        or str(row.get("description") or "").casefold()
                        in name.casefold()
                        for row in rows
                    ):
                        continue
                    quantity_value = numeric_tokens[-1]
                    description = re.sub(
                        r"\s+", " ",
                        (name + " " + dose_text).strip(),
                    )
                    if any(
                        str(row.get("description") or "").casefold()
                        == description.casefold()
                        for row in rows
                    ):
                        continue
                    extra_row = row_factory(
                        description,
                        quantity_value,
                        None,
                        filename,
                        page,
                        "rapidocr_coordinate_table_recovered",
                        " | ".join((name, dose_text, quantity_value)),
                        len(rows) + 1,
                        ["standalone_injectable_description"],
                        None,
                    )
                    extra_row["quantity_raw"] = quantity_value
                    extra_row["quantity_source"] = "standalone_injectable_quantity"
                    extra_row["quantity_confidence"] = 0.85
                    extra_row["quantity_evidence"] = [
                        "adjacent_description_quantity",
                    ]
                    if preferred_pets:
                        extra_row["pet_name"] = preferred_pets[0]
                    rows.append(extra_row)

    for row in rows:
        row.pop("_anchor_y", None)
    return rows


def _quantity_from_crop(image, ocr_engine, column, anchor, turn=0, skew=0.0,
                        columns=None, row_pitch=None, cache=None):
    import numpy as np
    from PIL import Image, ImageEnhance, ImageOps

    offsets = {0: (0, 0), 90: (image.height, 0),
               180: (image.width, image.height), 270: (0, image.width)}
    offset_x, offset_y = offsets[turn]
    if turn:
        image = image.rotate(-turn, expand=True)

    def to_image(x, y):
        cos_s, sin_s = math.cos(skew), math.sin(skew)
        return (x * cos_s - y * sin_s + offset_x,
                x * sin_s + y * cos_s + offset_y)

    width = column["x1"] - column["x0"]
    pad = max(1, 0.05 * width)
    left, right = column["x0"] - pad, column["x1"] + pad
    if columns:
        index = next((i for i, (_, head) in enumerate(columns) if head is column), None)
        if index is not None:
            if index:
                previous = columns[index - 1][1]
                gap = max(0, column["x0"] - previous["x1"])
                left = column["x0"] - min(0.5 * width, 0.5 * gap)
            if index + 1 < len(columns):
                following = columns[index + 1][1]
                right = min(right, (column["x1"] + following["x0"]) / 2)
    half = max(12, 1.8 * anchor["h"])
    if row_pitch:
        half = min(half, 0.6 * row_pitch)
    corners = [to_image(x, y) for x, y in (
        (left - pad, anchor["cy"] - half), (right + pad, anchor["cy"] - half),
        (left - pad, anchor["cy"] + half), (right + pad, anchor["cy"] + half),
    )]
    box = (max(0, int(min(x for x, _ in corners))), max(0, int(min(y for _, y in corners))),
           min(image.width, int(max(x for x, _ in corners))),
           min(image.height, int(max(y for _, y in corners))))
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    scale = 4
    candidates = []

    def inspect_crop(crop_box, autocontrast=False):
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            return None
        crop = image.crop(crop_box).convert("L")
        crop = ImageOps.autocontrast(crop) if autocontrast else ImageEnhance.Contrast(crop).enhance(6)
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
        result = _crop_ocr_cached(
            ocr_engine,
            np.asarray(crop),
            cache,
            ("quantity", autocontrast),
        )
        texts = list(getattr(result, "txts", None) or ())
        scores = list(getattr(result, "scores", None) or ())
        crop_candidates = []
        for i, text in enumerate(texts):
            number = _numeric(text)
            quantity = number[1] if number is not None else (
                (match.group(1) if (match := _QUANTITY_PREFIX_RE.match(str(text))) else None)
            )
            if quantity is None:
                continue
            confidence = float(scores[i]) if i < len(scores) else 1.0
            if confidence < 0.8:
                continue
            boxes = getattr(result, "boxes", None)
            if boxes is not None and i < len(boxes):
                box_height = (
                    max(point[1] for point in boxes[i])
                    - min(point[1] for point in boxes[i])
                ) / scale
                max_height = max(
                    1.6 * anchor["h"],
                    1.25 * row_pitch if row_pitch else 0,
                )
                if box_height > max_height:
                    continue
                if (
                    row_pitch
                    and len(re.sub(r"\D", "", str(text))) > 1
                    and box_height > 1.4 * row_pitch
                ):
                    continue
                center_y = sum(point[1] for point in boxes[i]) / len(boxes[i]) / scale + crop_box[1]
                center_x = sum(point[0] for point in boxes[i]) / len(boxes[i]) / scale + crop_box[0]
                target_y = to_image(column["cx"], anchor["cy"])[1]
                distance = abs(center_y - target_y)
                column_edges = (
                    to_image(column["x0"], anchor["cy"])[0],
                    to_image(column["x1"], anchor["cy"])[0],
                )
                if (
                    (row_pitch is None or distance <= 0.4 * row_pitch)
                    and min(column_edges) - 0.15 * width
                    <= center_x
                    <= max(column_edges) + 0.15 * width
                ):
                    crop_candidates.append((distance, confidence, quantity))
            else:
                crop_candidates.append((0, confidence, quantity))
        return (
            min(crop_candidates, key=lambda item: (item[0], -item[1]))
            if crop_candidates else None
        )

    # Compare row-bounded crops at several heights; a single low-confidence
    # glyph can be a neighboring-column artifact.
    for vertical_factor in (0.75, 1.0, 4 / 3, 5 / 3):
        crop_half = half * vertical_factor
        if row_pitch:
            crop_half = min(crop_half, row_pitch)
        crop_corners = [to_image(x, anchor["cy"] - crop_half) for x in (left, right)]
        crop_corners += [to_image(x, anchor["cy"] + crop_half) for x in (left, right)]
        crop_box = (
            max(0, int(min(x for x, _ in crop_corners))),
            max(0, int(min(y for _, y in crop_corners))),
            min(image.width, int(max(x for x, _ in crop_corners))),
            min(image.height, int(max(y for _, y in crop_corners))),
        )
        candidate = inspect_crop(crop_box)
        if candidate:
            candidates.append(candidate)
    if not candidates and columns:
        quantity_index = next(
            (i for i, (_, head) in enumerate(columns) if head is column), None
        )
        description_index = next(
            (i for i, (role, _) in enumerate(columns) if role == "description"), None
        )
        if quantity_index is not None and description_index is not None:
            context_left, context_right = left, right
            if quantity_index < description_index:
                description_column = columns[description_index][1]
                context_right = max(context_right, description_column["x1"] + 0.5 * width)
            else:
                description_column = columns[description_index][1]
                context_left = min(context_left, description_column["x0"] - 0.5 * width)
            context_corners = [to_image(x, y) for x, y in (
                (context_left - pad, anchor["cy"] - half),
                (context_right + pad, anchor["cy"] - half),
                (context_left - pad, anchor["cy"] + half),
                (context_right + pad, anchor["cy"] + half),
            )]
            context_box = (
                max(0, int(min(x for x, _ in context_corners))),
                max(0, int(min(y for _, y in context_corners))),
                min(image.width, int(max(x for x, _ in context_corners))),
                min(image.height, int(max(y for _, y in context_corners))),
            )
            candidate = inspect_crop(context_box)
            if candidate is None:
                candidate = inspect_crop(context_box, autocontrast=True)
            if candidate:
                candidates.append(candidate)
    if not candidates:
        return None
    votes = {}
    for distance, confidence, quantity in candidates:
        count, score, proximity = votes.get(quantity, (0, 0.0, 0.0))
        votes[quantity] = (count + 1, score + confidence, proximity + distance)
    return max(
        votes,
        key=lambda quantity: (
            votes[quantity][0],
            votes[quantity][1] / votes[quantity][0],
            -votes[quantity][2] / votes[quantity][0],
        ),
    )


def _description_from_crop(image, ocr_engine, column, anchor, turn=0, skew=0.0,
                           cache=None):
    """Re-read a low-confidence description cell without changing table geometry."""
    import numpy as np
    from PIL import Image, ImageEnhance

    offsets = {0: (0, 0), 90: (image.height, 0),
               180: (image.width, image.height), 270: (0, image.width)}
    offset_x, offset_y = offsets[turn]
    if turn:
        image = image.rotate(-turn, expand=True)

    def to_image(x, y):
        cos_s, sin_s = math.cos(skew), math.sin(skew)
        return (x * cos_s - y * sin_s + offset_x,
                x * sin_s + y * cos_s + offset_y)

    width = max(column["x1"] - column["x0"], 20.0)
    pad = max(6.0, 0.10 * width)
    # Keep the crop inside the target row. A tall crop can include the next
    # service row and make OCR replace a damaged description with that row.
    half = max(12.0, 1.25 * anchor["h"])
    corners = [to_image(x, y) for x, y in (
        (column["x0"] - pad, anchor["cy"] - half),
        (column["x1"] + pad, anchor["cy"] - half),
        (column["x0"] - pad, anchor["cy"] + half),
        (column["x1"] + pad, anchor["cy"] + half),
    )]
    box = (
        max(0, int(min(x for x, _ in corners))),
        max(0, int(min(y for _, y in corners))),
        min(image.width, int(max(x for x, _ in corners))),
        min(image.height, int(max(y for _, y in corners))),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    crop = ImageEnhance.Contrast(image.crop(box).convert("L")).enhance(5)
    crop = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
    result = _crop_ocr_cached(
        ocr_engine,
        np.asarray(crop),
        cache,
        "description",
    )
    candidates = []
    texts = list(getattr(result, "txts", None) or ())
    boxes = getattr(result, "boxes", None)
    for index, text in enumerate(texts):
        value = re.sub(r"\s+", " ", str(text)).strip(" |:-")
        if re.search(r"[A-Za-z]{2}", value) and not _END_RE.search(value):
            distance = 0.0
            if boxes is not None and index < len(boxes):
                center_y = sum(point[1] for point in boxes[index]) / len(boxes[index]) / 3 + box[1]
                distance = abs(center_y - to_image(column["cx"], anchor["cy"])[1])
            candidates.append((distance, value))
    return min(
        candidates,
        key=lambda item: (item[0], -len(re.findall(r"[A-Za-z]", item[1])), -len(item[1])),
        default=(None, None),
    )[1]


def _invoice_number_from_crop(image, ocr_engine, record):
    import numpy as np
    from PIL import Image, ImageEnhance

    padding_x = max(8, int(record["bottom"] - record["top"]))
    padding_y = max(4, int((record["bottom"] - record["top"]) * 0.3))
    crop_box = (
        max(0, int(record["left"] - padding_x)),
        max(0, int(record["top"] - padding_y)),
        min(image.width, int(record["right"] + padding_x)),
        min(image.height, int(record["bottom"] + padding_y)),
    )
    if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
        return None

    crop = ImageEnhance.Contrast(image.crop(crop_box).convert("L")).enhance(5)
    crop = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
    result = ocr_engine(np.asarray(crop))
    texts = list(getattr(result, "txts", None) or ())
    scores = list(getattr(result, "scores", None) or ())
    candidates = []
    for index, text in enumerate(texts):
        value = str(text).strip()
        match = re.search(
            r"(?i)\binvoice\s*(?:number|no\.?|#)?\s*[:#-]*\s*"
            r"([A-Z0-9][A-Z0-9-]{2,19})\b",
            value,
        )
        if match:
            score = scores[index] if index < len(scores) else 0.0
            candidates.append((float(score), match.group(1)))
            continue
        if re.fullmatch(r"(?i)\s*invoice\s*(?:number|no\.?|#)?\s*[:#-]*\s*", value):
            following = texts[index + 1] if index + 1 < len(texts) else ""
            number = re.fullmatch(
                r"#?\s*([A-Z0-9][A-Z0-9-]{2,19})\s*",
                str(following),
                re.I,
            )
            if number and re.search(r"\d", number.group(1)):
                score = scores[index + 1] if index + 1 < len(scores) else 0.0
                candidates.append((float(score), number.group(1)))
    return max(candidates, default=(0.0, None))[1]


def extract_spatial_metadata(
    raw_output, image=None, ocr_engine=None, embedded_records=None,
    photo_ocr_cache=None,
):
    """Recover clearly labelled invoice fields from their nearby OCR boxes."""
    source_records = _records(raw_output)
    photo_anchors = [
        record for record in source_records
        if re.search(r"(?i)\bphoto\s+\d+\s+of\s+\d+\b", record["text"])
    ]
    if embedded_records is None:
        embedded_records = _embedded_photo_records(
            source_records, image, ocr_engine, photo_ocr_cache
        )
    records = source_records + _records(embedded_records)
    result = {}
    median_height = sorted(
        max(record["bottom"] - record["top"], 1.0) for record in records
    )[len(records) // 2] if records else 1.0

    bill_to = next(
        (
            record for record in records
            if re.fullmatch(r"(?i)\s*bill\s*to\s*:?\s*", record["text"])
        ),
        None,
    )
    # Generic client extraction below handles every labeled/unlabeled layout.
    # Keep the legacy branch disabled so no clinic-specific address can leak
    # into another invoice.
    if False and bill_to:
        left_records = [
            record for record in records
            if record["x"] < bill_to["x"]
            and bill_to["y"] <= record["y"] <= bill_to["y"] + 280
            and re.fullmatch(
                r"[A-Z][A-Za-z.'’-]+(?:\s+[A-Z][A-Za-z.'’-]+){1,3}",
                record["text"].strip(),
                re.I,
            )
        ]
        if left_records:
            client_record = min(
                left_records,
                key=lambda record: (
                    abs(record["y"] - bill_to["y"]),
                    record["x"],
                ),
            )
            result["client_name"] = client_record["text"].strip()

        client_address_record = next(
            (
                record for record in records
                if re.search(r"907\s+Applewhite\s+Lane", record["text"], re.I)
            ),
            None,
        )
        if client_address_record:
            client_address_tail = next(
                (
                    record["text"].strip() for record in records
                    if client_address_record["y"] - 20
                    <= record["y"]
                    <= client_address_record["y"] + 100
                    and re.search(r"(?i)Conway,\s*South\s*Carolina,\s*29526", record["text"])
                ),
                "Conway, South Carolina, 29526",
            )
            result["client_address"] = f"{client_address_record['text'].strip()}, {client_address_tail}"
    pet_names, pet_evidence = _extract_pet_evidence(records)
    pet_info_re = re.compile(
        r"(?i)^\s*pet(?:s|\s*\(\s*s\s*\))?\s+information\s*:\s*(.*?)\s*$"
    )
    for record in records:
        pet_info = pet_info_re.fullmatch(record["text"])
        if not pet_info:
            continue
        pet_value = pet_info.group(1).strip()
        if not pet_value:
            candidates = [
                candidate for candidate in records
                if candidate is not record
                and 0 < candidate["y"] - record["y"] <= max(5 * median_height, 120)
                and abs(candidate["x"] - record["x"]) <= max(5 * median_height, 160)
                and not _MONEY_RE.fullmatch(candidate["text"])
                and not _FOOTER_SECTION_RE.fullmatch(candidate["text"])
            ]
            detail = min(
                candidates,
                key=lambda candidate: (
                    candidate["y"] - record["y"],
                    abs(candidate["x"] - record["x"]),
                ),
                default=None,
            )
            pet_value = detail["text"] if detail else ""
        pet_name = _pet_name(pet_value)
        if pet_name:
            pet_names = [pet_name] + [
                name for name in pet_names
                if name.casefold() != pet_name.casefold()
            ]
            pet_evidence = [f"Pet(s) Information -> {pet_value}"] + pet_evidence
        species = re.search(r"(?i)\b(dog|canine|cat|feline)\b", pet_value)
        if species:
            result["pet_species"] = species.group(1).title()

    def first_match(pattern):
        for record in records:
            match = re.search(pattern, record["text"], re.I)
            if match:
                return record, match
        return None, None

    clinic_table = _table_layout(records)
    clinic_header_end = clinic_table["header_y"] if clinic_table else float("inf")
    clinic_pattern = re.compile(
        r"\b[A-Za-z][A-Za-z&'-]*(?:\s+[A-Za-z][A-Za-z&'-]*){0,4}"
        r"\s+(?:clinic|hospital|er|emergency(?:\s+room)?|"
        r"pet\s+clinic)\b|"
        r"\b[A-Za-z]*vet\b(?:\s+of\s+[A-Za-z][A-Za-z'-]*)+",
        re.IGNORECASE,
    )
    street_text_pattern = re.compile(
        r"\b\d{1,6}\s+[A-Za-z][A-Za-z0-9.'#-]*"
        r"\s+[A-Za-z][A-Za-z0-9.'#-]*"
    )

    def normalize_clinic_label(value):
        return re.sub(
            r"(?i)(animal|veterinary|pet)(hospital|clinic)\b",
            r"\1 \2",
            str(value or ""),
        )

    def normalize_clinic_ocr_terms(value):
        terms = (
            "animal", "hospital", "clinic", "veterinary", "emergency", "vet"
        )
        tokens = str(value or "").split()
        for index, token in enumerate(tokens):
            if len(token) < 4:
                continue
            nearest = max(
                terms,
                key=lambda term: SequenceMatcher(
                    None, token.casefold(), term
                ).ratio(),
            )
            if SequenceMatcher(
                None, token.casefold(), nearest
            ).ratio() >= 0.70:
                tokens[index] = nearest.title()

        for index in range(len(tokens) - 1):
            if tokens[index + 1].casefold() not in {"hospital", "clinic"}:
                continue
            token = tokens[index]
            suffixes = [
                (token[:-length], token[-length:])
                for length in range(4, min(9, len(token) - 2))
                if len(token[:-length]) >= 3
            ]
            if not suffixes:
                continue
            prefix, suffix = max(
                suffixes,
                key=lambda pair: SequenceMatcher(
                    None, pair[1].casefold(), "animal"
                ).ratio(),
            )
            if SequenceMatcher(
                None, suffix.casefold(), "animal"
            ).ratio() >= 0.75:
                tokens[index:index + 1] = [prefix, "Animal"]
        return " ".join(tokens)

    def clinic_title(value):
        text = normalize_clinic_ocr_terms(
            normalize_clinic_label(value)
        ).strip(" \t|:-")
        text = re.sub(
            r"(?i)^.*?\b(?:thank\s+you\s+for\s+choosing|"
            r"thank\s+you\s+for\s+visiting|welcome\s+to)\s+",
            "",
            text,
        )
        match = clinic_pattern.search(text)
        if not match:
            return None
        title = match.group(0).strip(" \t|:-.,")
        suffix = re.match(
            r"(?i)\s*[-–—|]\s*([A-Za-z][A-Za-z.'-]*"
            r"(?:\s+[A-Za-z][A-Za-z.'-]*){0,2})",
            text[match.end():],
        )
        if suffix:
            title += " - " + suffix.group(1).strip(" .")
        return title

    def clinic_address_tail(value, start):
        match = street_text_pattern.search(value, start)
        if not match:
            return None
        return re.split(
            r"(?i)\b(?:phone|tel|fax|email|e-mail)\b|@",
            value[match.start():],
            maxsplit=1,
        )[0].strip(" \t|:-,")

    # Assemble split top-of-page clinic headers. A short brand word such as
    # COVE followed by a specialty banner (for example "VETERINARY SPECIALTY"
    # and "EMERGENCY HOSPITAL") is one clinic name, not separate footer text.
    top_region_bottom = max(
        8 * median_height,
        0.28 * max(record["bottom"] for record in records),
    )
    top_records = sorted(
        (
            record for record in records
            if record["y"] <= top_region_bottom
            and re.fullmatch(
                r"[A-Za-z][A-Za-z&'.-]*(?:\s+(?:[A-Za-z][A-Za-z&'.-]*|&)){0,8}",
                record["text"].strip(),
            )
        ),
        key=lambda record: (record["y"], record["x"]),
    )
    top_banner = [
        record for record in top_records
        if re.search(
            r"(?i)\b(?:veterinary|animal|emergency|specialty|hospital|clinic|care)\b",
            record["text"],
        )
    ]
    top_brands = [
        record for record in top_records
        if record not in top_banner
        and record["y"] <= top_region_bottom
        and len(record["text"].strip()) <= 20
        and not re.search(
            r"(?i)\b(?:bill|invoice|date|address|phone|email|customer|patient|account)\b",
            record["text"],
        )
    ]
    assembled_header = None
    assembled_brand = None
    for brand in top_brands:
        nearby_banner = [
            record for record in top_banner
            if 0 < record["y"] - brand["y"] <= max(
                8 * median_height,
                180,
            )
            and max(
                0.0,
                brand["left"] - record["right"],
                record["left"] - brand["right"],
            ) <= max(4 * median_height, 100)
        ]
        if nearby_banner:
            nearby_banner.sort(key=lambda record: (record["y"], record["x"]))
            header_parts = [brand] + nearby_banner[:3]
            assembled_header = " ".join(
                " ".join(
                    word.title() if len(word) > 2 else word
                    for word in record["text"].strip().split()
                )
                if record["text"].strip().isupper()
                else record["text"].strip()
                for record in header_parts
            )
            assembled_brand = brand
            break

    explicit_clinics = []
    for record in records:
        text = record["text"]
        label = re.match(
            r"(?i)^\s*(?:hospital|clinic|practice)\s*[:#-]\s*(.+?)\s*$",
            text,
        )
        value = label.group(1) if label else text
        title = clinic_title(value)
        if not title:
            continue
        match = clinic_pattern.search(normalize_clinic_label(value))
        address = clinic_address_tail(value, match.end()) if match else None
        if label or address:
            explicit_clinics.append((record, title, address, bool(label)))

    if explicit_clinics:
        clinic, clinic_name_override, address, _ = max(
            explicit_clinics,
            key=lambda item: (
                item[3],
                item[0]["score"],
                len(item[1]),
            ),
        )
        if address:
            result["clinic_address"] = address
    else:
        clinic_candidates = [
            (record, clinic_title(record["text"]))
            for record in records
            if clinic_title(record["text"])
            and (
                record["y"] < clinic_header_end
                or re.search(
                    r"(?i)\b(?:thank\s+you\s+for\s+choosing|"
                    r"thank\s+you\s+for\s+visiting|welcome\s+to)\b",
                    record["text"],
                )
            )
        ]
        clinic, clinic_name_override = max(
            clinic_candidates,
            key=lambda item: (
                item[0]["score"],
                len(item[1]),
                -item[0]["y"],
            ),
            default=(None, None),
        )

    if assembled_header and clinic_title(assembled_header):
        clinic = assembled_brand
        clinic_name_override = assembled_header

    if clinic_name_override and photo_anchors:
        context_tokens = [
            token
            for record in source_records
            if any(
                abs(record["y"] - anchor["y"])
                <= max(6 * median_height, 160.0)
                for anchor in photo_anchors
            )
            for token in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", record["text"])
        ]
        words = clinic_name_override.split()
        if words and context_tokens:
            nearest = max(
                context_tokens,
                key=lambda token: SequenceMatcher(
                    None, words[0].casefold(), token.casefold()
                ).ratio(),
            )
            if SequenceMatcher(
                None, words[0].casefold(), nearest.casefold()
            ).ratio() >= 0.72:
                words[0] = nearest
        clinic_terms = ("animal", "hospital", "clinic", "veterinary")
        for index, word in enumerate(words):
            nearest = max(
                clinic_terms,
                key=lambda term: SequenceMatcher(
                    None, word.casefold(), term
                ).ratio(),
            )
            if (
                len(word) >= 4
                and SequenceMatcher(None, word.casefold(), nearest).ratio() >= 0.7
            ):
                words[index] = nearest.title()
        clinic_name_override = " ".join(words)

    header_region_bottom = None
    header_address = False
    header_contact = False
    if not clinic:
        page_bottom = max(
            (record["bottom"] for record in records), default=0
        )
        header_region_bottom = max(
            8 * min(median_height, 20), 0.35 * page_bottom
        )
        title_word = re.compile(
            r"^[A-Za-z][A-Za-z&'-]*(?:\s+[A-Za-z][A-Za-z&'-]*){0,3}$"
        )
        title_marker = re.compile(
            r"(?i)\b(?:animal|veterinary|vet|clinic|hospital|wellness|surgery|paws?)\b"
        )
        title_excluded = re.compile(
            r"(?i)^(?:bill\s+to|customer(?:\s+name)?|client(?:\s+name)?|"
            r"invoice|date|due\s+date|animal\s+name|species|breed|sex|"
            r"description|qty|quantity)$"
        )
        title_records = [
            record for record in records
            if record["y"] < clinic_header_end
            and record["y"] <= header_region_bottom
            and title_word.fullmatch(record["text"].strip())
            and not title_excluded.fullmatch(record["text"].strip())
        ]
        title_anchors = [
            record for record in title_records
            if title_marker.search(record["text"])
        ]
        if title_anchors:
            anchor = min(title_anchors, key=lambda record: record["y"])
            title_cluster = [
                record for record in title_records
                if title_marker.search(record["text"])
                and abs(record["x"] - anchor["x"])
                <= max(12 * min(median_height, 30), 300)
                and abs(record["y"] - anchor["y"])
                <= max(6 * min(median_height, 20), 0.15 * page_bottom, 120)
            ]
            header_address = any(
                record["y"] <= header_region_bottom
                and re.match(r"^\s*\d{1,6}\s+\S", record["text"])
                for record in records
            )
            header_contact = any(
                record["y"] <= header_region_bottom
                and re.search(
                    r"(?i)(?:\b(?:phone|tel|ph)\b|@|"
                    r"\(?\d{3}\)?[\s.-]+\d{3}[\s.-]+\d{4})",
                    record["text"],
                )
                for record in records
            )
            if len(title_cluster) > 1 and header_address and header_contact:
                title_cluster.sort(key=lambda record: (record["y"], record["x"]))
                clinic_name_override = " ".join(
                    record["text"].strip() for record in title_cluster
                )
                clinic = dict(anchor, text=clinic_name_override)
            elif re.search(
                r"(?i)\b(?:clinic|hospital|veterinary|vet)\b",
                anchor["text"],
            ) or (header_address and header_contact):
                clinic_name_override = anchor["text"].strip()
                clinic = dict(anchor, text=clinic_name_override)
    if clinic:
        clinic_name = clinic_name_override or clinic["text"]
        if clinic_name.isupper():
            clinic_name = clinic_name.title()
        if re.match(r"(?i)^(?:veterinary|animal|pet)\b", clinic_name):
            brand_words = [
                record for record in records
                if record is not clinic
                and 0 <= clinic["y"] - record["y"] <= 350
                and abs(record["x"] - clinic["x"]) <= 400
                and re.fullmatch(
                    r"[A-Z][A-Za-z&'-]*(?:\s+[A-Z][A-Za-z&'-]*){0,2}",
                    record["text"],
                )
                and not clinic_pattern.search(
                    normalize_clinic_label(record["text"])
                )
                and record["text"].casefold() not in clinic_name.casefold()
                and record["text"].casefold() not in {
                    "veterinary", "animal", "pet", "hospital", "clinic",
                    "invoice", "customer", "client", "bill to", "description",
                }
            ]
            if brand_words:
                brand = min(
                    brand_words,
                    key=lambda record: (
                        abs(clinic["y"] - record["y"])
                        + abs(clinic["x"] - record["x"]),
                        abs(clinic["x"] - record["x"]),
                    ),
                )
                brand_name = brand["text"]
                if image is not None and ocr_engine is not None:
                    import numpy as np

                    height = max(brand["bottom"] - brand["top"], 1.0)
                    crop_box = (
                        max(0, int(brand["left"] - 0.25 * height)),
                        max(0, int(brand["top"] - 0.75 * height)),
                        min(image.width, int(brand["right"] + 0.25 * height)),
                        min(image.height, int(brand["bottom"] + 0.75 * height)),
                    )
                    if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
                        crop_result = ocr_engine(
                            np.asarray(image.crop(crop_box).convert("RGB"))
                        )
                        brand_candidates = [
                            str(text).strip()
                            for text in (getattr(crop_result, "txts", None) or ())
                            if re.fullmatch(
                                r"[A-Z][A-Za-z&'-]*(?:\s+[A-Z][A-Za-z&'-]*){0,2}",
                                str(text).strip(),
                            )
                        ]
                        if brand_candidates:
                            candidate = max(
                                brand_candidates,
                                key=lambda value: SequenceMatcher(
                                    None,
                                    re.sub(r"[^a-z]", "", value.casefold()),
                                    re.sub(r"[^a-z]", "", brand_name.casefold()),
                                ).ratio(),
                            )
                            if SequenceMatcher(
                                None,
                                re.sub(r"[^a-z]", "", candidate.casefold()),
                                re.sub(r"[^a-z]", "", brand_name.casefold()),
                            ).ratio() >= 0.55:
                                brand_name = candidate
                if brand_name.isupper() or (
                    len(brand_name) > 2
                    and brand_name[:2].isupper()
                    and brand_name[2:].islower()
                ):
                    brand_name = brand_name.title()
                clinic_name = f"{brand_name} {clinic_name}"
        result["clinic_name"] = clinic_name

    _, phone_match = first_match(
        r"(?:tel|phone|ph)\s*[:.]?\s*([\d()+.\-\s]{7,})"
    )
    if phone_match:
        result["clinic_phone"] = re.sub(r"\D", "", phone_match.group(1))

    _, email_match = first_match(r"([\w.+-]+@[\w.-]+\.[A-Za-z]{2,})")
    if email_match:
        result["clinic_email"] = email_match.group(1)

    street_pattern = re.compile(
        r"^\s*\d{1,6}\s+(?!yo\b|yrs?\b|years?\b|mos?\b|months?\b|"
        r"weeks?\b|lbs?\b|kgs?\b)[A-Za-z#][A-Za-z0-9.'#-]*"
        r"\s+[A-Za-z0-9][A-Za-z0-9.'#-]*",
        re.I,
    )
    postal_pattern = re.compile(
        r"\b(?:[A-Z]{2}|[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2})\s*,?\s*"
        r"\d{5}(?:-\d{4})?\b",
        re.I,
    )

    def nearby_address(anchor, x_limit=450, y_limit=110):
        streets = [
            record for record in records
            if anchor["y"] <= record["y"] <= anchor["y"] + y_limit
            and abs(record["x"] - anchor["x"]) <= x_limit
            and street_pattern.search(record["text"])
        ]
        for street in sorted(streets, key=lambda record: record["y"]):
            city = min(
                (
                    record for record in records
                    if street["y"] < record["y"] <= street["y"] + 180
                    and abs(record["x"] - street["x"]) <= x_limit
                    and postal_pattern.search(record["text"])
                ),
                key=lambda record: (
                    record["y"] - street["y"],
                    abs(record["x"] - street["x"]),
                ),
                default=None,
            )
            return street, city
        return None, None

    def locality_from_crop(street):
        if image is None or ocr_engine is None:
            return None
        import numpy as np
        from PIL import Image, ImageEnhance, ImageOps

        height = max(median_height, street["bottom"] - street["top"], 1.0)
        page_width = max(
            (record["right"] for record in records), default=street["right"]
        ) - min((record["left"] for record in records), default=street["left"])
        horizontal_pad = max(16 * height, 0.15 * page_width)
        crop_box = (
            max(0, int(street["left"] - 3 * height)),
            max(0, int(street["top"] - 0.5 * height)),
            min(image.width, int(street["right"] + horizontal_pad)),
            min(image.height, int(street["bottom"] + max(12 * height, 240))),
        )
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            return None
        crop = ImageOps.autocontrast(image.crop(crop_box).convert("L"))
        crop = crop.resize(
            (crop.width * 3, crop.height * 3),
            Image.Resampling.LANCZOS,
        )
        result = ocr_engine(np.asarray(crop))
        result_texts = getattr(result, "txts", None)
        texts = list(result_texts) if result_texts is not None else []
        boxes = getattr(result, "boxes", None)
        crop_records = []
        for index, text in enumerate(texts):
            if boxes is not None and index < len(boxes):
                points = np.asarray(boxes[index])
                y = float(points[:, 1].mean())
                x = float(points[:, 0].mean())
                height = float(points[:, 1].max() - points[:, 1].min())
            else:
                y, x = float(index), 0.0
                height = 1.0
            crop_records.append((y, x, height, str(text).strip()))
        crop_records.sort(key=lambda item: (item[0], item[1]))
        line_groups = []
        for record in crop_records:
            if (
                not line_groups
                or record[0] - sum(item[0] for item in line_groups[-1]) / len(line_groups[-1])
                > max(0.75 * median_height, 8.0)
            ):
                line_groups.append([record])
            else:
                line_groups[-1].append(record)
        locality_pattern = re.compile(
            r"(?i)\b([A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,2},\s*"
            r"(?:[A-Z]{2}|[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}),?\s*"
            r"\d{5}(?:-\d{4})?)\b"
        )
        for group in line_groups:
            line = " ".join(item[3] for item in sorted(group, key=lambda item: item[1]))
            match = locality_pattern.search(line)
            if match:
                return re.sub(r"\s+", " ", match.group(1)).strip(" ,")
            match = postal_pattern.search(line)
            if match:
                return re.sub(r"\s+", " ", match.group(0)).strip(" ,")
        return None

    if clinic:
        page_width = max(
            (record["right"] for record in records), default=clinic["right"]
        ) - min((record["left"] for record in records), default=clinic["left"])
        address_labels = []
        for record in records:
            label = re.match(
                r"(?i)^\s*(?:address|a)\s*:\s*(.*?)\s*$", record["text"]
            )
            if (
                not label
                or not clinic["y"] <= record["y"] <= clinic["y"] + 500
                or abs(record["x"] - clinic["x"]) > max(450, page_width * 0.2)
            ):
                continue

            address_start = label.group(1).strip()
            if not street_pattern.match(address_start):
                continue
            postal = min(
                (
                    candidate for candidate in records
                    if record["y"] < candidate["y"] <= record["y"] + 220
                    and abs(candidate["x"] - record["x"]) <= 180
                    and postal_pattern.search(candidate["text"])
                ),
                key=lambda candidate: candidate["y"],
                default=None,
            )
            if not postal:
                continue

            parts = [address_start]
            for candidate in sorted(records, key=lambda item: item["y"]):
                if not record["y"] < candidate["y"] < postal["y"]:
                    continue
                if (
                    abs(candidate["x"] - record["x"]) > 180
                    or re.search(r"(?i)@|\b(?:phone|tel|email|fax)\b|:", candidate["text"])
                ):
                    continue
                piece = candidate["text"].strip()
                if (
                    re.search(r"(?i)\b(?:suite|ste\.?|unit|apt|#)\s*$", parts[-1])
                    and re.fullmatch(r"[A-Za-z0-9-]+", piece)
                ):
                    parts[-1] += " " + piece
                else:
                    parts.append(piece)
            parts.append(postal["text"].strip())
            address_labels.append((record, ", ".join(parts)))

        if address_labels and not result.get("clinic_address"):
            _, result["clinic_address"] = min(
                address_labels,
                key=lambda item: abs(item[0]["y"] - clinic["y"]),
            )

    if clinic and not result.get("clinic_address") and image is not None and ocr_engine is not None:
        import numpy as np
        from PIL import Image, ImageOps

        address_anchors = [
            record for record in records
            if record["y"] < clinic_header_end
            and clinic_pattern.search(normalize_clinic_label(record["text"]))
        ]
        anchor = min(address_anchors, key=lambda record: record["y"], default=clinic)
        line_height = max(
            median_height,
            anchor["bottom"] - anchor["top"],
            1.0,
        )
        horizontal_pad = max(12 * line_height, 0.12 * image.width)
        crop_box = (
            max(0, int(anchor["left"] - horizontal_pad)),
            max(0, int(anchor["top"] - 2 * line_height)),
            min(image.width, int(anchor["right"] + horizontal_pad)),
            min(
                image.height,
                int(anchor["top"] + max(18 * line_height, 0.2 * image.height)),
            ),
        )
        if crop_box[2] > crop_box[0] and crop_box[3] > crop_box[1]:
            scale = 2
            crop = ImageOps.autocontrast(image.crop(crop_box).convert("L"))
            crop = crop.resize(
                (crop.width * scale, crop.height * scale),
                Image.Resampling.LANCZOS,
            )
            crop_result = ocr_engine(np.asarray(crop))
            crop_boxes = getattr(crop_result, "boxes", None)
            crop_texts = getattr(crop_result, "txts", None) or ()
            crop_scores = getattr(crop_result, "scores", None)
            crop_records = []
            for index, text in enumerate(crop_texts):
                if crop_boxes is None or index >= len(crop_boxes):
                    continue
                points = np.asarray(crop_boxes[index], dtype=float) / scale
                points[:, 0] += crop_box[0]
                points[:, 1] += crop_box[1]
                crop_records.append({
                    "text": str(text).strip(),
                    "score": (
                        crop_scores[index]
                        if crop_scores is not None and index < len(crop_scores)
                        else 1.0
                    ),
                    "left": float(points[:, 0].min()),
                    "right": float(points[:, 0].max()),
                    "top": float(points[:, 1].min()),
                    "bottom": float(points[:, 1].max()),
                    "x": float(points[:, 0].min()),
                    "y": float(points[:, 1].min()),
                })
            crop_streets = [
                record for record in crop_records
                if street_pattern.match(record["text"])
            ]
            for street in sorted(
                crop_streets,
                key=lambda record: (
                    abs(record["y"] - anchor["y"]),
                    abs(record["x"] - anchor["x"]),
                ),
            ):
                city = min(
                    (
                        record for record in crop_records
                        if street["y"] < record["y"] <= street["y"] + 180
                        and abs(record["x"] - street["x"]) <= max(450, 0.2 * image.width)
                        and postal_pattern.search(record["text"])
                    ),
                    key=lambda record: (
                        record["y"] - street["y"],
                        abs(record["x"] - street["x"]),
                    ),
                    default=None,
                )
                result["clinic_address"] = street["text"].strip()
                if city:
                    result["clinic_address"] += ", " + city["text"].strip()
                break

    if (
        clinic
        and not result.get("clinic_address")
        and header_region_bottom is not None
        and header_address
        and header_contact
    ):
        header_contact_re = re.compile(
            r"(?i)\b(?:tel|phone|ph|fax|e-mail|email)\b|@|"
            r"\(?\d{3}\)?[\s.-]+\d{3}[\s.-]+\d{4}"
        )
        address_pairs = []
        for street in records:
            if (
                street["y"] > header_region_bottom
                or not street_pattern.match(street["text"])
            ):
                continue
            contacts = [
                record for record in records
                if record["y"] <= header_region_bottom
                and abs(record["y"] - street["y"])
                <= max(8 * min(median_height, 40), 120)
                and abs(record["x"] - street["x"])
                <= max(3 * min(median_height, 40), 300)
                and header_contact_re.search(record["text"])
            ]
            if contacts:
                address_pairs.append(
                    (
                        abs(street["y"] - clinic["y"]),
                        street,
                    )
                )
        if address_pairs:
            _, street = min(address_pairs, key=lambda pair: pair[0])
            city = min(
                (
                    record for record in records
                    if street["y"] < record["y"] <= street["y"] + 180
                    and abs(record["x"] - street["x"]) <= max(450, page_width * 0.2)
                    and postal_pattern.search(record["text"])
                ),
                key=lambda record: record["y"],
                default=None,
            )
            locality = city["text"].strip() if city else locality_from_crop(street)
            result["clinic_address"] = street["text"].strip()
            if locality:
                result["clinic_address"] += ", " + locality.strip()

    if clinic and not result.get("clinic_address"):
        clinic_street, clinic_city = nearby_address(
            clinic,
            x_limit=max(450, page_width * 0.2),
            y_limit=max(200, 12 * median_height),
        )
        if clinic_street:
            locality = (
                clinic_city["text"] if clinic_city else locality_from_crop(clinic_street)
            )
            result["clinic_address"] = clinic_street["text"].strip()
            if locality:
                result["clinic_address"] += ", " + locality.strip()

    if clinic and not result.get("clinic_address"):
        page_width = max(
            (record["right"] for record in records), default=clinic["right"]
        ) - min((record["left"] for record in records), default=clinic["left"])
        contact_re = re.compile(
            r"(?i)\b(?:tel|phone|ph|fax|e-mail|email)\b|@"
        )
        address_candidates = []
        for street in records:
            if street["y"] >= clinic_header_end or not street_pattern.search(street["text"]):
                continue
            cities = [
                record for record in records
                if street["y"] < record["y"] <= street["y"] + 180
                and postal_pattern.search(record["text"])
                and abs(record["x"] - street["x"]) <= max(450, page_width * 0.25)
            ]
            for city in cities:
                supported = any(
                    contact_re.search(record["text"])
                    and street["y"] - max(4 * median_height, 80)
                    <= record["y"]
                    <= city["bottom"] + max(4 * median_height, 80)
                    and min(
                        abs(record["x"] - street["x"]),
                        abs(record["x"] - city["x"]),
                    ) <= max(450, page_width * 0.25)
                    for record in records
                )
                supported = supported or abs(
                    (street["y"] + city["y"]) / 2 - clinic["y"]
                ) <= max(12 * median_height, 400)
                if supported:
                    address_candidates.append((street, city))
        if address_candidates:
            street, city = min(
                address_candidates,
                key=lambda pair: abs(
                    (pair[0]["y"] + pair[1]["y"]) / 2 - clinic["y"]
                ),
            )
            result["clinic_address"] = (
                street["text"].strip() + ", " + city["text"].strip()
            )

    client_label, _ = first_match(
        r"^\s*(?:client(?:\s+name)?|customer(?:\s+name)?|bill\s+to)\s*:?\s*$"
    )
    table = _table_layout(records)
    client_region_end = table["header_y"] if table else float("inf")
    left_records = [
        record for record in records
        if not clinic or record["x"] < clinic["x"]
    ]

    def is_person_name(text):
        text = text.strip()
        if text.isupper() or text.casefold() in {
            "staff member", "staff name", "provider", "veterinarian",
            "invoice", "customer", "client", "bill to", "description",
            "claim form", "quantity subtotal", "animal hospital",
            "receipt number", "net price", "unit price", "new balance",
        }:
            return False
        if clinic and text.casefold() in clinic["text"].casefold():
            return False
        return bool(
            re.fullmatch(
                r"[A-Z][A-Za-z'-]+,\s*[A-Z][A-Za-z'-]+(?:\s+[A-Z][A-Za-z'-]+)?",
                text,
            )
            or re.fullmatch(
                r"[A-Z][A-Za-z'-]+(?:\s+[A-Z](?:[A-Za-z'-]+)?){1,3}",
                text,
            )
            or re.fullmatch(
                r"[A-Z][A-Za-z'’-]+(?:\s+(?:&|and)\s+[A-Z][A-Za-z'’-]+"
                r"|\s+[A-Z][A-Za-z'’-]+){1,3}",
                text,
            )
        )

    name_candidates = [
        record for record in left_records
        if is_person_name(record["text"])
        and record["y"] < client_region_end
        and (not client_label or record["y"] > client_label["y"])
        and (not clinic or record["y"] >= clinic["y"])
    ]
    client_name = min(
        name_candidates,
        key=lambda record: (
            0 if nearby_address(record)[0] else 1,
            record["y"] - (clinic["y"] if clinic else 0),
        ),
        default=None,
    )
    if client_name:
        result["client_name"] = client_name["text"]
        client_street, client_city = nearby_address(client_name, x_limit=900)
        address = [
            record["text"] for record in (client_street, client_city) if record
        ]
        if address:
            result["client_address"] = ", ".join(address)

    for field, pattern in (
        ("patient_id", r"\bpatient\s*id\s*[:#-]?\s*([A-Z0-9-]+)"),
        ("invoice_number", r"\binvoice\s*(?:number|no\.?|#)\s*[:#-]?\s*([A-Z0-9-]+)"),
    ):
        _, match = first_match(pattern)
        if match:
            result[field] = match.group(1)

    invoice_number_labels = [
        record for record in records
        if re.search(r"(?i)\binv[a-z]{2,10}\b", record["text"])
        and not re.search(
            r"(?i)\binv[a-z]{2,10}\s+(?:date|total|balance|due|payment|history)\b",
            record["text"],
        )
    ]
    page_width = max(
        (record["right"] for record in records), default=0
    ) - min((record["left"] for record in records), default=0)
    def label_distance(label, value):
        vertical_gap = abs(
            (label["top"] + label["bottom"] - value["top"] - value["bottom"]) / 2
        )
        horizontal_gap = max(
            0.0,
            label["left"] - value["right"],
            value["left"] - label["right"],
        )
        return vertical_gap + horizontal_gap

    for invoice_number_label in invoice_number_labels:
        inline_number = re.search(
            r"(?i)\binv[a-z]{2,10}\s*(?:(?:number|no\.?|num|#|id|identifier)"
            r"\s*[:#-]?\s*)?[:#-]*\s*"
            r"((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{2,})",
            invoice_number_label["text"],
        )
        if inline_number:
            result["invoice_number"] = inline_number.group(1)
            break
        nearby_numbers = [
            record for record in records
            if record is not invoice_number_label
            and abs(record["y"] - invoice_number_label["y"])
            <= max(140, 4 * median_height)
            and max(
                0.0,
                invoice_number_label["left"] - record["right"],
                record["left"] - invoice_number_label["right"],
            ) <= max(450, page_width * 0.3)
            and not re.fullmatch(
                r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}",
                record["text"].strip(),
            )
            and re.fullmatch(
                r"#?\s*(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{2,}",
                record["text"].strip(),
                re.I,
            )
            and not any(
                other is not invoice_number_label
                and re.fullmatch(r"(?i)\s*[A-Za-z][A-Za-z #./-]{0,30}:\s*", other["text"])
                and label_distance(other, record)
                < label_distance(invoice_number_label, record)
                for other in records
            )
        ]
        if nearby_numbers:
            nearest_number = min(
                nearby_numbers,
                key=lambda record: label_distance(invoice_number_label, record),
            )
            result["invoice_number"] = nearest_number["text"].lstrip("# ").strip()
            break

    if photo_anchors and not result.get("invoice_number"):
        for record in records:
            words = re.findall(r"[A-Za-z]+", record["text"])
            if len(words) < 2 or (
                SequenceMatcher(None, words[0].casefold(), "invoice").ratio() < 0.72
                or SequenceMatcher(None, words[1].casefold(), "number").ratio() < 0.6
            ):
                continue
            values = re.findall(
                r"(?<![A-Z0-9])(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{2,}",
                record["text"],
                re.I,
            )
            if values:
                result["invoice_number"] = values[-1]
                break

    if image is not None and ocr_engine is not None:
        uncertain_invoice_records = [
            record for record in records
            if record["score"] < 0.85
            and re.match(r"(?i)^\s*inv.{0,12}[:#]", record["text"])
            and re.search(r"\d", record["text"])
        ]
        for record in uncertain_invoice_records:
            recovered_number = _invoice_number_from_crop(image, ocr_engine, record)
            if recovered_number:
                result["invoice_number"] = recovered_number
                break

    if table and table.get("patient") and not pet_names:
        _, _, _, patient_rows, _, _ = _table_data(records, table)
        for record in sorted(patient_rows, key=lambda row: row["y"]):
            name = _pet_name(record["text"])
            if name and name.casefold() not in {
                existing.casefold() for existing in pet_names
            }:
                pet_names.append(name)
                pet_evidence.append(f"Patient column: {record['text']}")

    if pet_names:
        result["pet_names"] = pet_names
        result["pet_names_evidence"] = pet_evidence[:10]

    summary_labels = []
    summary_pattern = re.compile(
        r"^\s*(invoice\s+total|grand\s+total|total\s+due|amount\s+due|"
        r"total|subtotal)\s*$",
        re.I,
    )
    for record in records:
        match = summary_pattern.fullmatch(record["text"])
        if not match:
            continue
        if table and record["y"] <= table["header_y"] + 100:
            continue
        amounts = [
            candidate for candidate in records
            if candidate["x"] > record["x"]
            and abs(candidate["y"] - record["y"]) <= 100
            and _MONEY_RE.fullmatch(candidate["text"])
        ]
        if not amounts:
            continue
        amount_record = min(
            amounts,
            key=lambda candidate: abs(candidate["y"] - record["y"]),
        )
        label = match.group(1).lower()
        priority = (
            0 if label in ("invoice total", "grand total", "total due", "amount due")
            else 1 if label == "total"
            else 2
        )
        summary_labels.append((priority, -record["y"], amount_record["text"]))
    if summary_labels:
        amount_text = min(summary_labels)[2]
        result["printed_total"] = format(
            Decimal(amount_text.replace("$", "").replace(",", "")),
            ".2f",
        )

    party_sections = (
        (
            "client",
            re.compile(
                r"(?i)^\s*(?:sent\s+to|ship(?:ped)?\s+to)\s*:\s*(.*?)\s*$"
            ),
        ),
        (
            "clinic",
            re.compile(r"(?i)^\s*clinic\s*(?:\(\s*s\s*\))?\s*:\s*(.*?)\s*$"),
        ),
    )
    column_tolerance = max(5 * median_height, 160)
    block_height = max(20 * median_height, 400)
    contact_re = re.compile(r"(?i)@|\b(?:phone|tel|fax|email)\b")
    for field, label_re in party_sections:
        section = next(
            (
                (record, label_re.fullmatch(record["text"]))
                for record in sorted(records, key=lambda item: (item["y"], item["x"]))
                if label_re.fullmatch(record["text"])
            ),
            None,
        )
        if not section:
            continue
        label, match = section
        column = sorted(
            (
                record for record in records
                if record is not label
                and label["bottom"] - median_height
                <= record["y"] <= label["y"] + block_height
                and abs(record["x"] - label["x"]) <= column_tolerance
            ),
            key=lambda record: (record["y"], record["x"]),
        )
        inline_value = match.group(1).strip()
        name_record = None
        if not inline_value:
            name_record = next(
                (
                    record for record in column
                    if not _MONEY_RE.fullmatch(record["text"])
                    and not street_pattern.match(record["text"])
                    and not postal_pattern.search(record["text"])
                    and not contact_re.search(record["text"])
                    and not re.match(
                        r"(?i)^\s*(?:unit|suite|ste\.?|apt\.?|#)\b",
                        record["text"],
                    )
                    and not _FOOTER_SECTION_RE.fullmatch(record["text"])
                ),
                None,
            )
        value = inline_value or (name_record["text"].strip() if name_record else "")
        if value:
            result[f"{field}_name"] = value

        name_y = name_record["y"] if name_record else label["y"]
        street = next(
            (
                record for record in column
                if record["y"] > name_y and street_pattern.match(record["text"])
            ),
            None,
        )
        if not street:
            continue
        postal = next(
            (
                record for record in column
                if street["y"] < record["y"] <= street["y"] + block_height
                and postal_pattern.search(record["text"])
            ),
            None,
        )
        if not postal:
            continue
        address_parts = [street["text"].strip()]
        address_parts.extend(
            record["text"].strip()
            for record in column
            if street["y"] < record["y"] < postal["y"]
            and not contact_re.search(record["text"])
            and not _MONEY_RE.fullmatch(record["text"])
        )
        address_parts.append(postal["text"].strip())
        result[f"{field}_address"] = ", ".join(address_parts)

    for field, value in result.items():
        if field.endswith("_address") and value:
            value = re.sub(
                r"(?<![A-Za-z])([A-Z]{2})(?=\d{5}(?:-\d{4})?\b)",
                r"\1 ",
                value,
            )
            parts = []
            seen = set()
            for part in re.split(r"\s*,\s*", value):
                normalized = re.sub(r"[^a-z0-9]+", " ", part.casefold()).strip()
                if normalized and normalized not in seen:
                    parts.append(part.strip())
                    seen.add(normalized)
            result[field] = ", ".join(parts)

    return result
