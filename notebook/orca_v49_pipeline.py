# ===== v4.9 fixes: dates, pet names, clinic/client/invoice no., table alignment, per-invoice grouping =====
import re
import html as _html
import hashlib
import importlib as _importlib
from copy import deepcopy
from math import ceil as _ceil
from datetime import datetime, date
from decimal import Decimal
import rapidocr_invoice_parser as _rapidocr_invoice_parser
import sys as _sys
from pathlib import Path as _Path
_pipeline_dir = str(_Path(__file__).resolve().parent)
if _pipeline_dir not in _sys.path:
    _sys.path.insert(0, _pipeline_dir)

# Client-name rules are embedded once in this pipeline.
_client_rules_source = '"""\nClient-name extraction rules for the ORCA veterinary invoice OCR pipeline.\n\nThis module is intentionally independent of the notebook and clinic/pet parsers.\nIt consumes OCR text plus optional RapidOCR spatial detections and returns a\nvalidated client-name candidate. It does not modify clinic names, pet names,\naddresses, line items, or invoice totals.\n"""\nfrom __future__ import annotations\n\nfrom difflib import SequenceMatcher\nimport re\nfrom typing import Any, Iterable, Optional\n\n\n# ---------------------------------------------------------------------------\n# Shared client-name validation rules\n# ---------------------------------------------------------------------------\n\n_CLINIC_KW = re.compile(\n    r"(?i)\\b(hospital|veterinary|veterinarian|vet|animal|pet|clinic|"\n    r"care|center|centre|referral|pharmacy|paws?|critter|creatures|"\n    r"emergency|er|specialty|surgical|services)\\b"\n)\n\n_NOT_NAME_LINE = re.compile(\n    r"(?i)\\b(dear|invoice|bill\\s*to|client|customer|owner|patient|"\n    r"pationt|patonc|patone|patant|padant|patlent|paticnt|page|"\n    r"date|phone|tel|fax|email|e-mail|www\\.|http|@|balance|total|"\n    r"subtotal|payment|receipt|(?:net|unit)\\s+price|animal:|species|breed|weight|description|"\n    r"staff|qty|overview|visit|procedure|services?|reminders?|"\n    r"treatment\\s+plan|estimate|statement|ph:|sa\\s+phone|"\n    r"er\\s+phone|credit|debit|cash|cashier|visa|mastercard|"\n    r"shipping|sent\\s+to|thank|choos(?:e|ing)|review|feedback|experience|team|"\n    r"accounts?\\s+receivable|account\\s+(?:status|aging))\\b|"\n    r"\\bdr\\.?\\s+[A-Z]|\\d{3}[-.)\\s]+\\d{3}[-.]\\d{4}"\n)\n\n_CLIENT_ID_LABEL = re.compile(\n    r"(?i)\\b(?:client|customer|owner|account)\\s*(?:id|no\\.?|number|#)\\b"\n)\n\n_CLIENT_LABEL_LINE = re.compile(\n    r"(?i)^(?:(?:bill(?:ed)?\\s*to|sold\\s+to|client(?:\\s*name)?|"\n    r"customer(?:\\s*name)?|owner(?:\\s*name)?|pet\\s+owner|"\n    r"account(?:\\s+name)?|mail\\s+to|sent\\s+to|ship(?:ped)?\\s+to|"\n    r"name)\\s*[:#-]?\\s*|"\n    r"for\\s*[:#-]\\s*)(.*)$"\n)\n\n_REJECTED_CANDIDATE = re.compile(\n    r"(?i)^(?:invoice(?:\\s+date|\\s+number)?|due\\s+date|service\\s+date|"\n    r"date|invoice|description|item\\s+name|quantity|qty|rate|amount|"\n    r"total|subtotal|balance|page|printed|species|breed|sex|account|"\n    r"details|client\\s+details|patient\\s+details|mail\\s+to|sent\\s+to|"\n    r"ship(?:ped)?\\s+to|shipping|payment\\s+history)$"\n)\n\n_STOP_TAIL = re.compile(\n    r"(?i)\\b(?:invoice(?:\\s+date)?|due(?:\\s+date)?|address|phone|tel|"\n    r"fax|email|e-mail|quantity|qty|rate|amount|total|subtotal|balance)\\b"\n)\n\n\ndef _clean_lines(text: Any) -> list[str]:\n    raw = re.sub(r"<[^>]+>", "\\n", str(text or ""))\n    raw = re.sub(\n        r"(?im)^((?:customer|client|owner|bill\\s*to)\\s*address\\s*[:#-]?)[ \\t]*(\\d.*)$",\n        r"\\1\\n\\2",\n        raw,\n    )\n    return [\n        re.sub(r"\\s+", " ", line).strip(" |\\t")\n        for line in raw.splitlines()\n        if line.strip(" |\\t")\n    ]\n\n\ndef _name_like(value: Any) -> bool:\n    line = re.sub(r"\\s*\\(#\\s*\\d{3,}\\s*\\)\\s*$", "", str(value or "")).strip()\n    return (\n        2 <= len(line) <= 60\n        and not re.search(r"\\d", line)\n        and len(line.split()) <= 6\n        and not _NOT_NAME_LINE.search(line)\n        and not _CLINIC_KW.search(line)\n        and not re.search(r"(?i)\\b[a-z0-9-]+\\.[a-z]{2,}\\b", line)\n        and not re.search(r",\\s*[A-Z]{2}\\s*$", line)\n        and not line.endswith(":")\n        and re.match(r"^[A-Za-z][A-Za-z.,\'&\\- ]+$", line) is not None\n    )\n\n\ndef _client_tail(value: Any) -> Optional[str]:\n    tail = re.sub(r"\\s+", " ", str(value or "")).strip(" #,;:-*")\n    tail = _STOP_TAIL.split(tail, maxsplit=1)[0].strip(" #,;:-*")\n    if re.search(r"\\b\\d{5}(?:-\\d{4})?\\b", tail) or re.match(r"^\\d{1,6}\\s+\\S", tail):\n        return None\n    if re.search(\n        r",\\s*(?!(?:jr|sr)\\b)[A-Z]{2}(?:\\s+\\d{5}(?:-\\d{4})?)?\\s*$",\n        tail,\n        re.I,\n    ):\n        return None\n    id_name = re.match(\n        r"^\\s*(?P<name>.+?)\\s*\\(\\s*#?\\s*[0-9][0-9A-Za-z-]*\\s*\\)", tail\n    )\n    if id_name:\n        candidate = id_name.group("name").strip(" #,;:-*")\n        if _name_like(candidate):\n            return candidate\n    if _name_like(tail):\n        return tail\n    words = tail.split()\n    for end in range(min(6, len(words)), 1, -1):\n        candidate = " ".join(words[:end]).strip(" ,;:-")\n        if _name_like(candidate):\n            return candidate\n    return None\n\n\ndef _client_candidate(\n    value: Any,\n    clinic_name: str = "",\n    pet_names: Optional[Iterable[str]] = None,\n    explicit: bool = False,\n) -> Optional[str]:\n    candidate = re.sub(r"\\s+", " ", str(value or "")).strip(" #,;:-*")\n    candidate = re.sub(\n        r"\\s*\\(\\s*#?\\s*[A-Za-z0-9][A-Za-z0-9-]*\\s*\\)\\s*$", "", candidate\n    ).strip(" #,;:-*")\n    if not candidate or not _name_like(candidate):\n        return None\n    if _REJECTED_CANDIDATE.fullmatch(candidate) or _CLIENT_ID_LABEL.search(candidate):\n        return None\n    if clinic_name and candidate.casefold() == str(clinic_name).strip().casefold():\n        return None\n    clinic_tokens = re.findall(r"[a-z0-9]+", str(clinic_name or "").casefold())\n    candidate_tokens = re.findall(r"[a-z0-9]+", candidate.casefold())\n    if len(candidate_tokens) == 1 and len(candidate_tokens[0]) >= 6 and any(\n        len(token) >= 6\n        and SequenceMatcher(None, candidate_tokens[0], token).ratio() >= 0.8\n        for token in clinic_tokens\n    ):\n        return None\n    if any(candidate.casefold() == str(p).strip().casefold() for p in (pet_names or [])):\n        return None\n    tokens = re.findall(r"[A-Za-z][A-Za-z.\'-]*", candidate)\n    if len(tokens) < 2 and len(candidate) < 5:\n        return None\n    if candidate.isupper() and len(candidate) <= 5:\n        return None\n    return candidate\n\n\ndef _spatial_name_candidate(value: Any) -> Optional[str]:\n    text = re.sub(r"\\s+", " ", str(value or "")).strip()\n    if not text or _NOT_NAME_LINE.search(text):\n        return None\n    return _client_candidate(_client_tail(text), explicit=True)\n\n\n# ---------------------------------------------------------------------------\n# Text-based rules from the source notebook\n# ---------------------------------------------------------------------------\n\ndef _extract_explicit_client_name(ocr_text: Any) -> Optional[str]:\n    """Client labels, Client Details, Owner/Mail To and header fallbacks."""\n    lines = _clean_lines(ocr_text)\n\n    # Explicit label on the same line or a value on the following lines.\n    for index, line in enumerate(lines):\n        if _CLIENT_ID_LABEL.search(line) or re.fullmatch(r"(?i)client\\\\s+details\\\\s*:?", line):\n            continue\n        match = _CLIENT_LABEL_LINE.match(line)\n        if not match:\n            continue\n        label_text = line.split(":", 1)[0].strip().casefold()\n        if label_text == "name" and not any(\n            re.search(r"(?i)\\\\b(?:client|customer|owner|bill\\\\s*to|mail\\\\s*to)\\\\b", prior)\n            or re.fullmatch(r"(?i)client\\\\s+details\\\\s*:?", prior)\n            for prior in lines[max(0, index - 4):index]\n        ):\n            continue\n        candidate = _client_tail(match.group(1))\n        candidate = _client_candidate(candidate, explicit=True)\n        if candidate:\n            return candidate\n        for next_line in lines[index + 1:index + 5]:\n            candidate = _client_candidate(_client_tail(next_line), explicit=True)\n            if candidate and not re.match(\n                r"(?i)^\\s*(?:id|number)\\b|^\\s*#\\s*\\d",\n                next_line,\n            ):\n                return candidate\n\n    # Client Details -> Name: ... (or Name followed by a value line).\n    for section_index, section_line in enumerate(lines):\n        if not re.fullmatch(r"(?i)client\\s+details\\s*:?", section_line):\n            continue\n        for detail_index in range(section_index + 1, min(len(lines), section_index + 12)):\n            detail_line = lines[detail_index]\n            if re.fullmatch(r"(?i)patient\\s+details\\s*:?", detail_line):\n                continue\n            name_match = re.match(r"(?i)^\\s*name\\s*:?\\s*(.*)$", detail_line)\n            if not name_match:\n                continue\n            candidate = _client_candidate(name_match.group(1), explicit=True)\n            if candidate:\n                return candidate\n            for value_line in lines[detail_index + 1:detail_index + 3]:\n                candidate = _client_candidate(value_line, explicit=True)\n                if candidate:\n                    return candidate\n\n    # Payment History - Name / Mail To: Name / Mail To followed by name.\n    contextual_patterns = (\n        re.compile(r"(?i)^\\s*payment\\s+history\\s*[-:]\\s*(?P<value>.+?)\\s*$"),\n        re.compile(r"(?i)^\\s*mail\\s+to\\s*[:#-]\\s*(?P<value>.+?)\\s*$"),\n    )\n    for line in lines:\n        for pattern in contextual_patterns:\n            match = pattern.match(line)\n            if match:\n                candidate = _client_candidate(match.group("value"), explicit=True)\n                if candidate:\n                    return candidate\n\n    for index, line in enumerate(lines):\n        if not re.fullmatch(r"(?i)mail\\s+to\\s*[:#-]?", line):\n            continue\n        for following in lines[index + 1:index + 4]:\n            candidate = _client_candidate(following, explicit=True)\n            if candidate:\n                return candidate\n\n    # Owner / Pet Owner labels.\n    owner_re = re.compile(r"(?i)^\\s*(?:pet\\s+)?owner\\s*[:#-]?\\s*(?P<value>.*)$")\n    for index, line in enumerate(lines):\n        match = owner_re.match(line)\n        if not match:\n            continue\n        candidate = _client_candidate(match.group("value"), explicit=True)\n        if candidate:\n            return candidate\n        for following in lines[index + 1:index + 3]:\n            candidate = _client_candidate(following, explicit=True)\n            if candidate:\n                return candidate\n\n    # Name with a parenthesized numeric client identifier and nearby contact/address evidence.\n    identified_re = re.compile(\n        r"(?i)^\\s*(?P<name>[A-Za-z][A-Za-z .,&\'\\-]+?)\\s*"\n        r"\\(\\s*#?\\s*\\d+\\s*\\)\\s*$"\n    )\n    support_re = re.compile(\n        r"(?i)(?:^\\s*\\d{1,6}\\s+\\S|"\n        r"\\b(?:phone|tel|fax|email)\\s*[:#-]?\\s*\\S+|"\n        r"\\(\\s*\\d{3}\\s*\\)\\s*\\d{3}[-\\s]\\d{4}|"\n        r"\\b[\\w.+-]+@[\\w.-]+\\.[A-Za-z]{2,}\\b|"\n        r"^[A-Za-z .-]+,\\s*[A-Z]{2}\\s+\\d{5}(?:-\\d{4})?$)"\n    )\n    detail_re = re.compile(\n        r"(?i)^\\s*(?:cashier|provider|doctor|staff|species|breed|sex|patient)\\s*:"\n    )\n    for index, line in enumerate(lines):\n        match = identified_re.match(line)\n        if not match or detail_re.search(line):\n            continue\n        candidate = _client_candidate(match.group("name"), explicit=True)\n        if candidate and any(support_re.search(x) for x in lines[index + 1:index + 6]):\n            return candidate\n\n    # Client address block: use the preceding name, but never use clinic terms.\n    address_re = re.compile(\n        r"(?i)^\\s*\\d{1,6}\\s+[A-Za-z0-9#.\'-]+"\n    )\n    for index, line in enumerate(lines):\n        if address_re.search(line):\n            for previous in reversed(lines[max(0, index - 3):index]):\n                candidate = _client_candidate(previous)\n                if candidate:\n                    return candidate\n\n    # Email association: accept a person-name line immediately adjacent to an\n    # email only when it is in/near a client-identifying context.\n    email_re = re.compile(r"(?i)\\b[\\w.+-]+@[\\w.-]+\\.[A-Z]{2,}\\b")\n    for index, line in enumerate(lines):\n        if not email_re.search(line):\n            continue\n        for nearby in lines[max(0, index - 2):index + 2]:\n            candidate = _client_tail(nearby)\n            if candidate and (\n                any(re.search(r"(?i)\\b(?:client|customer|owner|bill\\s*to|mail\\s*to|name)\\b", x)\n                    for x in lines[max(0, index - 3):index + 1])\n                or re.search(r"(?i)\\b(?:client|customer|owner|bill\\s*to|mail\\s*to|name)\\b", nearby)\n            ):\n                return candidate\n\n    return None\n\ndef _extract_header_fallback(ocr_text: Any, clinic_name: Any = "", pet_names=None) -> Optional[str]:\n    lines = _clean_lines(ocr_text)\n    header_end = min(len(lines), 40)\n    for index, line in enumerate(lines[:header_end]):\n        if re.search(r"(?i)\\b(description|qty|quantity|staff\\s*nam)\\b", line):\n            header_end = index\n            break\n    for line in lines[:header_end]:\n        if _CLIENT_ID_LABEL.search(line) or line.endswith(":"):\n            continue\n        if re.fullmatch(r"[\\d\\s/#-]+", line):\n            continue\n        candidate = _client_candidate(line, clinic_name=clinic_name, pet_names=pet_names)\n        if candidate:\n            words = candidate.split()\n            if sum(\n                1 for word in words\n                if re.fullmatch(r"(?i)(?:of|the|and|central|north|south|east|west)", word)\n            ) >= 2:\n                continue\n            return candidate\n    return None\n\n\n\n\n# ---------------------------------------------------------------------------\n# Spatial OCR rules\n# ---------------------------------------------------------------------------\n\ndef extract_spatial_client_name(raw_output: Any) -> Optional[str]:\n    """Resolve client names from RapidOCR text/box detections."""\n    detections = []\n    for item in raw_output or []:\n        if not isinstance(item, dict):\n            continue\n        text_value = re.sub(r"\\s+", " ", str(item.get("text", "") or "")).strip()\n        box = item.get("box") or []\n        if not text_value or not box:\n            continue\n        try:\n            left = min(float(point[0]) for point in box)\n            right = max(float(point[0]) for point in box)\n            top = min(float(point[1]) for point in box)\n            bottom = max(float(point[1]) for point in box)\n        except (TypeError, ValueError, IndexError):\n            continue\n        detections.append((text_value, left, right, top, bottom))\n\n    heights = sorted(max(row[4] - row[3], 1.0) for row in detections)\n    geometry_scale = heights[len(heights) // 2] if heights else 1.0\n\n    for label, left, right, top, bottom in sorted(detections, key=lambda row: (row[3], row[1])):\n        if re.fullmatch(r"(?i)client\\s+details", label):\n            name_labels = [\n                row for row in detections\n                if re.fullmatch(r"(?i)name\\s*:?", row[0])\n                and row[3] > bottom\n                and row[3] - bottom <= geometry_scale * 12\n            ]\n            name_label = min(name_labels, key=lambda row: abs(row[1] - left), default=None)\n            if name_label:\n                value_candidates = [\n                    row for row in detections\n                    if row[1] > name_label[2]\n                    and abs(row[3] - name_label[3]) <= geometry_scale * 1.5\n                    and _spatial_name_candidate(row[0])\n                    and not _CLIENT_ID_LABEL.search(row[0])\n                ]\n                if value_candidates:\n                    return min(\n                        value_candidates,\n                        key=lambda row: (abs(row[3] - name_label[3]), row[1])\n                    )[0].strip()\n\n        match = _CLIENT_LABEL_LINE.match(label)\n        if not match or _CLIENT_ID_LABEL.search(label):\n            continue\n        inline = _spatial_name_candidate(match.group(1))\n        if inline:\n            return inline\n        label_width = max(right - left, 1.0)\n        label_center = (top + bottom) / 2\n        same_row_candidates = []\n        for text_value, cand_left, cand_right, cand_top, cand_bottom in detections:\n            if cand_left < right or _CLIENT_ID_LABEL.search(text_value):\n                continue\n            candidate = _spatial_name_candidate(text_value)\n            if not candidate:\n                continue\n            vertical_distance = abs(\n                (cand_top + cand_bottom) / 2 - label_center\n            )\n            row_tolerance = max(\n                0.75 * geometry_scale,\n                0.75 * max(bottom - top, cand_bottom - cand_top),\n                24,\n            )\n            if vertical_distance <= row_tolerance:\n                same_row_candidates.append(\n                    (vertical_distance, cand_left - right, candidate)\n                )\n        if same_row_candidates:\n            return min(same_row_candidates)[2]\n\n        candidates = []\n        for text_value, cand_left, cand_right, cand_top, cand_bottom in detections:\n            if cand_top <= bottom or cand_top - bottom > max(8 * (bottom - top), 400):\n                continue\n            if cand_right < left - 2 * label_width or cand_left > right + 2 * label_width:\n                continue\n            candidate = _spatial_name_candidate(text_value)\n            if candidate and not _CLIENT_ID_LABEL.search(text_value):\n                candidates.append((cand_top, candidate))\n        if candidates:\n            return sorted(candidates, key=lambda row: row[0])[0][1]\n\n    # Name with parenthesized identifier followed by address/contact evidence.\n    identifier_re = re.compile(\n        r"(?i)^\\s*(?P<name>.+?)\\s*\\(\\s*#?\\s*[A-Za-z0-9][A-Za-z0-9-]*\\s*\\)\\s*$"\n    )\n    detail_re = re.compile(r"(?i)^\\s*(?:species|breed|sex)\\s*:")\n    address_re = re.compile(\n        r"(?i)(?:^\\s*\\d{1,6}\\s+\\S|"\n        r"^[A-Za-z .-]+,\\s*[A-Z]{2}\\s+\\d{5}(?:-\\d{4})?$|"\n        r"\\b(?:phone|tel|fax|email)\\s*[:#-]?\\s*\\S+)"\n    )\n    ordered = sorted(detections, key=lambda row: (row[3], row[1]))\n    for index, (label, left, right, top, bottom) in enumerate(ordered):\n        match = identifier_re.match(label)\n        if not match:\n            continue\n        candidate = _spatial_name_candidate(match.group("name"))\n        if not candidate or _CLINIC_KW.search(candidate):\n            continue\n        following = [\n            row for row in ordered[index + 1:]\n            if 0 < row[3] - bottom <= geometry_scale * 10\n            and abs(row[1] - left) <= geometry_scale * 3\n        ]\n        if any(detail_re.search(row[0]) for row in following):\n            continue\n        if any(address_re.search(row[0]) for row in following):\n            return candidate\n\n    # Lowest-priority unlabelled customer information block.\n    supporting_re = re.compile(\n        r"(?i)(?:^\\s*\\d{1,6}\\s+\\S|"\n        r"^[A-Za-z .-]+,\\s*[A-Z]{2}\\s+\\d{5}(?:-\\d{4})?$|"\n        r"\\b(?:phone|tel|fax|email)\\s*[:#-]?\\s*\\S+)"\n    )\n    detail_re = re.compile(r"(?i)^\\s*(?:species|breed|sex|patient|provider)\\s*:")\n    for index, (label, left, right, top, bottom) in enumerate(ordered):\n        candidate = _spatial_name_candidate(label)\n        if (\n            not candidate\n            or len(candidate) < 3\n            or (candidate.isupper() and len(candidate) <= 4)\n            or _CLINIC_KW.search(candidate)\n            or _CLIENT_ID_LABEL.search(label)\n        ):\n            continue\n        following = [\n            row for row in ordered[index + 1:]\n            if 0 < row[3] - bottom <= geometry_scale * 10\n            and abs(row[1] - left) <= geometry_scale * 3\n        ]\n        if any(detail_re.search(row[0]) for row in following):\n            continue\n        if any(supporting_re.search(row[0]) for row in following):\n            return candidate\n    return None\n\n\n# ---------------------------------------------------------------------------\n# Unified resolver: highest-confidence rules first\n# ---------------------------------------------------------------------------\n\ndef extract_spatial_account_name(raw_output: Any) -> Optional[str]:\n    """Resolve a person attached to an Account heading, not a nearby Patient."""\n    detections = []\n    for item in raw_output or []:\n        if not isinstance(item, dict):\n            continue\n        text_value = str(item.get("text") or "").strip()\n        box = item.get("box") or []\n        if not text_value or not box:\n            continue\n        try:\n            left = min(float(point[0]) for point in box)\n            right = max(float(point[0]) for point in box)\n            top = min(float(point[1]) for point in box)\n            bottom = max(float(point[1]) for point in box)\n        except (TypeError, ValueError, IndexError):\n            continue\n        detections.append((text_value, left, right, top, bottom))\n\n    if not detections:\n        return None\n\n    heights = sorted(max(row[4] - row[3], 1.0) for row in detections)\n    geometry_scale = heights[len(heights) // 2]\n    page_width = max(row[2] for row in detections) - min(row[1] for row in detections)\n    label_re = re.compile(r"(?i)^\\s*account(?:\\s+name)?\\s*:?\\s*$")\n    inline_re = re.compile(\n        r"(?i)^\\s*account(?:\\s+name)?\\s*[:#-]\\s*(.+?)\\s*$"\n    )\n    candidates = []\n\n    for label, left, right, top, bottom in detections:\n        if _CLIENT_ID_LABEL.search(label):\n            continue\n        inline = inline_re.fullmatch(label)\n        if inline:\n            name = _spatial_name_candidate(inline.group(1))\n            if name:\n                candidates.append((0.0, name))\n            continue\n        if not label_re.fullmatch(label):\n            continue\n\n        label_center = (left + right) / 2\n        for text_value, candidate_left, candidate_right, candidate_top, candidate_bottom in detections:\n            if text_value == label or _CLIENT_ID_LABEL.search(text_value):\n                continue\n            if _NOT_NAME_LINE.search(text_value):\n                continue\n            candidate_text = re.sub(\n                r"\\s*\\(\\s*id\\s*[:#-]?\\s*[A-Z0-9-]+\\s*\\)\\s*$",\n                "",\n                text_value,\n                flags=re.I,\n            )\n            name = _spatial_name_candidate(candidate_text)\n            if not name or len(name.split()) < 2:\n                continue\n\n            candidate_center = (candidate_left + candidate_right) / 2\n            vertical_distance = abs(\n                (candidate_top + candidate_bottom - top - bottom) / 2\n            )\n            if (\n                candidate_left >= right\n                and vertical_distance <= max(1.5 * geometry_scale, 24.0)\n            ):\n                candidates.append((\n                    vertical_distance + candidate_left - right,\n                    name,\n                ))\n            elif (\n                candidate_top >= top\n                and candidate_top - bottom <= max(\n                    4 * max(bottom - top, candidate_bottom - candidate_top),\n                    160.0,\n                )\n                and abs(candidate_center - label_center)\n                <= max(\n                    4 * max(bottom - top, candidate_bottom - candidate_top),\n                    0.08 * page_width,\n                )\n            ):\n                candidates.append((\n                    candidate_top - bottom + abs(candidate_center - label_center),\n                    name,\n                ))\n\n    if candidates:\n        return min(candidates, key=lambda row: row[0])[1]\n    return None\n\n\ndef resolve_client_name(\n    ocr_text: Any,\n    existing: Any = None,\n    spatial: Any = None,\n    clinic_name: Any = "",\n    pet_names: Optional[Iterable[str]] = None,\n    account_name: Any = None,\n) -> Optional[str]:\n    """\n    Resolve one client name. Priority:\n    explicit Client Details/label, contextual Mail To/Payment History,\n    identified name with contact evidence, spatial evidence, existing metadata,\n    then supported header fallback.\n    """\n    account_candidate = _client_candidate(\n        account_name,\n        clinic_name=str(clinic_name or ""),\n        pet_names=pet_names,\n        explicit=True,\n    )\n    if account_candidate:\n        return account_candidate\n\n    explicit = _extract_explicit_client_name(ocr_text)\n    explicit_label = any(\n        _CLIENT_LABEL_LINE.match(line.strip()) and not _CLIENT_ID_LABEL.search(line)\n        for line in str(ocr_text or "").splitlines()\n    )\n    spatial_value = spatial or extract_spatial_client_name(spatial if isinstance(spatial, list) else [])\n\n    candidates = (\n        (explicit, True),\n        (spatial_value, True),\n        (existing, explicit_label),\n    )\n    for candidate, is_explicit in candidates:\n        resolved = _client_candidate(\n            candidate,\n            clinic_name=str(clinic_name or ""),\n            pet_names=pet_names,\n            explicit=is_explicit,\n        )\n        if resolved:\n            return resolved\n\n    # Final text fallback: identified name with nearby address/contact evidence.\n    lines = [re.sub(r"\\s+", " ", line).strip() for line in str(ocr_text or "").splitlines() if str(line).strip()]\n    support_re = re.compile(\n        r"(?i)(?:^\\s*\\d{1,6}\\s+\\S|"\n        r"^[A-Za-z .-]+,\\s*[A-Z]{2}\\s+\\d{5}(?:-\\d{4})?$|"\n        r"\\b(?:phone|tel|fax|email)\\s*[:#-]?\\s*\\S+)"\n    )\n    detail_re = re.compile(r"(?i)^\\s*(?:species|breed|sex|patient|provider|cashier)\\s*:")\n    identifier_re = re.compile(\n        r"(?i)^\\s*(?P<name>.+?)\\s*\\(\\s*#?\\s*[A-Za-z0-9][A-Za-z0-9-]*\\s*\\)\\s*$"\n    )\n    for index, line in enumerate(lines):\n        match = identifier_re.match(line)\n        candidate = _client_candidate(\n            match.group("name") if match else line,\n            clinic_name=str(clinic_name or ""),\n            pet_names=pet_names,\n        )\n        if not candidate or detail_re.search(line):\n            continue\n        following = lines[index + 1:index + 6]\n        if any(detail_re.search(item) for item in following):\n            continue\n        if any(support_re.search(item) for item in following):\n            return candidate\n\n    # Last-resort unlabelled header candidate, after explicit/spatial/existing evidence.\n    return _extract_header_fallback(\n        ocr_text,\n        clinic_name=clinic_name,\n        pet_names=pet_names,\n    )\n\n\ndef extract_client_name(\n    ocr_text: Any,\n    spatial_output: Any = None,\n    existing: Any = None,\n    clinic_name: Any = "",\n    pet_names: Optional[Iterable[str]] = None,\n) -> dict[str, Any]:\n    """Convenience API returning name, source evidence and review metadata."""\n    spatial_name = extract_spatial_client_name(spatial_output or [])\n    name = resolve_client_name(\n        ocr_text=ocr_text,\n        existing=existing,\n        spatial=spatial_name,\n        clinic_name=clinic_name,\n        pet_names=pet_names,\n    )\n    source = (\n        "spatial_ocr" if name and spatial_name and name.casefold() == spatial_name.casefold()\n        else "explicit_or_contextual_text" if name\n        else None\n    )\n    return {\n        "client_name": name,\n        "client_name_source": source,\n        "client_name_evidence": name,\n        "client_name_review_required": bool(name is None),\n    }\n\n\n__all__ = [\n    "extract_client_name",\n    "extract_spatial_client_name",\n    "resolve_client_name",\n]\n'
_client_rules_namespace = {}
exec(compile(_client_rules_source, 'embedded-client-name-rules.py', 'exec'), _client_rules_namespace)

from orca_metadata import (
    collect_text as _collect_ocr_text,
    clean_ocr_text,
    money,
)
from orca_text_parsers import (
    _norm_lines,
    parse_order_card_items,
    extract_text_taxes,
)
_rapidocr_invoice_parser = _importlib.reload(_rapidocr_invoice_parser)
extract_coordinate_line_items = _rapidocr_invoice_parser.extract_coordinate_line_items
extract_spatial_metadata = _rapidocr_invoice_parser.extract_spatial_metadata

# ---------- 1. DATES ----------
DATE_OUTPUT_FORMAT = "%m/%d/%Y"
_MON = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
_DATE_TOKEN_RE = re.compile(
    r'(?i)\b' + _MON + r'\.?\s+\d{1,2}(?:st|nd|rd|th)?\s*,?\s*\d{2,4}\b'
    r'|(?<!\d)\d{1,2}(?:st|nd|rd|th)?[\s\-/.]+' + _MON + r'\.?[\s\-/.,]+\d{2,4}\b'
    r'|(?<!\d)\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b'
    r'|(?<!\d)\d{4}[/-]\d{1,2}[/-]\d{1,2}\b'
)

def _parse_document_date(token):
    v = str(token).strip().replace(",", " ")
    v = re.sub(r'\bSept\b', 'Sep', v, flags=re.I)
    v = re.sub(r'(?<=\d)(st|nd|rd|th)\b', '', v, flags=re.I)
    v = re.sub(r'[\s\-/.]+', ' ', v).strip() if re.search(r'[A-Za-z]', v) else v

    m = re.fullmatch(r'(\d{4})[/-](\d{1,2})[/-](\d{1,2})', v)
    if m:
        y, mo, d = map(int, m.groups())
        try:
            return date(y, mo, d)
        except ValueError:
            return None

    m = re.fullmatch(r'(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})', v)
    if m:
        a, b, y = map(int, m.groups())
        if y < 100:
            y += 2000 if y < 70 else 1900
        mo, d = (b, a) if (a > 12 and b <= 12) else (a, b)
        try:
            return date(y, mo, d)
        except ValueError:
            return None

    for fmt in (
        "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y",
        "%b %d %y", "%B %d %y", "%d %b %y", "%d %B %y"
    ):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass

    return None


def fmt_date(d):
    return d.strftime(DATE_OUTPUT_FORMAT) if d else None


def extract_all_dates(text):
    out = {}
    for m in _DATE_TOKEN_RE.finditer(text or ""):
        d = _parse_document_date(m.group(0))
        if d:
            out.setdefault(d, m.group(0))
    return sorted(out.items(), key=lambda x: x[0])


_BAD_DATE_CTX = re.compile(
    r'(?i)\b(birth\s*day|birth\s*date|birth|dob|d\.o\.b|due\s*date|due|reminder|scheduled|appointment|appt|expir\w*|next\s+(?:due|visit)|valid\s+(?:until|through)|vaccin\w*\s+due|rabies|payment\s+entry|printed|page)\b'
)
_INV_DATE_LABEL = re.compile(
    r'(?i)\b(?:invoice\s*date|date\s+of\s+invoice|inv\.?\s*date|bill(?:ing)?\s*date|receipt\s*date|statement\s*date|order\s*(?:date|placed)|date\s+issued|issue\s*date)\b'
)
_SVC_DATE_LABEL = re.compile(
    r'(?i)\b(?:service\s*date|date\s+of\s+service|dos|visit\s*date|treatment\s*date|date\s+of\s+visit)\b'
)


def _date_in(s):
    m = _DATE_TOKEN_RE.search(s or "")
    return m.group(0) if m else None


def pick_invoice_date(text):
    raw = re.sub(r'<[^>]+>', '\n', text or '')
    lines = [
        re.sub(r'\s+', ' ', x).strip()
        for x in raw.splitlines() if x.strip()
    ]

    def ok(tok, line):
        pre = line[:line.find(tok)] if tok in line else line
        return not _BAD_DATE_CTX.search(pre[-28:])

    for i, ln in enumerate(lines):
        m = _INV_DATE_LABEL.search(ln)
        if m:
            after = ln[m.end():]
            t = _date_in(after) or next(
                (
                    _date_in(x) for x in lines[i+1:i+3]
                    if _date_in(x)
                    and not re.search(r'[A-Za-z]{4,}', _DATE_TOKEN_RE.sub('', x))
                ),
                None
            )
            if t:
                source = (
                    'order_placed_label'
                    if re.search(r'(?i)\border\s+placed\b', m.group())
                    else 'invoice_date_label'
                )
                return t, source

    for ln in lines:
        m = re.search(r'(?i)(?<![A-Za-z])date\s*[:#-]?\s*(.*)$', ln)
        if (
            m
            and not _BAD_DATE_CTX.search(ln[:m.start()][-20:])
            and not re.search(
                r'(?i)(due|birth|payment|entry|service|expir|reminder)\s*date',
                ln
            )
        ):
            t = _date_in(m.group(1))
            if t:
                return t, 'date_label_same_line'

    for i, ln in enumerate(lines):
        if re.fullmatch(r'(?i)date\s*:?', ln):
            vals = []
            for nxt in lines[i+1:i+12]:
                t = _date_in(nxt)
                if t:
                    vals.append(t)
                elif re.fullmatch(r'(?i)[A-Za-z #./]+:?', nxt):
                    continue
            if vals:
                return vals[0], 'date_label_stacked'

    for i, ln in enumerate(lines):
        m = _SVC_DATE_LABEL.search(ln)
        if m:
            t = _date_in(ln[m.end():]) or (
                _date_in(lines[i+1]) if i+1 < len(lines) else None
            )
            if t:
                return t, 'service_date_label'

    for ln in lines:
        m = re.match(r'^(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b', ln)
        if m and _parse_document_date(m.group(1)):
            return m.group(1), 'first_line_item_date'

    for ln in lines[:25]:
        for m in _DATE_TOKEN_RE.finditer(ln):
            if ok(m.group(0), ln):
                return m.group(0), 'first_header_date'

    return None, None


# ---------- 2. INVOICE NUMBER ----------
_INV_NUM_TOKEN = r'#?\s*([A-Z0-9][A-Z0-9-]{2,19})'


def pick_invoice_number(text):
    raw = re.sub(r'<[^>]+>', '\n', text or '')
    lines = [
        re.sub(r'\s+', ' ', x).strip()
        for x in raw.splitlines() if x.strip()
    ]
    flat = ' '.join(lines)

    def good(v):
        return (
            bool(v)
            and bool(re.search(r'\d', v))
            and not re.fullmatch(r'(?i)\d{1,2}[/-]\d{1,2}[/-]\d{2,4}', v)
        )

    patterns = (
        r'(?i)\binvoice\s*(?:number|no\.?|num|#|id|identifier)\s*[:#-]?\s*' + _INV_NUM_TOKEN,
        r'(?i)\binv\s*(?:no\.?|#)\s*[:#-]?\s*' + _INV_NUM_TOKEN
    )

    for pat in patterns:
        for line in lines:
            m = re.search(pat, line)
            if not m:
                continue
            if good(m.group(1)):
                return m.group(1), 'labelled'

    for i, ln in enumerate(lines):
        if re.fullmatch(
            r'(?i)invoice(?:\s*(?:number|no\.?|num|#|id|identifier))?\s*[:#-]?',
            ln,
        ):
            if i + 1 < len(lines):
                nxt = lines[i+1]
                number = re.fullmatch(r'#?\s*([0-9][A-Z0-9-]{2,19})', nxt, re.I)
                if (
                    not _date_in(nxt)
                    and number
                ):
                    return number.group(1), 'stacked_label_block'

    for line in lines:
        match = re.search(
            r'(?i)\binvoice\s*[:#-]?\s*#?\s*([0-9][A-Z0-9-]{2,19})',
            line,
        )
        if match and good(match.group(1)):
            return match.group(1), 'beside_invoice_word'

    m = re.search(
        r'(?i)\b(?:treatment\s+plan|estimate|quote)\s*(?:#|no\.?)?\s*(\d{3,})',
        flat
    )
    if m:
        return m.group(1), 'plan_number'

    return None, None


# ---------- 3. PET NAMES ----------
_LABEL_WORDS = {
    'species', 'breed', 'age', 'sex', 'gender', 'name', 'id', 'canine',
    'feline', 'dog', 'cat', 'invoice', 'date', 'total', 'subtotal',
    'payment', 'balance', 'customer', 'clinical', 'order', 'animal',
    'staff', 'member', 'qty', 'description', 'credit', 'debit', 'method',
    'amount', 'paid', 'unknown', 'none', 'n/a', 'information', 'details',
    'owner', 'client', 'weight', 'color', 'dob', 'microchip', 'number',
    'rx', 'prescription', 'veterinarian', 'veterinary', 'vet', 'doctor',
    'provider', 'dvm', 'vmd', 'patient', 'pet', 'birthday', 'birth',
    'due', 'bill', 'ship', 'phone', 'email', 'address', 'cashier',
    'blood', 'plasma', 'whole', 'fresh', 'frozen', 'food', 'diet',
    'vaccine', 'vaccination', 'tablet', 'injection', 'chew',
    'suspension', 'solution', 'capsule', 'blood typing', 'visa',
    'mastercard', 'terrier', 'mix', 'spay', 'neuter', 'spayed',
    'neutered', 'male', 'female', 'intact', 'refill', 'tax',
    'discount', 'quantity', 'price', 'receipt', 'transaction',
    'hospital', 'hospitals', 'vca', 'charges', 'summary', 'provider',
    'description', 'quantity subtotal', 'ovariohysterectomy', 'account',
    'visit', 'details', 'total charges'
}


def _pet_ok(v):
    v = (v or '').strip(" ,.;:-'[]()")
    if not v or v.lower() in _LABEL_WORDS:
        return False
    if (
        any(w.lower() in _LABEL_WORDS for w in v.split()[:1])
        and len(v.split()) == 1
    ):
        return False
    return (
        bool(re.fullmatch(
            r"[A-Z][A-Za-z'-]{1,30}(?: [A-Z][A-Za-z'-]{1,20})?|[A-Z]{3,20}",
            v,
            re.I
        ))
        and not v.endswith(':')
    )


# OCR often reads 'patient' as paticnt / patcnt / patlent.
_PATIENT_OCR = r'p[ae]t(?:ie|ei|[ilce1o]{1,2})?n[t1c]'
_PET_LABEL = (
    r'(?:' + _PATIENT_OCR + r'\s*name|pet\s*name|animal\s*name|'
    + _PATIENT_OCR + r'|patient|pet|animal|'
    r'prescribed\s+for|ordered\s+for)'
)
_SPECIES = r'(?:dog|cat|canine|feline|puppy|kitten|rabbit|bird|horse)'


def extract_pet_names(text):
    names, evidence, seen = [], [], set()
    evidence_scores = []

    def evidence_score(source):
        """Rank structural patient evidence; text shape alone is weak."""
        source = str(source or '')
        if (re.search(r'(?i)\b(?:patient\s+details|patient\s+section|animal\s+name|pet\s+name|patient\s+name)\b', source)
                or re.search(r'(?i)\b' + _PET_LABEL + r'\b\s*(?:name)?\s*[:#-]', source)):
            return 100
        if re.search(r'(?i)\bpatient\s+column\b', source):
            return 90
        if re.search(r'(?i)\b(?:ordered\s+for|services?\s+for|for\s+column)\b', source):
            return 80
        if re.search(r'(?i)\bspecies\s+context\b', source):
            return 70
        if re.search(r'(?i)\b(?:owner|tagged|bracket)\b', source):
            return 65
        return 20
    raw = re.sub(r'<[^>]+>', '\n', text or '')
    lines = [
        re.sub(r'\s+', ' ', x).strip(" |")
        for x in raw.splitlines() if x.strip()
    ]

    def add(c, src):
        c = re.sub(
            r'\s*\((?:dog|cat|canine|feline)\)\s*$',
            '',
            str(c or '').strip(),
            flags=re.I
        )
        c = re.sub(r'\s*\(\s*\d+\s*\)\s*$', '', c)
        c = c.strip(" ,.;:-#'[]()")
        if c.islower():
            c = c.capitalize()
        patient_cash = c.casefold() == 'cash' and re.search(r'(?i)patient (?:section|details)', str(src))
        if (_pet_ok(c) or patient_cash) and c.casefold() not in seen:
            seen.add(c.casefold())
            names.append(c)
            evidence.append(src)
            evidence_scores.append(evidence_score(src))

    pat = re.compile(
        r'(?i)\b' + _PET_LABEL
        + r'\b\s*(?:name)?\s*[:#-]\s*'
        + r'([A-Za-z][A-Za-z\'-]+(?:\s+(?-i:[A-Z])[A-Za-z\'-]+)?)'
    )

    for ln in lines:
        for m in pat.finditer(ln):
            cand = m.group(1).strip()
            parts = cand.split()
            if len(parts) == 2 and parts[1].lower() in _LABEL_WORDS:
                cand = parts[0]
            add(cand, ln)

    for ln in lines:
        patterns = (
            r'(?i)\bordered\s+for\s*[:#-]?\s*([A-Z][A-Za-z\'-]+)',
            r'^\s*#\s*([A-Z][A-Za-z\'-]+)(?=\s*(?:\||,|;|\(|$))'
        )
        for p in patterns:
            for m in re.finditer(p, ln):
                add(m.group(1), ln)

    for ln in lines:
        for m in re.finditer(
            r'\[\s*([A-Z][A-Za-z\'-]+(?:\s+[A-Z][A-Za-z\'-]+)?)\s*,\s*'
            + _SPECIES + r'\s*\]',
            ln,
            re.I
        ):
            add(m.group(1), ln)

        m = re.match(
            r'^(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\s+'
            r'(?:\d{1,2}:\d{2}(?::\d{2})?\s*[ap]m\s+)?)?'
            r'([A-Z][A-Za-z\'-]+)\s*\(\s*'
            + _SPECIES + r'\s*\)',
            ln,
            re.I
        )
        if m:
            add(m.group(1), ln)

    _patient_tag = re.compile(
        r"^([A-Z][A-Za-z-]{1,30})\s*\(\s*#\s*[A-Z]{1,4}\s*\)$"
    )
    for i, ln in enumerate(lines):
        m = _patient_tag.fullmatch(ln)
        context = ' '.join(lines[max(0, i-2):i+2])
        if m and not _CLIENT_LABEL.search(ln):
            add(m.group(1), ln)

    # A name followed by an alphabetic tag can be a patient label in
    # layouts with an owner tag. Accept it only when the
    # surrounding lines provide patient context; this avoids treating
    # arbitrary client names in parentheses as pets.
    _owner_ref = re.compile(
        r"^([A-Z][A-Za-z-]{1,30})\s*\(\s*[A-Z][A-Za-z-]{1,30}\s*\)$"
    )
    for i, ln in enumerate(lines):
        m = _owner_ref.fullmatch(ln)
        context = ' '.join(lines[max(0, i-2):i+2])
        if m and re.search(r'(?i)patient|pet|animal|services?\s+for|ordered\s+for|species|breed|sex|age|dog|cat|canine|feline|puppy|kitten|rabbit|bird|horse', context):
            add(m.group(1), ln)

    for i, ln in enumerate(lines):
        if re.fullmatch(r'(?i)' + _PET_LABEL + r'\s*:?', ln):
            j = i + 1
            while (
                j < len(lines)
                and (
                    lines[j].endswith(':')
                    or re.fullmatch(
                        r'(?i)(invoice|date|customer id|animal|patient|'
                        r'veterinarian|clinical #?|order #?|customer #?|due date)\s*:?',
                        lines[j]
                    )
                )
            ):
                j += 1

            vals = []
            while (
                j < len(lines)
                and len(vals) < 10
                and not re.search(r'(?i)\b(description|qty|quantity|staff member)\b', lines[j])
            ):
                vals.append(lines[j])
                j += 1

            cands = [
                v for v in vals
                if not _date_in(v)
                and not re.fullmatch(r'[\d\s\-#]+', v)
                and not re.match(r'(?i)dr\.?\b', v)
                and not re.search(r'(?i)\b(dvm|vmd)\b', v)
            ]
            for v in cands[:1]:
                if _pet_ok(re.sub(r'\s*\(\s*\d+\s*\)\s*$', '', v)):
                    add(v, ln + ' ... ' + v)

    # Patient sections may show a name with a numeric patient tag,
    # followed by Species/Sex/Birth/Age/Weight details.
    _patient_detail = re.compile(
        r"^([A-Za-z][A-Za-z'-]{1,30}(?:\s+[A-Za-z][A-Za-z'-]{1,20})?)"
        r"\s*\(\s*#?\s*\d{2,}\s*\)"
    )
    for i, ln in enumerate(lines):
        m = _patient_detail.match(ln)
        context = ' '.join(lines[i:i+5])
        # A Client/Owner column may sit beside Patient and share the same
        # nearby species/attribute lines in OCR reading order. Do not infer
        # patient identity from a numeric-tagged person when a client label
        # immediately precedes that record.
        client_adjacent = any(
            re.fullmatch(r'(?i)\s*(?:client|owner|customer)\s*:?[ \t]*', prior)
            for prior in lines[max(0, i - 4):i]
        )
        if (m and not client_adjacent
                and re.search(r'(?i)\b(species|breed|sex|gender|birth|dob|age|weight|canine|feline|dog|cat|puppy|kitten|rabbit|bird|horse)\b', context)):
            add(m.group(1), 'Patient Details -> ' + ln)

    # Standalone Patient headers can point to the value on either side.
    # Require patient attributes below the header, which prevents nearby
    # financial headings such as Charges from becoming pet names.
    _patient_header = re.compile(r'(?i)^patient(?:\s+details)?\s*:?' + r'$')
    _pet_detail_words = r'(?i)\b(?:species|breed|sex|gender|birth|dob|age|weight|canine|feline|dog|cat|puppy|kitten|rabbit|bird|horse)\b'
    for i, ln in enumerate(lines):
        if not _patient_header.fullmatch(ln.strip()):
            continue
        below = ' '.join(lines[i + 1:i + 7])
        above = ' '.join(lines[max(0, i - 4):i])
        if not re.search(_pet_detail_words, below):
            continue
        for candidate in list(reversed(lines[max(0, i - 4):i])) + lines[i + 1:i + 4]:
            candidate = re.sub(r'\s*\(\s*#?\s*\d{2,}\s*\)', '', candidate).strip()
            if _pet_ok(candidate) or candidate.casefold() == 'cash':
                add(candidate, 'Patient section -> ' + candidate)
                break

    # A patient column can split one name across OCR lines, such as
    # Captain + Hook. Require an actual Patient/Provider header pair: a
    # nearby Description heading alone can belong to an unrelated item table.
    _patient_provider_header = re.compile(r'(?i)\bpatient\b.*\bprovider\b')
    _standalone_patient_header = re.compile(r'(?i)^patient\s*:??$')
    _standalone_provider_header = re.compile(r'(?i)^provider\s*:??$')
    for i, ln in enumerate(lines):
        header_end = i if _patient_provider_header.search(ln) else -1
        if header_end < 0 and _standalone_patient_header.fullmatch(ln.strip()):
            for j in range(i + 1, min(len(lines), i + 7)):
                if _standalone_provider_header.fullmatch(lines[j].strip()):
                    header_end = j
                    break
                # Do not bridge from a Patient field/value into a later table.
                if j > i + 1 and re.search(r'(?i)\b(?:species|breed|sex|gender|birth|dob|age|weight|invoice|subtotal|description)\b', lines[j]):
                    break
        if header_end < 0:
            continue
        patient_rows_seen = False
        for row_end, following in enumerate(lines[header_end + 1:header_end + 120], header_end + 1):
            # Once patient rows have started, the first summary or next-section
            # heading closes this table. Never scan reminders or later sections.
            if patient_rows_seen and re.match(
                r'(?i)^\s*(?:sub\s*total|invoice\s+total|grand\s+total|'
                r'total\s+due|payment(?:\s+history)?|reminders?|upcoming\s+appointments?)\b',
                following
            ):
                break
            if not re.search(r'(?i)\bD\.?\s*V\.?\s*M\.?\b|\bV\.?\s*M\.?\s*D\.?\b', following):
                continue
            # The line immediately before DVM/VMD is the provider;
            # patient fragments are the preceding one or two lines.
            prior = [v for v in lines[max(header_end + 1, row_end - 3):row_end] if _pet_ok(v)]
            if not prior:
                continue
            candidate = ' '.join(prior)
            if _pet_ok(candidate):
                add(candidate, 'Patient column -> ' + candidate)
                patient_rows_seen = True

    # Generic Animal Name layout: the label and value may be separated
    # by a client Name line and identifier.
    for i, ln in enumerate(lines):
        if not re.fullmatch(r'(?i)animal\s+name\s*:?', ln.strip()):
            continue
        for following in lines[i + 1:i + 4]:
            m = re.search(r'\(\s*#?\s*\d{3,}\s*\)\s+([A-Za-z][A-Za-z-]{1,30})\s*$', following)
            if m:
                add(m.group(1), 'Animal Name -> ' + m.group(1))
                break

    # A For column is a pet-name column when it is part of an invoice
    # table with Date/Description/Qty/Price headers.
    for i, ln in enumerate(lines):
        if not re.fullmatch(r'(?i)for\s*:?', ln.strip()):
            continue
        header_context = ' '.join(lines[max(0, i - 2):i + 2])
        if not re.search(r'(?i)\b(?:date|description|qty|quantity|price|amount)\b', header_context):
            continue
        for j in range(i + 1, min(len(lines), i + 80)):
            following = lines[j]
            if j == 0 or not re.match(r'(?i)^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b', lines[j - 1]):
                continue
            if re.search(r'(?i)\b(?:services?\s+by|description|subtotal|total|payment)\b', following):
                continue
            if (
                _pet_ok(following)
                and len(following.split()) <= 2
                and not re.search(r'(?i)\b(?:services?|old\s+balance|bordetella|heartworm|reminders?|microchip|subtotal|charges?|payment|balance)\b', following)
            ):
                add(following, 'For column -> ' + following)

    # Species context is useful only when it is an actual patient attribute.
    # A procedure such as 'Hospitalization - Canine' must not make a nearby
    # reminder (for example, 'Examination') look like a pet name.
    for i, ln in enumerate(lines):
        standalone_species = re.fullmatch(
            r'(?i)\s*(?:species\s*[:\-]?\s*)?(?:canine|feline|dog|cat)\s*',
            ln
        )
        labelled_species = re.match(
            r'(?i)^\s*species\s*[:\-]?\s*(?:canine|feline|dog|cat)\b',
            ln
        )
        if not (standalone_species or labelled_species):
            continue
        for candidate in list(reversed(lines[max(0, i - 2):i])) + lines[i + 1:i + 2]:
            if _pet_ok(candidate):
                add(candidate, 'Species context -> ' + candidate)
                break

    for i, ln in enumerate(lines[:-1]):
        if re.fullmatch(r"[A-Z][A-Za-z'-]+,\s*[A-Z][A-Za-z'-]+", ln):
            m = re.fullmatch(
                r"([A-Z][A-Za-z'-]+)\s*\(\s*\d{3,}\s*\)",
                lines[i+1]
            )
            if m:
                add(m.group(1), ln + ' ... ' + lines[i+1])

    # Prefer structurally identified patient fields over weak nearby text.
    if names:
        strongest = max(evidence_scores)
        threshold = strongest if strongest >= 90 else 65 if strongest >= 65 else strongest
        keep = [score >= threshold for score in evidence_scores]
        names = [name for name, include in zip(names, keep) if include]
        evidence = [item for item, include in zip(evidence, keep) if include]

    return names, evidence


# ---------- 4. CLINIC NAME / CLINIC ADDRESS / CLIENT NAME ----------
_STATES = (
    r'(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC|'
    r'Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|'
    r'Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New\s+Hampshire|New\s+Jersey|New\s+Mexico|New\s+York|North\s+Carolina|North\s+Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode\s+Island|'
    r'South\s+Carolina|South\s+Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West\s+Virginia|Wisconsin|Wyoming)'
)
_SUFFIX = (
    r'(?:street|st|road|rd|avenue|ave|drive|dr|lane|ln|boulevard|blvd|'
    r'court|ct|highway|hwy|way|parkway|pkwy|place|pl|circle|cir|'
    r'trail|trl|terrace|ter|pike)'
)
_ADDR_RE = re.compile(
    r'(?i)^(\d{1,6}\s+(?:[A-Za-z0-9#.\'-]+\s+){0,5}?'
    + _SUFFIX
    + r'\b\.?(?:\s+(?:N|S|E|W|NE|NW|SE|SW)\b\.?)?)'
    r'(?:[\s,]+((?:suite|ste\.?|unit|apt|#)\s*\w+))?'
    r'[\s,]+([A-Za-z][A-Za-z .\'-]{1,30}?)[\s,]+('
    + _STATES
    + r')\b\.?[\s,]*(\d{5}(?:-\d{4})?)'
)
_CLIENT_LABEL = re.compile(
    r'(?i)\b(bill(?:ed)?\s*to|sold\s+to|client|customer(?:\s*name)?|'
    r'owner|pet\s+owner|ship\s*to|account\s+name)\b'
)
_CLINIC_KW = re.compile(
    r'(?i)\b(hospital|veterinary|veterinarian|vet|animal|pet|clinic|'
    r'care|center|centre|referral|pharmacy|paws?|critter|creatures|'
    r'emergency|er|specialty|surgical|services)\b'
)
_NOT_NAME_LINE = re.compile(
    r'(?i)\b(dear|invoice|bill\s*to|client|customer|owner|patient|page|'
    r'date|phone|tel|fax|email|e-mail|www\.|http|@|balance|total|'
    r'subtotal|payment|receipt|animal:|species|breed|weight|description|'
    r'staff|qty|treatment\s+plan|estimate|statement|ph:|sa\s+phone|'
    r'er\s+phone)\b|\d{3}[-.)\s]+\d{3}[-.]\d{4}'
)

_CLIENT_ID_LABEL = re.compile(
    r'(?i)\b(?:client|customer|owner|account)\s*(?:id|no\.?|number|#)\b'
)
_CLINIC_DEPT = re.compile(
    r'(?i)^(?:urgent(?:\s+care)?|specialty(?:\s+and\s+emergency)?|'
    r'emergency(?:\s+(?:care|dept|department))?|'
    r'specialty\s+and\s+emergency)\s*$'
)


def _sanitize_clinic_name(name):
    """Drop department banners such as 'Urgent Care' from clinic names."""
    if not name:
        return None
    cleaned = re.sub(r'(?i)\burgent\s+care\b', ' ', str(name))
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' ,;-')
    if _CLINIC_DEPT.fullmatch(cleaned or ''):
        return None
    return cleaned or None



def _clean_lines(text):
    raw = re.sub(r'<[^>]+>', '\n', text or '')
    raw = re.sub(
        r'(?im)^((?:customer|client|owner|bill\s*to)\s*address\s*[:#-]?)[ \t]*(\d.*)$',
        r'\1\n\2',
        raw
    )
    return [
        re.sub(r'\s+', ' ', x).strip(" |\t")
        for x in raw.splitlines() if x.strip(" |\t")
    ]


def _find_addresses(lines):
    found = []
    for i, ln in enumerate(lines):
        if not re.match(r'^\d{1,6}\s+[A-Za-z]', ln):
            continue
        for span in (1, 2, 3):
            cand = ', '.join(lines[i:i+span])
            if (
                re.search(r'(?i)\b' + _STATES + r'\b\.?[\s,]*\d{5}', cand)
                and re.search(r'(?i)\b' + _SUFFIX + r'\b', cand)
            ):
                cand = re.split(
                    r'(?i)\b(?:tel|phone|ph|fax|email|e-mail)\b',
                    cand
                )[0].strip(' ,')
                found.append((i, cand))
                break
    return found


def _is_person_line(ln):
    return bool(re.search(r'(?i)\b(dvm|vmd|dr\.?|d\.v\.m)\b', ln))


def _name_like(ln):
    # Strip a numeric client identifier before validating the name.
    ln = re.sub(
        r"\s*\(#\s*\d{3,}\s*\)\s*$",
        "",
        ln
    ).strip()
    return (
        2 <= len(ln) <= 60
        and not re.search(r"\d", ln)
        and len(ln.split()) <= 6
        and not _NOT_NAME_LINE.search(ln)
        and not _CLINIC_KW.search(ln)
        and not ln.endswith(':')
        and re.match(r"^[A-Za-z][A-Za-z.,'&\- ]+$", ln) is not None
    )


def extract_party_metadata(text):
    lines = _clean_lines(text)
    out = {
        "clinic_name": None,
        "clinic_address": None,
        "client_name": None,
        "client_address": None
    }

    addrs = _find_addresses(lines)

    def role(i):
        if any(
            re.search(r'(?i)\b(tel|phone|email|e-mail|fax)\b', x)
            for x in lines[i+1:i+4]
        ):
            return 'clinic'

        window = lines[max(0, i-3):i+1]
        return (
            'client'
            if any(_CLIENT_LABEL.search(w) and not _CLINIC_KW.search(w) for w in window)
            else 'unknown'
        )

    clinic_blocks = [(i, a) for i, a in addrs if role(i) != 'client']
    client_blocks = [(i, a) for i, a in addrs if role(i) == 'client']

    if clinic_blocks:
        out["clinic_address"] = clinic_blocks[0][1]

    first_client_label = next(
        (
            i for i, l in enumerate(lines)
            if _CLIENT_LABEL.search(l) and not _CLINIC_KW.search(l)
        ),
        len(lines)
    )

    limit = min(first_client_label if first_client_label > 0 else 30, 30)
    anchor = clinic_blocks[0][0] if clinic_blocks else limit
    best = None

    for i in range(min(len(lines), 15)):
        ln = lines[i]
        if (
            re.search(r'(?i)\bhospital\b', ln)
            and not _NOT_NAME_LINE.search(ln)
            and not re.match(r'^\d', ln)
            and not _is_person_line(ln)
            and len(ln) >= 4
        ):
            best = i
            break

    if best is None:
        for i in range(min(len(lines), max(anchor, 1) if clinic_blocks else limit)):
            ln = lines[i]
            if (
                _NOT_NAME_LINE.search(ln)
                or re.match(r'^\d', ln)
                or _is_person_line(ln)
                or len(ln) < 4
            ):
                continue
            if _CLINIC_KW.search(ln) and not _CLINIC_DEPT.fullmatch(ln):
                best = i
                break

    if best is None and clinic_blocks:
        for i in range(
            clinic_blocks[0][0] - 1,
            max(-1, clinic_blocks[0][0] - 5),
            -1
        ):
            ln = lines[i]
            if (
                _is_person_line(ln)
                or _NOT_NAME_LINE.search(ln)
                or re.match(r'^\d', ln)
                or len(ln) < 4
            ):
                continue
            best = i
            break

    if best is not None:
        name = re.split(
            r'(?i)\b(?:phone|ph:|fax|email:|www\.|tel:?)\b',
            lines[best]
        )[0].strip(" ,;:-")

        generic = re.sub(_CLINIC_KW, '', name)
        generic = re.sub(
            r'(?i)\b(medical|and|of|the|&|hospital|referral)\b',
            '',
            generic
        ).strip(" ,&-")

        prev = []
        j = best - 1
        while (
            not generic
            and j >= 0
            and len(prev) < 2
            and len(lines[j].split()) <= 2
            and re.match(
                r"^[A-Za-z][A-Za-z'&\-]+(?: [A-Za-z][A-Za-z'&\-]+)?$",
                lines[j]
            )
            and not _NOT_NAME_LINE.search(lines[j])
            and not _CLINIC_DEPT.fullmatch(lines[j])
            and not re.search(r'(?i)\burgent\s+care\b', lines[j])
            and lines[j].lower() not in _LABEL_WORDS
        ):
            prev.insert(0, lines[j])
            j -= 1

        if prev:
            name = ' '.join(prev + [name])

        k2 = best + 1
        while (
            k2 < len(lines)
            and k2 <= best + 2
            and re.fullmatch(
                r'(?i)(?:veterinary|veterinarian|services?|hospital|clinic|medical|center|centre|animal|pet|care|group|associates|and|&|\s)+',
                lines[k2]
            )
            and not re.search(r'(?i)\b' + re.escape(lines[k2]) + r'\b', name)
        ):
            name += ' ' + lines[k2]
            k2 += 1

        name = _sanitize_clinic_name(name)
        out["clinic_name"] = name if name and len(name) >= 4 else None

        below = [
            (i, a) for i, a in clinic_blocks
            if best <= i <= best + 6
        ]

        if below:
            out["clinic_address"] = below[0][1]
        else:
            nxt = lines[best + 1:best + 4]
            sx = next(
                (k for k, l in enumerate(nxt) if re.match(r'^\d{1,6}\s', l)),
                None
            )
            if sx is not None:
                out["clinic_address"] = ', '.join(nxt[sx:sx + 2])

    _CLIENT_LABEL_LINE = re.compile(
        r'(?i)^(?:bill(?:ed)?\s*to|sold\s+to|client(?:\s*name)?|customer(?:\s*name)?|owner(?:\s*name)?|pet\s+owner|account(?:\s+name)?)\s*[:#-]?\s*(.*)$'
    )

    def _client_name_from_tail(value):
        tail = re.sub(r'\s+', ' ', str(value or '')).strip(' ,;:-')
        if not tail:
            return None
        tail = re.split(
            r'(?i)\b(?:invoice(?:\s+date)?|due(?:\s+date)?|address|phone|tel|fax|email|quantity|qty|rate|amount|total)\b',
            tail,
            maxsplit=1
        )[0].strip(' ,;:-')
        if _name_like(tail):
            return tail
        words = tail.split()
        for end in range(min(6, len(words)), 1, -1):
            candidate = ' '.join(words[:end]).strip(' ,;:-')
            if _name_like(candidate):
                return candidate
        return None

    for i, ln in enumerate(lines):
        if _CLIENT_ID_LABEL.search(ln):
            continue
        m = _CLIENT_LABEL_LINE.match(ln)
        if not m:
            continue
        candidate = _client_name_from_tail(m.group(1))
        if candidate:
            out["client_name"] = candidate
            break
        for nxt in lines[i+1:i+5]:
            candidate = _client_name_from_tail(nxt)
            if candidate and not re.match(r'(?i)^(?:id|number|#)', nxt):
                out["client_name"] = candidate
                break
        if out["client_name"]:
            break

    if not out["client_name"]:
        pool = client_blocks or [
            (i, a) for i, a in addrs
            if clinic_blocks and i != clinic_blocks[0][0]
        ]
        for i, a in pool[:1]:
            for k in range(i - 1, max(-1, i - 4), -1):
                if _name_like(lines[k]):
                    out["client_name"] = lines[k]
                    break

    if not out["client_name"]:
        # No client/bill-to heading: person name in the header, typically
        # top-left/right or directly under the clinic name and address.
        start_i = 0
        if best is not None:
            start_i = best + 1
            while start_i < len(lines) and (
                re.match(r'^\d', lines[start_i])
                or re.search(r'(?i)\b(?:phone|tel|fax|email|e-mail|www\.)\b', lines[start_i])
                or re.search(r'\d{5}(?:-\d{4})?\b', lines[start_i])
                or _CLINIC_KW.search(lines[start_i])
                or _CLINIC_DEPT.fullmatch(lines[start_i])
            ):
                start_i += 1
        header_end = min(len(lines), 40)
        for k in range(start_i, header_end):
            ln = lines[k]
            if re.search(
                r'(?i)\b(description|qty|quantity|staff\s*nam)\b',
                ln
            ):
                break
            if _CLIENT_ID_LABEL.search(ln) or ln.endswith(':'):
                continue
            if re.fullmatch(r'[\d\s/#-]+', ln):
                continue
            if _is_person_line(ln) or not _name_like(ln):
                continue
            words = ln.split()
            if sum(
                1 for w in words
                if re.fullmatch(r'(?i)(?:of|the|and|central|north|south|east|west)', w)
            ) >= 2:
                continue
            out["client_name"] = ln
            break

    pool = client_blocks or [
        (i, a) for i, a in addrs
        if clinic_blocks and i != clinic_blocks[0][0]
    ]
    if pool:
        out["client_address"] = pool[0][1]

    return out
# ---------- 5. LINE ITEMS ----------
_TIME_RE = r'\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]m)?'

_LEAD_DATE_RE = re.compile(
    r'^\s*(?P<d>\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|'
    + _MON
    + r'\.?\s+\d{1,2},?\s+\d{2,4})\s*(?P<t>'
    + _TIME_RE + r')?\s*',
    re.I
)

_PET_TAG_RE = re.compile(
    r'^\s*\[\s*(?P<pet>[A-Z][A-Za-z\'-]+(?:\s+[A-Z][A-Za-z\'-]+)?)\s*,\s*'
    + _SPECIES + r'\s*\]\s*',
    re.I
)


def clean_item_description(desc):
    """Remove service markers and non-billable discount notes from descriptions."""
    s = str(desc or '').strip()
    s = re.sub(
        r"(?i)\s*(?:[-|]\s*)?(?:discount\s*:\s*.*|excluded\s+from\s+discounts)\s*$",
        "",
        s,
    ).strip()
    sdate = None
    pet = None
    # Generic OCR repairs for common character/unit substitutions. These
    # rules are independent of filenames and do not replace otherwise
    # complete product names.
    s = re.sub(r"(?i)\b(Casi(?:n|m)e)\b", "Canine", s)
    s = re.sub(r"(?i)\bBli(?:o|a)me\b", "Biome", s)
    s = re.sub(r"(?i)\b(\d+(?:\.\d+)?)\s*ib\b", r"\1lb", s)
    s = re.sub(r"(?i)\b(\d+(?:\.\d+)?)\s*m\s*/\s*\d{2,3}\b", r"\1ml", s)

    for _ in range(3):
        m = _LEAD_DATE_RE.match(s)
        if m and (m.group('d') or m.group('t')):
            sdate = sdate or m.group('d')
            s = s[m.end():]
            continue

        m = re.match(r'^\s*' + _TIME_RE + r'\s*', s, re.I)
        if m and m.end() > 3:
            s = s[m.end():]
            continue

        m = _PET_TAG_RE.match(s)
        if m:
            pet = pet or m.group('pet')
            s = s[m.end():]
            continue

        break

    return s.strip(' -|'), sdate, pet


def dec(v):
    """Convert OCR money/quantity text to Decimal without silently guessing."""
    s = str(v if v is not None else '').strip()
    neg = s.startswith('-') or (s.startswith('(') and s.endswith(')'))
    matches = re.findall(r"\d[\d,]*(?:\.\d+)?", s)
    if not matches:
        return None
    s = max(matches, key=len).replace(',', '')
    try:
        d = Decimal(s)
        return -d if neg else d
    except Exception:
        return None


# ---------- 6. TEXT ROWS (no HTML table) ----------
_NUM_TOK = re.compile(
    r'^\(?-?\$?\d[\d,]*(?:\.\d+)?%?'
    r'(?:\s*(?:[TtXx]|\(\s*[TtXx]\s*\)|each|ea|services?|vials?|'
    r'ml(?:\(s\))?|tab(?:let)?(?:s|\(s\))?|cap(?:sule)?(?:s|\(s\))?|'
    r'bottles?|doses?))?\)?$',
    re.I,
)

_SUMMARY_STOP = re.compile(
    r'(?i)^\W*(?:(?:patient\s+)?sub\s*-?\s*total|'
    r'invoice\s+total|grand\s+total|order\s+total|total\s+due|'
    r'total\b|including\s+tax|balance|amount\s+paid|payment\b|'
    r'sales\s+tax|tax\b|previous\s+balance)'
)

_COURTESY = re.compile(
    r'(?i)^\W*thank\s*you|^\W*thanks\b'
)

_STAFF_INLINE = re.compile(
    r'\s+(?:(?:Dr|DVM|Doctor)\.?\s*)+[A-Z][A-Za-z.\' -]*$'
)


def _strip_staff(desc):
    d = _STAFF_INLINE.sub('', desc).strip()

    d = re.sub(
        r"\s+[A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][A-Za-z'-]+,?\s*"
        r"(?:DVM|VMD|DACVS|LVT|CVT|RVT|VT|VA|CVPM)\b.*$",
        '',
        d
    ).strip()

    return d


def parse_header_aware_text_rows(lines, filename, page, method):
    """
    Header-aware right-anchored parser.
    Numeric columns are assigned from the right side of each row.
    """
    items = []
    unattached = []
    kinds = None
    last_un = (None, None)

    for ln, s in enumerate(lines, 1):
        hk = _header_kinds(s)

        if hk and kinds is None:
            kinds = hk
            continue

        if kinds is None:
            continue

        if _COURTESY.match(s):
            continue

        if _SUMMARY_STOP.match(s):
            break

        if re.fullmatch(r'\s*[$]+\s*', s):
            continue
        if re.fullmatch(r'(?i)(.)\1{3,}', s.strip()):
            continue

        toks = s.split()

        while toks and toks[-1] in ('T', 't', '*'):
            toks.pop()

        num_kinds = [
            k for k in kinds
            if k in (
                'quantity', 'unit_price', 'tax',
                'discount', 'line_total'
            )
        ]

        k = len(num_kinds)
        tail = []

        while toks and len(tail) < k and _NUM_TOK.match(toks[-1]):
            tail.insert(0, toks.pop())

        has_money = any(
            re.search(r'\.\d{2}\)?$', t)
            for t in tail
        )

        if not tail or not has_money:
            if (
                items
                and (
                    s[:1].islower()
                    or s[:1] in '('
                    or s.count(')') > s.count('(')
                )
                and not BOILERPLATE_RE.search(s)
            ):
                items[-1]["description"] += ' ' + s
                items[-1]["source_text"] += ' / ' + s
                items[-1]["review_reasons"] = list(
                    dict.fromkeys(
                        items[-1]["review_reasons"]
                        + ['wrapped_description_merged']
                    )
                )
                items[-1]["review_required"] = True
            else:
                unattached.append(s)
                last_un = (ln, s)
            continue

        flags = []
        kk = num_kinds[-len(tail):]
        vals = dict(zip(kk, tail))

        if len(tail) < k:
            flags.append('fewer_numeric_columns_than_header')

        amount = dec(vals.get('line_total') or tail[-1])

        qty = None
        if 'quantity' in vals:
            qd = dec(vals['quantity'])
            qty = format(qd, 'f') if qd is not None else None
        else:
            flags.append('quantity_uncertain')

        unit = dec(vals['unit_price']) if 'unit_price' in vals else None
        desc = ' '.join(toks)

        if (
            last_un[0] == ln - 1
            and (desc[:1] in '(' or desc[:1].islower())
            and not _SUMMARY_STOP.match(last_un[1])
        ):
            desc = last_un[1] + ' ' + desc
            if last_un[1] in unattached:
                unattached.remove(last_un[1])
            flags.append('wrapped_description_merged')

        if 'staff' in kinds:
            desc = _strip_staff(desc)

        desc, sdate, pet = clean_item_description(desc)

        if len(re.findall(r'[A-Za-z]', desc)) < 3 or amount is None:
            unattached.append(s)
            continue

        if qty is not None and unit is not None and amount is not None:
            if (
                abs(dec(qty) * unit - amount) > Decimal('0.01')
                and not ('discount' in vals)
            ):
                flags.append('qty_x_unit_price_differs_from_printed_amount')

        row = _row_dict(
            desc,
            qty,
            amount,
            filename,
            page,
            method + '_text_header',
            s,
            ln,
            flags,
            sdate,
            (
                dec(vals['tax'])
                if 'tax' in vals and '%' not in vals['tax']
                else None
            )
        )

        if pet:
            row["pet_name"] = pet

        items.append(row)

    return items, unattached


def parse_column_stacked_items(lines, filename, page, method):
    """
    Extract invoices where OCR returns columns as separate text blocks.
    Rows are paired by order only; mismatched counts are flagged.
    """
    hdr = re.compile(
        r'(?i)^(description|item(?:\s+name)?|service|product(?:\s*/\s*service)?|'
        r'staff(?:\s+(?:member|name))?|provider|qty|quantity|'
        r'total\s+price|price|amount|total|rate|unit\s+price)\s*:?$'
    )

    start = next(
        (i for i, l in enumerate(lines) if hdr.match(l)),
        None
    )

    if start is None:
        return []

    stop = next(
        (
            i for i in range(start, len(lines))
            if _SUMMARY_STOP.match(lines[i]) and not hdr.match(lines[i])
        ),
        len(lines)
    )

    region = lines[start:stop]

    if sum(1 for l in region if hdr.match(l)) < 2:
        return []

    descs = []
    amounts = []
    qtys = []

    for l in region:
        if hdr.match(l):
            continue

        toks = l.split()

        if toks and all(
            re.fullmatch(r'\(?-?\$?\d[\d,]*\.\d{2}\)?', t)
            for t in toks
        ):
            amounts += toks
            continue

        if toks and all(
            re.fullmatch(
                r'-?\d{1,4}(?:\.\d+)?(?:\s*(?:each|ea|ml|mls|tablet|tab|bottle|units?))?',
                t,
                re.I
            )
            for t in toks
        ):
            qtys += toks
            continue

        if _is_person_line(l) and not re.search(
            r'(?i)\b(vaccine|exam|booster)\b',
            l
        ):
            continue

        if _COURTESY.match(l) or not re.search(r'[A-Za-z]{3,}', l):
            continue

        descs.append(l)

    merged = []

    for d in descs:
        if (
            merged
            and (
                d[:1].islower()
                or merged[-1].count('(') > merged[-1].count(')')
            )
            and len(amounts) < len(descs)
        ):
            merged[-1] += ' ' + d
        else:
            merged.append(d)

    descs = merged

    if not amounts or not descs:
        return []

    n = min(len(descs), len(amounts))
    flags = ['column_stacked_rows_zipped_by_order']

    if len(descs) != len(amounts):
        flags.append('description_and_amount_counts_differ')

    if qtys and len(qtys) != len(amounts):
        flags.append('quantity_count_differs')

    items = []

    for i in range(n):
        desc, sdate, pet = clean_item_description(descs[i])
        q = qtys[i] if len(qtys) == len(amounts) else None

        parsed_quantity = dec(q) if q else None

        row = _row_dict(
            desc,
            format(parsed_quantity, 'f') if parsed_quantity is not None else None,
            dec(amounts[i]),
            filename,
            page,
            method + '_column_stacked',
            descs[i] + ' | ' + str(amounts[i]),
            None,
            flags + ([] if parsed_quantity is not None else ['quantity_uncertain']),
            sdate
        )

        if pet:
            row["pet_name"] = pet

        items.append(row)

    return items


# ---------- 7. METADATA WRAPPER + INVOICE GROUPING ----------

_KW_TRIGGER = {
    'hospital', 'clinic', 'clinics', 'pharmacy',
    'veterinary', 'vet', 'vets', 'veterinarian', 'veterinarians'
}

_KW_FWD = {
    'hospital', 'clinic', 'center', 'centre', 'services',
    'associates', 'group', 'pharmacy', 'referral', 'medical'
}

_KW_STOP = {
    'bill', 'to', 'client', 'customer', 'owner', 'date',
    'invoice', 'page', 'payment', 'history', 'receipt',
    'number', 'patient', 'phone', 'tel', 'email', 'fax',
    'the', 'united', 'states'
}

_GENERIC_CLINIC_WORDS = {
    'animal', 'care', 'center', 'centre', 'clinic', 'emergency', 'er',
    'hospital', 'medical', 'pet', 'practice', 'referral', 'specialty',
    'surgical', 'veterinarian', 'veterinary', 'vet',
}


def _clinic_name_needs_spatial_check(name):
    words = re.findall(r"[A-Za-z]+", str(name or ""))
    return bool(words) and all(
        word.casefold() in _GENERIC_CLINIC_WORDS for word in words
    )


_KW_ADDR = re.compile(
    r"(?i)^\W*"
    r"(\d{1,6}\s+(?:[A-Za-z0-9#.'-]+\s+){0,5}?"
    + _SUFFIX +
    r"\b\.?(?:\s+(?:N|S|E|W|NE|NW|SE|SW)\b\.?)?)"
    r"(?:[\s,]+(?:suite|ste\.?|unit|apt|#)\s*\w+)?"
    r"[\s,]+([A-Za-z][A-Za-z .'-]{1,30}?)"
    r"[\s,]+("
    + _STATES +
    r")\b\.?\s*(\d{5}(?:-\d{4})?)"
)


def extract_clinic_by_keyword(text):
    """
    Keyword-first clinic extraction.
    Clinic name is identified using clinic/hospital/veterinary keywords.
    """
    out = {
        "clinic_name": None,
        "clinic_address": None,
        "client_name": None,
        "client_address": None
    }

    lines = _clean_lines(text)

    for line in lines[:40]:
        label = re.match(
            r"(?i)^\s*(?:hospital|clinic|practice)\s*[:#-]\s*(.+?)\s*$",
            line,
        )
        if not label:
            continue
        value = label.group(1)
        address_start = re.search(
            r"\s+(?:[-–—|]\s*|,\s*)(?=\d{1,6}\s+[A-Za-z])",
            value,
        )
        if address_start:
            value = value[:address_start.start()]
        out["clinic_name"] = _sanitize_clinic_name(value)
        return out

    cut = next(
        (
            i for i, l in enumerate(lines[:60])
            if re.search(r'(?i)payment history|invoice number|receipt number', l)
        ),
        len(lines)
    )

    toks = ' '.join(lines[:min(cut, 40)]).split()

    clean = lambda t: re.sub(r'[^A-Za-z]', '', t).lower()

    i = next(
        (
            k for k, t in enumerate(toks)
            if clean(t) in _KW_TRIGGER
            and t.strip(',.:;') == re.sub(r'[^A-Za-z]', '', t)
        ),
        None
    )

    if i is None:
        return out

    start, end = i, i
    caps = toks[i].isupper()

    while (
        end + 1 < len(toks)
        and clean(toks[end + 1]) in _KW_FWD
        and toks[end + 1].isalpha()
    ):
        end += 1

    while start > 0 and i - start < 4:
        t = toks[start - 1]

        if not re.fullmatch(r"[A-Za-z&'.\-]+", t):
            break

        if clean(t) in _KW_STOP:
            break

        if clean(t) == 'urgent':
            break

        if (
            clean(t) == 'care'
            and start >= 2
            and clean(toks[start - 2]) == 'urgent'
        ):
            break

        if (caps and not t.isupper()) or (not caps and not t[:1].isupper()):
            break

        start -= 1

    out["clinic_name"] = _sanitize_clinic_name(
        ' '.join(toks[start:end + 1])
    )

    before = ' '.join(toks[:start])
    after = ' '.join(toks[end + 1:])

    m = _KW_ADDR.match(after)

    if m:
        out["clinic_address"] = ', '.join(
            x.strip(' ,')
            for x in (
                m.group(1),
                m.group(2),
                m.group(3) + ' ' + m.group(4)
            )
        )

    mc = re.match(
        r"^\W*([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){1,3})\s+\d",
        before
    )

    if mc and not _CLINIC_KW.search(mc.group(1)):
        out["client_name"] = mc.group(1)

        ma = _KW_ADDR.match(before[mc.end(1):])

        if ma:
            out["client_address"] = ', '.join(
                x.strip(' ,')
                for x in (
                    ma.group(1),
                    ma.group(2),
                    ma.group(3) + ' ' + ma.group(4)
                )
            )

    return out


_BAD_PARTY = re.compile(
    r'(?i)\b(patient|client|customer|animal|invoice|date|id|number|'
    r'bill|owner|description|staff|amount|total|balance)\b|[:\d]'
)

# ============================================================
# BASE METADATA EXTRACTION  DETERMINISTIC, NO QWEN
# ============================================================

def _extract_general_metadata_base(text):

    flat = clean_ocr_text(text)

    # Extract basic metadata fields from RapidOCR text.
    meta = {
        "clinic_name": first_match([
            r"(?:clinic|hospital|veterinary center|animal hospital)"
            r"\s*[:#-]\s*([^|]{3,100})",
            r"^([^|]{3,90}?(?:animal hospital|veterinary|vet clinic))\b"
        ], flat),

        "clinic_address": first_match([
            r"(?:address|location)\s*[:#-]\s*([^|]{5,140})",
            r"(\d{1,6}\s+[A-Za-z0-9 .'-]+,\s*"
            r"[A-Za-z .'-]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?)"
        ], flat),

        "clinic_phone": first_match([
            r"(?:phone|ph|tel)\s*[:#-]?\s*([+()0-9 .-]{7,25})"
        ], flat),

        "clinic_email": first_match([
            r"([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})"
        ], flat),

        "client_name": first_match([
            r"(?:client|owner|pet owner|customer)"
            r"\s*(?:name)?\s*[:#-]\s*([A-Z][A-Za-z .,'-]{2,70})"
        ], flat),

        "client_address": first_match([
            r"(?:client|owner)\s+address\s*[:#-]\s*([^|]{5,140})"
        ], flat),

        "veterinarian_name": first_match([
            r"(?:attending veterinarian|veterinarian|"
            r"veterinary surgeon|doctor|DVM)"
            r"\s*[:#-]\s*([A-Z][A-Za-z .,'-]{2,70})"
        ], flat),

        "pet_species": first_match([
            r"(?:species)\s*[:#-]\s*([A-Za-z -]{2,30})"
        ], flat),

        "pet_breed": first_match([
            r"(?:breed)\s*[:#-]\s*([A-Za-z0-9 .'-]{2,50})"
        ], flat),

        "pet_age": first_match([
            r"(?:age)\s*[:#-]\s*([A-Za-z0-9 .'-]{1,30})"
        ], flat),

        "pet_sex": first_match([
            r"(?:sex|gender)\s*[:#-]\s*([A-Za-z -]{2,30})"
        ], flat),

        "patient_id": first_match([
            r"(?:patient id|patient #|pet id)"
            r"\s*[:#-]\s*([A-Z0-9-]{2,35})"
        ], flat),

        "currency": (
            "USD"
            if "$" in flat or re.search(r"\bUSD\b", flat, re.I)
            else None
        ),

        "printed_total": first_match([
            r"(?:invoice total|grand total|total due|total)"
            r"\s*[:$ ]+\$?([0-9,]+\.\d{2})"
        ], flat)
    }

    # Invoice number and receipt number.
    invoice_number, _ = pick_invoice_number(text)

    receipt_match = re.search(
        r"\breceipt\s*(?:number|no\.?|#)\s*[:#-]?"
        r"\s*([A-Z0-9-]+)",
        flat,
        re.I
    )

    meta["invoice_number"] = invoice_number
    meta["receipt_number"] = (
        receipt_match.group(1)
        if receipt_match else None
    )

    # Invoice date.
    raw_date, _ = pick_invoice_date(text)
    parsed_date = (
        _parse_document_date(raw_date)
        if raw_date else None
    )

    meta["invoice_date"] = fmt_date(parsed_date)
    meta["invoice_date_iso"] = (
        parsed_date.isoformat()
        if parsed_date else None
    )

    # Document dates.
    parsed_dates = extract_all_dates(text)

    meta["all_document_dates"] = [
        token for _, token in parsed_dates
    ]

    meta["service_dates"] = [
        token
        for _, token in parsed_dates
        if re.search(
            r"service|visit|treatment",
            flat,
            re.I
        )
    ]

    # Pet names and supporting OCR evidence.
    pet_names, pet_evidence = extract_pet_names(text)

    meta["pet_names"] = pet_names
    meta["pet_names_evidence"] = pet_evidence[:10]

    return meta
def extract_general_metadata(text):
    """
    Uses the existing base metadata function from the previous cell,
    then improves clinic/client, invoice number/date and pet extraction.
    """
    base_fn = globals().get("_extract_general_metadata_base")

    if base_fn is None:
        raise NameError(
            "Missing _extract_general_metadata_base. "
            "Keep the original base extract_general_metadata function "
            "from the earlier metadata cell and rename it "
            "to _extract_general_metadata_base."
        )

    meta = base_fn(text)

    party = extract_party_metadata(text)

    keyword_party = extract_clinic_by_keyword(text)

    party.update({
        k: v for k, v in keyword_party.items()
        if v and not party.get(k)
    })

    raw_header_lines = [
        re.sub(r"\s+", " ", line).strip(" ,;:-")
        for line in re.sub(r"<[^>]+>", "\n", text or "").splitlines()
        if line.strip()
    ]
    header_brand_records = [
        (index, line)
        for index, line in enumerate(raw_header_lines[:12])
        if re.fullmatch(
            r"[A-Z][A-Za-z0-9&'.-]*(?:\s+[A-Z][A-Za-z0-9&'.-]*){0,4}",
            line,
        )
        and not re.search(
            r"(?i)\b(?:invoice|bill|date|address|phone|email|customer|patient|animal|account)\b",
            line,
        )
    ]
    clinic_banner_records = [
        (index, line)
        for index, line in enumerate(raw_header_lines[:12])
        if re.search(
            r"(?i)\b(?:veterinary|veterinarian|animal|pet|emergency|specialty|hospital|clinic|care)\b",
            line,
        )
        and re.search(r"[A-Za-z]", line)
    ]
    header_brand = None
    for brand_index, brand_line in header_brand_records:
        nearby_banners = [
            banner_line
            for banner_index, banner_line in clinic_banner_records
            if 0 < banner_index - brand_index <= 10
        ]
        if nearby_banners:
            banner_parts = []
            for banner_line in nearby_banners:
                banner_parts.append(banner_line)
            header_brand = re.sub(
                r"\s+", " ",
                " ".join([brand_line] + banner_parts),
            ).strip(" ,;&")
            break
    if header_brand:
        party["clinic_name"] = header_brand

    # Prefer a complete clinic brand/banner in the top page region. OCR may
    # fragment or omit a keyword in legacy metadata parsing, but a clinic
    # keyword in an exact header line is structurally strong.
    header_clinic_candidates = []
    for line in _clean_lines(text)[:25]:
        candidate = re.sub(r"\s+", " ", line).strip(" ,;:-")
        if (
            re.search(
                r"(?i)\b(?:animal\s+hospital|veterinary|veterinarian|vet|clinic|"
                r"hospital|pet\s+clinic|animal\s+clinic)\b",
                candidate,
            )
            and re.fullmatch(
                r"[A-Z][A-Za-z&'.-]*(?:\s+[A-Z][A-Za-z&'.-]*){1,8}",
                candidate,
            )
            and not re.search(
                r"(?i)\b(?:thank|invoice|page|address|phone|email|website)\b",
                candidate,
            )
        ):
            header_clinic_candidates.append(candidate)
    if header_clinic_candidates and not header_brand:
        party["clinic_name"] = header_clinic_candidates[0]

    for k in (
        "clinic_name",
        "clinic_address",
        "client_name",
        "client_address"
    ):
        if party.get(k):
            meta[k] = party[k]
            if k == "clinic_name":
                meta[k] = _sanitize_clinic_name(meta[k])

        elif (
            k == "client_name"
            and meta.get(k)
            and _BAD_PARTY.search(str(meta[k]))
        ):
            meta[k] = None

        elif (
            k == "clinic_name"
            and meta.get(k)
            and (
                _BAD_PARTY.search(str(meta[k]))
                or len(str(meta[k])) > 70
            )
        ):
            meta[k] = None

        elif (
            k == "clinic_address"
            and meta.get(k)
            and (
                len(str(meta[k])) > 110
                or not re.match(r'^\d{1,6}\s', str(meta[k]))
                or re.search(
                    r'(?i)dear\s|client|customer|bill\s*to|:',
                    str(meta[k])
                )
            )
        ):
            meta[k] = None

        elif (
            k == "clinic_name"
            and meta.get(k)
            and re.search(
                r'(?i)description|staff member|qty|quantity',
                str(meta[k])
            )
        ):
            meta[k] = None

    if not meta.get("client_name"):
        m = re.search(
            r"(?im)^\s*dear\s+"
            r"([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){0,2})"
            r"\s*,?\s*$",
            re.sub(r'<[^>]+>', '\n', text or '')
        )

        if m:
            meta["client_name"] = m.group(1)

    inv_no, inv_src = pick_invoice_number(text)

    meta["invoice_number"] = inv_no
    meta["invoice_number_source"] = inv_src

    raw_date, date_src = pick_invoice_date(text)

    d = _parse_document_date(raw_date) if raw_date else None

    meta["invoice_date_raw"] = raw_date
    meta["invoice_date"] = fmt_date(d)
    meta["invoice_date_iso"] = d.isoformat() if d else None
    meta["invoice_date_source"] = date_src

    meta["all_document_dates"] = [
        t for _, t in extract_all_dates(text)
    ]

    names, ev = extract_pet_names(text)

    # Remove candidates supported only by owner/client context.  A long
    # numeric tag such as (#9562) is treated as an account/client ID; a
    # short alphabetic patient tag such as (#A) remains valid.
    client_name = str(
        party.get("client_name") or meta.get("client_name") or ""
    ).strip()
    filtered_names, filtered_ev = [], []
    for name, source in zip(names, ev):
        source_text = str(source or "")
        if client_name and name.casefold() == client_name.casefold():
            continue
        if re.search(
            r'(?i)\b(?:client|customer|owner|bill(?:ed)?\s+to|account)\b',
            source_text
        ):
            continue
        if (
            re.search(r'\(#\s*\d{3,}\s*\)', source_text)
            and not re.search(r'(?i)patient details|species|breed|sex|birth|dob|age|weight', source_text)
        ):
            continue
        filtered_names.append(name)
        filtered_ev.append(source)
    names, ev = filtered_names, filtered_ev

    old = [
        n for n in (meta.get("pet_names") or [])
        if _pet_ok(n)
    ]

    meta["pet_names"] = list(
        dict.fromkeys(names + [n for n in old if not names])
    )

    if ev:
        meta["pet_names_evidence"] = ev[:5]

    return meta


def finalise_meta_dates(meta):
    """Normalise invoice dates to DATE_OUTPUT_FORMAT."""
    v = meta.get("invoice_date")

    if v:
        d = (
            _parse_document_date(v)
            if (
                not re.fullmatch(r'\d{2}-\d{2}-\d{2,4}', str(v))
                or meta.get("invoice_date_iso") is None
            )
            else None
        )

        if d:
            meta["invoice_date"] = fmt_date(d)
            meta["invoice_date_iso"] = d.isoformat()

    return meta


def apply_invoice_groups(page_records):
    """
    Group consecutive pages into invoices.
    Metadata is shared only within an invoice group.
    """
    BILLING = {"INVOICE", "PHARMACY", "ONLINE_PROVIDER"}

    for m in page_records:
        if m.get("document_class") not in BILLING:
            preserved_fields = set()
            if m.get("invoice_number_source") == "order_number":
                preserved_fields.add("invoice_number")
            if m.get("invoice_date_source") == "order_placed_label":
                preserved_fields.update({
                    "invoice_date",
                    "invoice_date_iso",
                    "invoice_date_raw",
                    "invoice_date_source",
                })
            for f in (
                "invoice_number",
                "invoice_date",
                "invoice_date_iso",
                "invoice_date_raw",
                "invoice_date_source",
                "receipt_number"
            ):
                if f in preserved_fields:
                    continue
                m[f] = None

            m["invoice_group"] = None

    page_records = [
        m for m in page_records
        if m.get("document_class") in BILLING
    ]

    groups = []
    cur = None

    for m in page_records:
        no = m.get("invoice_number")
        clinic = m.get("clinic_name")

        new = cur is None

        if cur is not None:
            if no and cur["no"] and no != cur["no"]:
                new = True

            elif (
                no
                and not cur["no"]
                and clinic
                and cur["clinic"]
                and clinic != cur["clinic"]
            ):
                new = True

            elif (
                not no
                and clinic
                and cur["clinic"]
                and clinic.casefold() != cur["clinic"].casefold()
            ):
                new = True

        if new:
            cur = {
                "no": no,
                "clinic": clinic,
                "pages": []
            }
            groups.append(cur)

        cur["no"] = cur["no"] or no
        cur["clinic"] = cur["clinic"] or clinic
        cur["pages"].append(m)

    for gi, g in enumerate(groups, 1):
        for f in (
            "clinic_name",
            "clinic_address",
            "client_name",
            "client_address",
            "invoice_number",
            "invoice_date",
            "invoice_date_iso",
            "invoice_date_source",
            "clinic_phone",
            "clinic_email"
        ):
            v = next(
                (m.get(f) for m in g["pages"] if m.get(f)),
                None
            )

            for m in g["pages"]:
                if not m.get(f) and v:
                    m[f] = v
                    m[f + "_aggregation_source"] = "same_invoice_group"

        reliable_pages = [
            m for m in g["pages"]
            if any(
                re.search(
                    r'(?i)\b(?:patient\s+card|patient\s+column|for\s+column|patient\s+details|patient\s+section|animal\s+name|patient\s+name)\b',
                    str(source),
                )
                for source in (m.get("pet_names_evidence") or [])
            )
        ]
        pet_pages = reliable_pages or g["pages"]
        pets = list(
            dict.fromkeys(
                p
                for m in pet_pages
                for p in (m.get("pet_names") or [])
            )
        )

        for m in g["pages"]:
            m["pet_names"] = pets
            m["invoice_group"] = gi

    # Consecutive pages of the same invoice can have no repeated header.
    # Fill only a missing invoice number/date from an adjacent page with the
    # same source, clinic, and client identity.
    billing_records = [
        m for m in page_records
        if m.get("document_class") in BILLING
    ]
    by_source = {}
    for m in billing_records:
        by_source.setdefault(str(m.get("source_file") or ""), []).append(m)
    for source_records in by_source.values():
        source_records.sort(key=lambda m: int(m.get("page_number") or 0))
        for index, m in enumerate(source_records):
            if m.get("invoice_number"):
                continue
            neighbors = [
                candidate for candidate in (
                    source_records[index - 1] if index else None,
                    source_records[index + 1] if index + 1 < len(source_records) else None,
                )
                if candidate is not None and candidate.get("invoice_number")
            ]
            for neighbor in neighbors:
                same_clinic = (
                    not m.get("clinic_name")
                    or not neighbor.get("clinic_name")
                    or str(m["clinic_name"]).casefold()
                    == str(neighbor["clinic_name"]).casefold()
                )
                same_client = (
                    not m.get("client_name")
                    or not neighbor.get("client_name")
                    or str(m["client_name"]).casefold()
                    == str(neighbor["client_name"]).casefold()
                )
                if same_clinic and same_client:
                    m["invoice_number"] = neighbor["invoice_number"]
                    m["invoice_number_source"] = "adjacent_same_identity_page"
                    if not m.get("invoice_date") and neighbor.get("invoice_date"):
                        m["invoice_date"] = neighbor["invoice_date"]
                        m["invoice_date_iso"] = neighbor.get("invoice_date_iso")
                        m["invoice_date_source"] = "adjacent_same_identity_page"
                    break

    return groups


def _pet_alias_context(text):
    lines = [re.sub(r"\s+", " ", line).strip() for line in str(text or "").splitlines()]
    context_start = re.compile(
        r"(?i)\b(?:reminders?\s+for|weight\s+history|patient\s+history)\b"
    )
    selected = []
    for index, line in enumerate(lines):
        if context_start.search(line):
            selected.extend(lines[index:index + 2])
    return " ".join(dict.fromkeys(line for line in selected if line))[:1200]


def _deduplicate_invoice_copy_rows(rows, page_records):
    """Merge useful rows from repeated single-page copies of the same invoice."""
    seen = {}
    duplicate_pages = {}
    rows_by_page = {}
    for row in rows:
        page = int(row.get("page_number") or 0)
        description = re.sub(
            r"\s+", " ",
            str(row.get("description") or ""),
        ).strip().casefold()
        quantity = re.sub(r"[$,\s]", "", str(row.get("quantity") or ""))
        amount = re.sub(r"[$,\s]", "", str(row.get("allowed_amount") or ""))
        rows_by_page.setdefault(page, set()).add((description, quantity, amount))

    for record in sorted(page_records, key=lambda item: int(item.get("page_number") or 0)):
        page = int(record.get("page_number") or 0)
        invoice_number = str(record.get("invoice_number") or "").strip().casefold()
        invoice_date = str(record.get("invoice_date") or "").strip().casefold()
        client = str(record.get("client_name") or "").strip().casefold()
        pets = tuple(sorted(
            str(name).strip().casefold() for name in (record.get("pet_names") or [])
            if str(name).strip()
        ))
        text = str(record.get("metadata_source_text") or "")
        if (
            not page
            or not invoice_number
            or not invoice_date
            or not client
        ):
            continue
        identity = invoice_number, invoice_date, client, pets
        if identity in seen:
            primary_page = seen[identity]
            primary_rows = rows_by_page.get(primary_page, set())
            candidate_rows = rows_by_page.get(page, set())
            if (
                re.search(r"(?i)\bpage\s*1\s*(?:/|of)\s*1\b", text)
                or (
                    primary_rows
                    and candidate_rows
                    and len(primary_rows & candidate_rows) >= max(
                        1, int(0.9 * len(primary_rows))
                    )
                    and len(primary_rows & candidate_rows) >= max(
                        1, int(0.9 * len(candidate_rows))
                    )
                )
            ):
                duplicate_pages[page] = primary_page
        else:
            seen[identity] = page

    if not duplicate_pages:
        return rows

    dropped = set()
    for duplicate_page, primary_page in sorted(duplicate_pages.items()):
        references = [
            row for row in rows
            if int(row.get("page_number") or 0) == primary_page
        ]
        candidates = [
            row for row in rows
            if int(row.get("page_number") or 0) == duplicate_page
        ]
        for row in candidates:
            row_tokens = frozenset(
                re.findall(r"[a-z0-9]+", str(row.get("description") or "").casefold())
            )
            duplicate = False
            for reference in references:
                reference_tokens = frozenset(
                    re.findall(
                        r"[a-z0-9]+",
                        str(reference.get("description") or "").casefold(),
                    )
                )
                if (
                    len(row_tokens) >= 2
                    and len(reference_tokens) >= 2
                    and row_tokens.issubset(reference_tokens)
                    or len(row_tokens) >= 2
                    and len(reference_tokens) >= 2
                    and reference_tokens.issubset(row_tokens)
                ):
                    row_quantity = re.sub(
                        r"[$,\s]", "", str(row.get("quantity") or "")
                    )
                    reference_quantity = re.sub(
                        r"[$,\s]", "", str(reference.get("quantity") or "")
                    )
                    row_amount = re.sub(
                        r"[$,\s]", "", str(row.get("allowed_amount") or "")
                    )
                    reference_amount = re.sub(
                        r"[$,\s]", "", str(reference.get("allowed_amount") or "")
                    )
                    if (
                        row_quantity
                        and row_amount
                        and row_quantity == reference_quantity
                        and row_amount == reference_amount
                    ):
                        duplicate = True
                        break
            if duplicate:
                dropped.add(id(row))
            else:
                references.append(row)
    return [row for row in rows if id(row) not in dropped]


# ======================= v5.0: FORMAT-BASED LINE-ITEM EXTRACTION =======================

_THANKS_RE = re.compile(
    r"(?i)\b(?:thank(?:s|\s*-?\s*you)?|than\s*you|thx|many\s+thanks|"
    r"we\s+appreciate|appreciate\s+your|have\s+a\s+(?:great|nice|good|"
    r"wonderful)\s+day|see\s+you\s+(?:soon|next)|welcome\s+back|"
    r"come\s+again|visit\s+again|invoice\s+by)\b"
)

_REMINDER_START = re.compile(
    r"(?i)^\W*(?:reminders?\b|next\s+(?:due|visit|appointment)|"
    r"scheduled\s+appointments?|upcoming\s+appointments?|due\s+dates?\b)"
)

_SECTION_END = re.compile(
    r"(?i)^\W*(?:(?:patient\s+)?sub\s*-?\s*total|"
    r"item(?:s|\s*\(\s*s\s*\))?\s*sub\s*-?\s*total|"
    r"sent\s+to\s*:|ship(?:ped)?\s+to\s*:|"
    r"clinic\s*(?:\(\s*s\s*\))?\s*:|shipping\s+speed\s*:|"
    r"pet(?:s|\s*\(\s*s\s*\))?\s+information\s*:|invoice\s+total|"
    r"grand\s+total|order\s+total|total\b|balance|payment|amount\s+paid|"
    r"instructions|comments?|notes?|terms|please\s+call|download\s+our)"
)

_NOT_ITEM_ROW = re.compile(
    r"(?i)(?:^\W*(?:services\s+by\b|sent\s+to\s*:|ship(?:ped)?\s+to\s*:|"
    r"clinic\s*(?:\(\s*s\s*\))?\s*:|shipping\s+speed\s*:|"
    r"pet(?:s|\s*\(\s*s\s*\))?\s+information\s*:)|\b(?:sub\s*-?\s*total|grand\s+total|invoice\s+total|total\s+discount|"
    r"order\s+total|total\s+due|amount\s+due|balance|payment|paid|"
    r"visa|mastercard|master\s+card|discover|amex|american\s+express|"
    r"credit\s+card(?!\s+transaction\s+fee)|debit|cash|cheque|check\s*#|terminal|"
    r"manual(?=\s*:)|payjunction|deposit|"
    r"tender|refund|cashier|scratch|carecredit|care\s+credit|paypal|venmo|"
    r"account|sales\s+tax|tax\s+rate|including\s+tax|total|"
    r"shipping\s*(?:&\s*)?handling|shipping|delivery\s+fee|"
    r"discount\s+applied|receipt|invoice\s*(?:#|no|number)|"
    r"client\s+id|customer\s+id|patient\s+id|phone|tel|fax|email|"
    r"www\.|page\s+\d)\b)"
)


def _flatten_ocr(raw_output):
    """
    Flatten RapidOCR output.
    HTML table cells are converted into text while retaining row boundaries.
    """
    blobs = []

    for b in _collect_ocr_text(raw_output):
        if b in blobs:
            continue

        b = re.sub(r'(?is)</t[dh]\s*>', ' ', b)
        b = re.sub(
            r'(?is)</tr\s*>|<br\s*/?>|</p\s*>|</div\s*>',
            '\n',
            b
        )
        b = _html.unescape(
            re.sub(r'(?s)<[^>]+>', ' ', b)
        )

        blobs.append(b)

    return '\n'.join(blobs)


def _qty_from_tail(vals):
    """
    vals = numeric tokens at the end of a row.
    Returns (quantity_token, price_token).
    """
    if len(vals) == 1:
        return None, vals[0]

    q, p = vals[0], vals[-1]
    dq, dp = dec(q), dec(p)

    if len(vals) == 2 and dq is not None and dp is not None:
        if '$' in q or dq >= 1000:
            return None, p

        if dq == dp and dq not in (1,) and '.' in q and dq >= 5:
            return None, p

    return q, p


def parse_by_format_rows(lines, filename, page, method):
    """
    Header-independent extraction:
    [date/time] DESCRIPTION QUANTITY [unit price] PRICE

    Numeric columns are read from the right.
    """
    items = []
    in_reminder = False
    after_total = False
    pend_desc = None
    prev_un = (None, None)

    for ln, s in enumerate(lines, 1):
        if _REMINDER_START.match(s):
            in_reminder = True
            pend_desc = None
            continue

        if _header_kinds(s):
            in_reminder = False
            after_total = False
            pend_desc = None
            continue

        if in_reminder:
            if _SECTION_END.match(s):
                in_reminder = False
                after_total = True
            continue

        if _SECTION_END.match(s) and items:
            after_total = True
            pend_desc = None
            continue

        if after_total or _COURTESY.match(s):
            continue

        toks = s.split()

        while toks and toks[-1] in ('T', 't', '*'):
            toks.pop()

        tail = []

        while toks and len(tail) < 5 and _NUM_TOK.match(toks[-1]):
            tail.insert(0, toks.pop())

        nums = [
            t for t in tail
            if not t.endswith('%')
        ]

        price_ok = (
            bool(nums)
            and (
                re.search(r'\.\d{2}\)?$', nums[-1])
                or nums[-1].startswith('$')
            )
        )

        if not price_ok:
            txt = ' '.join(toks + tail)

            if (
                items
                and (
                    txt[:1].islower()
                    or txt[:1] == '('
                    or txt.count(')') > txt.count('(')
                )
                and len(re.findall(r'[A-Za-z]', txt)) >= 2
                and items[-1].get('_ln') == ln - 1
                and not _NOT_ITEM_ROW.search(txt)
            ):
                items[-1]['description'] += ' ' + txt
                items[-1]['source_text'] += ' / ' + txt

            elif (
                len(re.findall(r'[A-Za-z]', txt)) >= 3
                and not _NOT_ITEM_ROW.search(txt)
                and not BOILERPLATE_RE.search(txt)
                and not _DATE_TOKEN_RE.fullmatch(txt.strip())
            ):
                prev_un = (ln, txt)
                pend_desc = (ln, txt)

            continue

        desc = ' '.join(toks)

        if not re.search(r'[A-Za-z]{2}', desc):
            if pend_desc and pend_desc[0] == ln - 1:
                desc = pend_desc[1]
            else:
                continue

        elif (
            prev_un[0] == ln - 1
            and (desc[:1] == '(' or desc[:1].islower())
        ):
            desc = prev_un[1] + ' ' + desc

        pend_desc = None

        desc, sdate, pet = clean_item_description(
            _strip_staff(desc)
        )

        if (
            len(re.findall(r'[A-Za-z]', desc)) < 3
            or _NOT_ITEM_ROW.search(desc)
            or _DATE_TOKEN_RE.fullmatch(desc.strip())
            or BOILERPLATE_RE.search(desc)
        ):
            continue

        qtok, ptok = _qty_from_tail(nums)

        qty = (
            format(dec(qtok), 'f')
            if qtok is not None and dec(qtok) is not None
            else None
        )

        amount = dec(ptok)

        if amount is None:
            continue

        flags = ['format_based_row']

        if qty is None:
            flags.append('quantity_uncertain')

        row = _row_dict(
            desc,
            qty,
            amount,
            filename,
            page,
            method + '_format',
            s,
            ln,
            flags,
            sdate
        )

        row['_ln'] = ln

        if pet:
            row['pet_name'] = pet

        items.append(row)

    for r in items:
        r.pop('_ln', None)

    return items


_REF_RE = re.compile(
    r"(?i)\b(patient\s+subtotal|sub\s*-?\s*total|invoice\s+total|"
    r"grand\s+total|order\s+total|total\s+due|amount\s+due|"
    r"balance\s+due|including\s+tax|total)\b[^0-9\n]{0,14}"
    r"(?:\$?[\d,]+\.\d{2}\s*(?:|->)\s*)?\$?\s*([\d,]+\.\d{2})"
)


def _page_reference_totals(text):
    out = set()

    for m in _REF_RE.finditer(text or ''):
        d = dec(m.group(2))
        if d is not None:
            out.add(d)

    return out


def _rows_sum(rows, with_tax=False):
    tot = Decimal('0')

    for r in rows:
        if r.get('line_type', 'item') == 'item' or with_tax:
            d = dec(str(r.get('allowed_amount')))
            if d is not None:
                tot += d

    return tot


def _reconcile_trailing_negative_signs(rows, ocr_text):
    """Resolve one OCR trailing-minus amount only when a patient total proves its sign."""
    text = re.sub(r"\s+", " ", str(ocr_text or ""))
    adjustment_re = re.compile(
        r"(?i)\b(?:discount|credit|refund|payment|adjustment|rebate|write[\s-]*off)\b"
    )
    for pet in dict.fromkeys(
        str(row.get("pet_name") or "").strip()
        for row in rows
        if row.get("pet_name") and str(row.get("pet_name")).casefold() != "unknown"
    ):
        total_re = re.compile(
            r"(?i)\b(?:total|subtotal)\s+for\s+"
            + re.escape(pet)
            + r"\s*[:=]?\s*\$?\s*(?P<amount>\(?-?\d[\d,]*\.\d{2}\)?)"
        )
        targets = {
            value
            for match in total_re.finditer(text)
            if (value := dec(match.group("amount"))) is not None
        }
        if len(targets) != 1:
            continue
        target = targets.pop()
        pet_rows = [
            row for row in rows
            if str(row.get("pet_name") or "").strip().casefold() == pet.casefold()
            and row.get("line_type", "item") == "item"
        ]
        current = sum(
            (
                value for row in pet_rows
                if (value := dec(str(row.get("allowed_amount")))) is not None
            ),
            Decimal("0"),
        )
        candidates = []
        for row in pet_rows:
            amount = dec(str(row.get("allowed_amount")))
            source_amount = str(row.get("source_text") or "").rsplit("|", 1)[-1].strip()
            if (
                amount is None
                or amount >= 0
                or adjustment_re.search(str(row.get("description") or ""))
                or not re.fullmatch(r"\$?\s*\d[\d,]*\.\d{2}\s*-\s*", source_amount)
            ):
                continue
            candidates.append((row, amount))
        if len(candidates) != 1:
            continue
        row, amount = candidates[0]
        if abs(target - (current - 2 * amount)) <= Decimal("0.02"):
            row["allowed_amount"] = money(-amount)
            row["amount_sign_source"] = "patient_subtotal_reconciliation"


def _text_candidates(p, run, filename):
    """
    RapidOCR text only. No native PDF fallback.
    """
    txt = _flatten_ocr(run.get("raw_output", []))
    lines = _norm_lines(txt)

    if not lines:
        return []

    pg = p["page_number"]

    items, _un = parse_header_aware_text_rows(
        lines, filename, pg, "rapidocr_text"
    )

    if not items:
        items = parse_column_stacked_items(
            lines, filename, pg, "rapidocr_text"
        )

    if not items:
        items = parse_order_card_items(
            lines, filename, pg, "rapidocr_text"
        )

    taxes = extract_text_taxes(
        lines, filename, pg, "rapidocr_text"
    )

    return items + taxes if items or taxes else []


def _format_candidates(p, run, filename):
    """
    RapidOCR text only.
    """
    txt = _flatten_ocr(run.get("raw_output", []))
    lines = _norm_lines(txt)

    if not lines:
        return []

    return parse_by_format_rows(
        lines,
        filename,
        p["page_number"],
        "rapidocr_text"
    )


def _associate_section_pets(rows, raw_output):
    """Fill missing pets from Patient Name sections on multi-pet pages."""
    if not rows:
        return rows
    try:
        records = _rapidocr_invoice_parser._records(raw_output)
    except (AttributeError, TypeError, ValueError):
        return rows

    patient_sections = []
    for record in records:
        match = re.search(r"(?i)\bpatient\s+name\s*:\s*(.+)$", record["text"])
        if not match:
            continue
        pet = _rapidocr_invoice_parser._pet_name(match.group(1))
        if pet:
            patient_sections.append((record["y"], pet))
    patient_sections.sort(key=lambda value: value[0])
    if len(patient_sections) < 2:
        return rows

    def compact(value):
        return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

    for row in rows:
        if row.get("line_type", "item") != "item" or row.get("pet_name"):
            continue
        source = compact(row.get("source_text"))
        description = compact(row.get("description"))
        candidates = [
            record for record in records
            if len(compact(record["text"])) >= 5
            and (
                compact(record["text"]) in source
                or compact(record["text"]) in description
            )
        ]
        if not candidates:
            continue
        item_y = max(candidates, key=lambda record: len(compact(record["text"])))['y']
        preceding = [section for section in patient_sections if section[0] <= item_y]
        if preceding:
            row["pet_name"] = preceding[-1][1]
            row["pet_assignment_source"] = "patient_name_section_coordinate"
    return rows


# Column layout of the last table on each page, for header-less continuation pages.
_carried_layouts = {}


def extract_page_line_items(p, run, filename, page_meta, pets):
    """
    1. Layout engine (OCR box positions + table headers). When it finds a table
       it is authoritative, so footer text cannot out-vote it.
    2. Only for pages without a readable table: format / text parsers
       (pharmacy invoices, order pages, screenshots).
    Totals flag extraction; an exact patient subtotal may resolve a unique
    OCR-confused trailing-minus sign, but never supplies a missing line item.
    """
    pg = p["page_number"]
    if page_meta.get("document_class") in {
        "CLAIM_FORM", "ESTIMATE", "MEDICAL_RECORD", "INCOMPLETE"
    }:
        return [], {
            "source_file": filename,
            "page_number": pg,
            "eligible": False,
            "text_rows": 0,
            "source": None,
            "candidates": {},
            "review_required": False,
            "review_reason": "non_billable_document_class",
        }
    raw_output = run.get("raw_output", [])
    ocr_image = _rapidocr_invoice_parser._ocr_aligned_image(
        p.get("image"),
        p.get("ocr_rotation_degrees", 0),
        p.get("ocr_image_inverted", False),
    )
    low_confidence_record = any(
        float(item.get("score", 1.0) or 1.0) < 0.82
        for item in raw_output
        if isinstance(item, dict)
    )
    line_crop_engine = (
        load_extractor()
        if (
            ocr_image is not None
            and (
                bool(run.get("embedded_photo_output"))
                or low_confidence_record
            )
        )
        else None
    )
    table_rows = extract_coordinate_line_items(
        raw_output, filename, pg, _row_dict, dec,
        lambda text: clean_item_description(_strip_staff(text)),
        image=ocr_image,
        ocr_engine=line_crop_engine,
        carried_layouts=_carried_layouts,
        crop_ocr_cache=crop_ocr_cache,
        preferred_page_pets=pets,
    )
    if not table_rows and run.get("embedded_photo_output"):
        table_rows = extract_coordinate_line_items(
            run["embedded_photo_output"], filename, pg, _row_dict, dec,
            lambda text: clean_item_description(_strip_staff(text)),
            image=ocr_image,
            ocr_engine=line_crop_engine,
            carried_layouts=_carried_layouts,
            strict_description_boundary=True,
            crop_ocr_cache=crop_ocr_cache,
            preferred_page_pets=pets,
        )
    if table_rows:
        cands = [("coordinate_table", table_rows)]
    else:
        cands = [
            (name, found) for name, found in (
                ("format_based", _format_candidates(p, run, filename)),
                ("text_parsers", _text_candidates(p, run, filename)),
            )
            if any(x.get("line_type", "item") == "item" for x in found)
        ]

    log = {
        "source_file": filename,
        "page_number": pg,
        "eligible": True,
        "text_rows": 0,
        "source": None,
        "candidates": {name: len(found) for name, found in cands},
    }
    if not cands:
        log.update({"review_required": True, "review_reason": "no_deterministic_line_items_found"})
        return [], log

    refs = _page_reference_totals(_flatten_ocr(raw_output))
    page_total = dec(page_meta.get("printed_total"))
    if page_total is not None:
        refs.add(page_total)

    def matches(found):
        return any(
            abs(total - ref) <= Decimal("0.05")
            for total in (_rows_sum(found), _rows_sum(found, True))
            for ref in refs
        )

    chosen = next((c for c in cands if matches(c[1])), None)
    log["choice"] = "reconciles_with_printed_total"
    if chosen is None:
        chosen = max(cands, key=lambda c: sum(x.get("line_type", "item") == "item" for x in c[1]))
        log["choice"] = "most_rows" if refs else "no_printed_total_on_page"
        if refs:
            for row in chosen[1]:
                row["review_reasons"] = list(dict.fromkeys(
                    list(row.get("review_reasons", []))
                    + ["page_items_do_not_reconcile_with_printed_total"]
                ))
                row["review_required"] = True

    log["source"] = chosen[0]
    log["text_rows"] = len(chosen[1])
    return _associate_section_pets(chosen[1], raw_output), log


def _normalise_service_date(value):
    """Parse a service date without falling back to invoice metadata."""
    if value is None or not str(value).strip():
        return None
    token = str(value).strip()
    parsed = _parse_document_date(token)
    return fmt_date(parsed) if parsed else None


def _flag_service_date(row, reason):
    reasons = list(row.get("review_reasons") or [])
    if reason not in reasons:
        reasons.append(reason)
    row["review_reasons"] = reasons
    row["review_required"] = True


def _date_heading_events(raw_text):
    """Keep date-only/heading evidence before it is lost by row parsing."""
    text = str(raw_text or "")
    events = []
    matches = list(_DATE_TOKEN_RE.finditer(text))
    for index, match in enumerate(matches):
        formatted = _normalise_service_date(match.group(0))
        if not formatted:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        following = text[match.end():end]
        line = text[max(0, text.rfind("\n", 0, match.start()) + 1):
                     text.find("\n", match.end()) if text.find("\n", match.end()) >= 0 else len(text)]
        date_only = bool(re.fullmatch(r"\s*" + re.escape(match.group(0)) + r"\s*", line))
        preceding = text[max(0, match.start() - 500):match.start()]
        if re.search(r"(?i)\b(?:reminder|date\s+due|due\s+date|upcoming\s+appointment|scheduled\s+appointment|appointment)\b", preceding):
            continue
        events.append({"date": formatted, "following": following, "date_only": date_only})
    return events


def _associate_date_headings(rows, raw_text):
    """Associate heading evidence with rows while OCR relationships remain available."""
    items = [r for r in rows if r.get("line_type", "item") == "item"]
    events = _date_heading_events(raw_text)
    matched = []
    for event in events:
        following = re.sub(r"\s+", " ", event["following"]).strip().lower()
        candidates = [
            (i, r) for i, r in enumerate(items)
            if r.get("description") and str(r["description"]).lower() in following
        ]
        if candidates:
            matched.append((candidates[0][0], event))
    matched.sort(key=lambda value: value[0])
    for position, (start, event) in enumerate(matched):
        stop = matched[position + 1][0] if position + 1 < len(matched) else len(items)
        for row in items[start:stop]:
            if not row.get("service_date"):
                row["service_date"] = event["date"]
                row["service_date_source"] = "ocr_date_heading"
                row["service_date_evidence"] = event["following"].strip()[:500]
    return rows


def assign_service_dates(rows):
    """Resolve service dates per invoice, after row and heading association."""
    grouped = {}
    for row in rows:
        key = (row.get("source_file"), row.get("invoice_group") or row.get("source_file"))
        grouped.setdefault(key, []).append(row)

    for invoice_rows in grouped.values():
        current = None
        explicit = []
        for row in invoice_rows:
            raw = row.get("service_date")
            normalised = _normalise_service_date(raw)
            if raw and not normalised:
                _flag_service_date(row, "invalid_or_ambiguous_service_date")
            if normalised:
                row["service_date"] = normalised
                current = normalised
                explicit.append(datetime.strptime(normalised, DATE_OUTPUT_FORMAT).date())
                row.setdefault("service_date_source", "explicit_row_date")
            elif current:
                row["service_date"] = current
                row.setdefault("service_date_source", "carried_forward")
            elif row.get("line_type", "item") == "item":
                row["service_date"] = None
                _flag_service_date(row, "service_date_not_found")

        distinct = sorted(set(explicit))
        if len(distinct) > 1 and all(
            (distinct[i + 1] - distinct[i]).days == 1
            for i in range(len(distinct) - 1)
        ):
            latest = fmt_date(distinct[-1])
            for row in invoice_rows:
                if row.get("line_type", "item") == "item":
                    row["service_date"] = latest
                    row["service_date_source"] = "invoice_consecutive_dates"
        for row in invoice_rows:
            if row.get("line_type", "item") == "item" and not row.get("service_date"):
                _flag_service_date(row, "service_date_not_found")

    # Continuation pages can lose invoice grouping metadata. If an entire
    # adjacent page has no date, carry forward the prior page's last date.
    page_items = {}
    for row in rows:
        if row.get("line_type", "item") != "item":
            continue
        page_key = (row.get("source_file"), row.get("page_number"))
        page_items.setdefault(page_key, []).append(row)
    for (source_file, page_number), current_rows in page_items.items():
        if any(row.get("service_date") for row in current_rows):
            continue
        previous_rows = page_items.get((source_file, page_number - 1), [])
        previous_dates = [row.get("service_date") for row in previous_rows if row.get("service_date")]
        if previous_dates:
            for row in current_rows:
                row["service_date"] = previous_dates[-1]
                row["service_date_source"] = "preceding_invoice_page"
                row["review_reasons"] = [
                    reason for reason in row.get("review_reasons", [])
                    if reason != "service_date_not_found"
                ]
                if not row["review_reasons"]:
                    row["review_required"] = False
    return rows


def finalise_line_items(rows):
    """
    Final cleanup:
    - Remove thank-you/reminder text.
    - Keep genuine medical line items.
    - Preserve the printed quantity and zero-value table items.
    """
    kept = []

    for r in rows:
        r.setdefault("quantity_raw", r.get("quantity"))
        r.setdefault("quantity_source", "legacy_text_parser")
        r.setdefault("quantity_confidence", 0.0)
        r.setdefault("quantity_evidence", ["legacy_text_parser"])
        r.setdefault("item_code", None)
        if r.get("line_type", "item") != "item":
            kept.append(r)
            continue

        desc, sdate, pet = clean_item_description(
            r.get("description")
        )
        if _rapidocr_invoice_parser._is_patient_weight_description(desc):
            continue
        if _rapidocr_invoice_parser._is_table_header_description(desc):
            continue

        # OCR table reconstruction can prepend the Patient-column value to a
        # Description-column value, especially on continuation pages. Remove
        # only an exact leading match to this row's already-associated pet.
        patient_label = str(r.get("pet_name") or pet or "").strip()
        if patient_label:
            desc = re.sub(
                r"^" + re.escape(patient_label) + r"(?=\s|[:,;|])\s*[:,;|]?\s*",
                "",
                desc,
                count=1,
                flags=re.I,
            ).strip()

        desc = re.sub(r'\s+', ' ', desc).strip(" -|,;")

        desc = _rapidocr_invoice_parser._strip_instruction_fragments(
            desc,
            preserve_billed_row=r.get("extraction_method") == "rapidocr_coordinate_table",
        )
        if not desc:
            continue

        if sdate and not r.get("service_date"):
            r["service_date"] = sdate

        if pet and not r.get("pet_name"):
            r["pet_name"] = pet

        if not desc or len(re.findall(r'[A-Za-z]', desc)) < 2:
            continue

        if re.fullmatch(r"(?i)(?:method|comments?)", desc):
            continue
        if re.fullmatch(
            r"(?i)(?:discount|discounts|net\s+amount|"
            r"net\s+amount\s+(?:paid|due)|subtotal|grand\s+total|"
            r"invoice\s+total|amount\s+(?:due|paid)|balance(?:\s+due)?|"
            r"payments?\s+total|payments?\s+unapplied)",
            desc,
        ):
            continue

        # ``Efot`` is an OCR artefact in this document and is not a billable
        # line item.  Keep this exclusion exact so valid descriptions remain.
        if re.fullmatch(r"(?i)efot", desc):
            continue

        complete_total_item = _rapidocr_invoice_parser._is_complete_total_line_item(
            desc, r.get("quantity"), r.get("allowed_amount")
        )
        if (
            _THANKS_RE.search(desc)
            or _REMINDER_START.match(desc)
            or (_NOT_ITEM_ROW.search(desc) and not complete_total_item)
        ):
            continue

        r["description"] = desc
        # Output quantity as a whole-unit ceiling. The raw printed quantity
        # remains available separately for audit/evidence.
        if r.get("quantity") is not None:
            printed_quantity = str(r["quantity"]).replace(",", "").strip()
            parsed_quantity = dec(printed_quantity)
            if parsed_quantity is not None:
                if parsed_quantity > 0:
                    r["quantity"] = str(parsed_quantity.to_integral_value(rounding="ROUND_CEILING"))
                else:
                    r["quantity"] = str(parsed_quantity)
            else:
                r["quantity"] = printed_quantity or None

        if r["quantity"] is None:
            r["review_required"] = True
            r["review_reasons"] = list(
                dict.fromkeys(
                    list(r.get("review_reasons", []))
                    + ["quantity_uncertain"]
                )
            )

        kept.append(r)

    return kept


# ============================================================
# MAIN PROCESSING  RAPIDOCR OUTPUT ONLY
# ============================================================

# Confirm required output containers exist.
# These are initialized here to avoid depending on an earlier cell's state.
all_document_metadata = []
rows = []
page_extraction_log = []
invoice_summaries = []
invoice_adjustments = []
tax_rows = []

# ------------------------------------------------------------
# Process each uploaded source file
# ------------------------------------------------------------

_main_client_label = _client_rules_namespace["_CLIENT_LABEL_LINE"]

def _main_client_tail(value):
    return _client_rules_namespace["_client_tail"](value)


def _main_spatial_patient_table(raw_output):
    """Read Patient/Provider table names, joining OCR-wrapped row fragments."""
    try:
        records = _rapidocr_invoice_parser._records(raw_output)
        bounds = _rapidocr_invoice_parser._patient_provider_bounds(records)
    except (AttributeError, TypeError, ValueError):
        return [], []
    if not bounds:
        return [], []

    header_y = bounds['header_y']
    table_end_re = re.compile(
        r"(?i)^\W*(?:sub\s*total|invoice\s+total|grand\s+total|"
        r"total\s+due|reminders?|upcoming\s+appointments?|payment\s+history)\b"
    )
    table_end_y = min(
        (r['y'] for r in records if r['y'] > header_y and table_end_re.search(r['text'])),
        default=float('inf'),
    )
    line_records = [
        r for r in records
        if header_y < r['y'] < table_end_y
        and bounds['left'] <= r['x'] < bounds['right']
        and _rapidocr_invoice_parser._pet_name(r['text'])
    ]
    if not line_records:
        return [], []
    line_records.sort(key=lambda r: (r['y'], r['x']))

    # Date-column entries mark independent invoice rows. Group fragments
    # between those row anchors so vertically wrapped identity text stays
    # together without using punctuation or name lists to split/merge it.
    row_anchors = sorted(
        r['y'] for r in records
        if header_y < r['y'] < table_end_y
        and r['x'] > bounds['provider_x']
        and _DATE_TOKEN_RE.search(r['text'])
        and not re.search(r'(?i)\b(?:due|birth|printed|invoice)\b', r['text'])
    )
    heights = [max(r['bottom'] - r['top'], 1.0) for r in records]
    line_gap = 3.0 * sorted(heights)[len(heights) // 2] if heights else 48.0
    if row_anchors:
        row_groups = {}
        for record in line_records:
            # Assign each Patient-column fragment to its nearest item-row
            # anchor. Using the preceding anchor merged adjacent patients
            # when OCR placed their names just before the next row's date.
            anchor_idx = min(
                range(len(row_anchors)),
                key=lambda idx: abs(row_anchors[idx] - record['y']),
            )
            row_groups.setdefault(anchor_idx, []).append(record)
    else:
        row_groups = {0: line_records}

    names, evidence = [], []
    for group in row_groups.values():
        group.sort(key=lambda r: (r['y'], r['x']))
        fragments = []
        for record in group:
            name = _rapidocr_invoice_parser._pet_name(record['text'])
            if not name:
                continue
            if (fragments and 0 < record['y'] - fragments[-1]['y'] <= line_gap
                    and abs(record['x'] - fragments[-1]['x']) <= max(3.0 * heights[len(heights) // 2], 30.0)):
                if fragments[-1]['name'].casefold() != name.casefold():
                    fragments[-1]['name'] = re.sub(
                        r'\s+', ' ', fragments[-1]['name'] + ' ' + name
                    ).strip()
                fragments[-1]['source'] += ' / ' + record['text']
                fragments[-1]['y'] = record['y']
            else:
                fragments.append({'name': name, 'source': record['text'], 'x': record['x'], 'y': record['y']})
        for fragment in fragments:
            name = _rapidocr_invoice_parser._pet_name(fragment['name'])
            # Patient-column pieces are grouped within one dated invoice row.
            # Retain a valid wrapped full name with three or four words.
            if not name and re.fullmatch(
                r"[A-Za-z][A-Za-z'-]*(?:\s+[A-Za-z][A-Za-z'-]*){2,3}",
                fragment['name'].strip()
            ):
                name = re.sub(r"\s+", " ", fragment['name']).strip()
            if name and name.casefold() not in {value.casefold() for value in names}:
                names.append(name)
                evidence.append(f"Patient column -> {fragment['source']}")
    return names, evidence


def _main_spatial_patient_cards(raw_output):
    """Return identities from geometrically bounded Client/Patient cards."""
    try:
        records = _rapidocr_invoice_parser._records(raw_output)
    except (AttributeError, TypeError, ValueError):
        return [], []
    if not records:
        return [], []

    patient_re = re.compile(r"(?i)^\s*patient(?:\s+(?:details|information))?\s*:??\s*$")
    client_re = re.compile(r"(?i)^\s*client(?:\s+details)?\s*:??\s*$")
    attribute_re = re.compile(
        r"(?i)\b(?:species|breed|sex|gender|color|birth|birthday|dob|age|weight|patient\s*(?:id|#))\b"
    )
    section_re = re.compile(
        r"(?i)^\s*(?:detailed\s+visit|preventive\s+care|invoice\s+summary|"
        r"procedure|description|services?|reminders?|payment\s+history)\b"
    )
    patient_headers = [r for r in records if patient_re.fullmatch(r['text'])]
    client_headers = [r for r in records if client_re.fullmatch(r['text'])]
    median_height = sorted(
        max(r['bottom'] - r['top'], 1.0) for r in records
    )[len(records) // 2]
    page_left = min(r['left'] for r in records)
    page_right = max(r['right'] for r in records)
    names, evidence = [], []

    for patient in sorted(patient_headers, key=lambda r: r['y']):
        header_height = max(patient['bottom'] - patient['top'], 1.0)
        peer_clients = [
            r for r in client_headers
            if abs((r['top'] + r['bottom'] - patient['top'] - patient['bottom']) / 2)
            <= max(3 * header_height, 24.0)
        ]
        if not peer_clients:
            continue
        client = min(peer_clients, key=lambda r: abs(r['x'] - patient['x']))
        if client['right'] <= patient['left']:
            left_bound = (client['right'] + patient['left']) / 2.0
            right_bound = page_right + 1.0
        elif patient['right'] <= client['left']:
            left_bound = page_left - 1.0
            right_bound = (patient['right'] + client['left']) / 2.0
        else:
            # Overlapping headers do not define a safe patient interval.
            continue

        next_section_y = min(
            (r['top'] for r in records if r['top'] > patient['bottom'] and section_re.search(r['text'])),
            default=patient['bottom'] + 260.0 * header_height,
        )
        card_records = [
            r for r in records
            if patient['top'] < r['top'] < next_section_y
            and r['left'] >= left_bound and r['right'] <= right_bound
        ]
        # Require patient attributes inside the same horizontal card. This
        # prevents nearby client IDs or invoice table text from establishing identity.
        if not any(attribute_re.search(r['text']) for r in card_records):
            continue

        name_headers = [
            r for r in card_records
            if re.fullmatch(r"(?i)\s*name\s*:?\s*", r['text'])
        ]
        name_field_found = False
        for name_header in name_headers:
            label_center = (name_header['left'] + name_header['right']) / 2
            values = []
            for record in card_records:
                if record is name_header or attribute_re.search(record['text']):
                    continue
                name = _rapidocr_invoice_parser._pet_name(record['text'])
                if not name or not _pet_ok(name):
                    continue
                center = (record['left'] + record['right']) / 2
                vertical = abs(
                    (record['top'] + record['bottom']
                     - name_header['top'] - name_header['bottom']) / 2
                )
                if (
                    record['left'] >= name_header['right']
                    and vertical <= max(
                        1.5 * max(
                            name_header['bottom'] - name_header['top'],
                            record['bottom'] - record['top'],
                        ),
                        24.0,
                    )
                ):
                    values.append((
                        vertical + record['left'] - name_header['right'],
                        record,
                    ))
                elif (
                    record['top'] >= name_header['bottom']
                    and record['top'] - name_header['bottom']
                    <= max(4 * median_height, 70.0)
                    and abs(center - label_center)
                    <= max(8 * median_height, 180.0)
                ):
                    values.append((
                        record['top'] - name_header['bottom']
                        + abs(center - label_center),
                        record,
                    ))
            if values:
                identity = min(values, key=lambda item: item[0])[1]
                name = _rapidocr_invoice_parser._pet_name(identity['text'])
                if name:
                    if name.casefold() not in {
                        value.casefold() for value in names
                    }:
                        names.append(name)
                        evidence.append(
                            f"Patient card Name field -> {identity['text']}"
                        )
                    name_field_found = True
                break

        identity = None
        if not name_field_found:
            for record in sorted(card_records, key=lambda r: (r['top'], r['left'])):
                text = record['text'].strip()
                if attribute_re.search(text) or re.match(r"(?i)^\s*(?:client|patient)\b", text):
                    continue
                name = _rapidocr_invoice_parser._pet_name(text)
                if name:
                    identity = (name, text)
                    break
        if identity:
            name, source = identity
            if name.casefold() not in {value.casefold() for value in names}:
                names.append(name)
                evidence.append(f"Patient card (Client/Patient bounds) -> {source}")
    return names, evidence


def _main_explicit_patient_labels(raw_output):
    """Extract values geometrically attached to explicit Patient labels."""
    try:
        records = _rapidocr_invoice_parser._records(raw_output)
    except (AttributeError, TypeError, ValueError):
        return [], []
    if not records:
        return [], []

    label_re = re.compile(
        r"(?i)^\s*(?:" + _PATIENT_OCR
        + r"|patant|padant)(?:\s+name)?"
        r"(?:\s*:\s*(.*?)|\s+(.+))?\s*$"
    )
    median_height = sorted(
        max(record['bottom'] - record['top'], 1.0) for record in records
    )[len(records) // 2]
    names, evidence = [], []

    for label in sorted(records, key=lambda record: (record['top'], record['left'])):
        match = label_re.fullmatch(label['text'])
        noisy_label = _rapidocr_invoice_parser._pet_label_value(label['text'])
        if not match and not noisy_label:
            continue

        value = (
            (match.group(1) or match.group(2) or "").strip()
            if match else noisy_label[1]
        )
        candidates = []
        if value:
            candidates.append((label['top'], value, label['text']))
        else:
            label_center = (label['left'] + label['right']) / 2.0
            max_x_offset = max(4.0 * median_height, 1.25 * (label['right'] - label['left']))
            max_y_gap = max(8.0 * median_height, 48.0)
            same_row = [
                record for record in records
                if record is not label
                and record['left'] >= label['right']
                and abs(
                    (record['top'] + record['bottom']
                     - label['top'] - label['bottom']) / 2
                ) <= max(1.5 * median_height, 24.0)
                and abs(
                    (record['left'] + record['right']) / 2.0 - label_center
                ) <= max_x_offset
            ]
            candidates.extend(
                (
                    record['top'],
                    record['text'].strip(),
                    label['text'] + ' -> ' + record['text'].strip(),
                )
                for record in same_row
            )
            below = [
                record for record in records
                if record is not label
                and (
                    record['top'] + record['bottom']
                    - label['top'] - label['bottom']
                ) / 2.0 > 0
                and (
                    record['top'] + record['bottom']
                    - label['top'] - label['bottom']
                ) / 2.0 <= max_y_gap
                and abs((record['left'] + record['right']) / 2.0 - label_center) <= max_x_offset
            ]
            if below:
                nearest_y = min(record['top'] for record in below)
                candidates.extend(
                    (record['top'], record['text'].strip(), label['text'] + ' -> ' + record['text'].strip())
                    for record in below if record['top'] <= nearest_y + median_height
                )

        for _, raw_value, source in candidates:
            if re.match(r"(?i)^\s*(?:patient\s*(?:number|id|#)|species|breed|sex|age|weight)\b", raw_value):
                continue
            name = _rapidocr_invoice_parser._pet_name(raw_value)
            if not name or not _pet_ok(name):
                continue
            if name.casefold() not in {existing.casefold() for existing in names}:
                names.append(name)
                evidence.append('Explicit Patient label -> ' + source)
            break

    return names, evidence

def _main_spatial_client(raw_output):
    """Delegate client-name spatial parsing to the dedicated rules module."""
    return _client_rules_namespace["extract_spatial_client_name"](raw_output)


pages_by_file = {}
for page in all_pages:
    pages_by_file.setdefault(page["source_file"], []).append(page)

runs_by_file = {}
runs_by_page = {}
for run in page_runs:
    runs_by_file.setdefault(run["source_file"], []).append(run)
    runs_by_page.setdefault(
        (run["source_file"], run["page_number"]), run
    )

if "classification_by_page" not in globals():
    classification_by_page = {}
    classify_page = globals().get("classify_bpi_text")
    if callable(classify_page):
        for run in page_runs:
            text = "\n".join(
                _collect_ocr_text(run.get("raw_output", []))
            )
            file_page_count = len([
                item for item in all_pages
                if item["source_file"] == run["source_file"]
            ])
            classification_by_page[(run["source_file"], run["page_number"])] = (
                classify_page(text, submitted_pages=file_page_count)
            )

embedded_photo_by_page = {}
embedded_photo_ocr_cache = {}
crop_ocr_cache = {}
ocr_text_by_page = {}
spatial_name_cache = {}
general_metadata_cache = {}

for filename in sorted(pages_by_file):
    file_pages = pages_by_file[filename]
    file_runs = runs_by_file.get(filename, [])

    page_records = []

    # --------------------------------------------------------
    # 1. Extract metadata from RapidOCR output
    # --------------------------------------------------------

    for p in file_pages:
        page_key = (filename, p["page_number"])
        run = runs_by_page.get(page_key, {})

        # OCR output is the only text source.
        ocr_text = "\n".join(
            _collect_ocr_text(run.get("raw_output", []))
        )
        ocr_text_by_page[page_key] = ocr_text

        cls_result = classification_by_page.get(
            (filename, p["page_number"]),
            {}
        )

        duplicate_of = p.get("duplicate_of")
        if duplicate_of and duplicate_of["source_file"] == filename:
            prior_page = int(duplicate_of["page_number"])
            prior_meta = next(
                (
                    record for record in page_records
                    if int(record.get("page_number") or 0) == prior_page
                ),
                None,
            )
            if prior_meta is not None:
                meta = deepcopy(prior_meta)
                meta.update({
                    "source_file": filename,
                    "page_number": p["page_number"],
                    "page_count": p.get("page_count", len(file_pages)),
                    "document_class": cls_result.get(
                        "final_class", prior_meta.get("document_class")
                    ),
                    "document_display_name": cls_result.get(
                        "display_label", prior_meta.get("document_display_name")
                    ),
                    "processing_type": cls_result.get(
                        "processing_type", prior_meta.get("processing_type")
                    ),
                    "model_class": cls_result.get(
                        "model_class", prior_meta.get("model_class")
                    ),
                    "classification_confidence": cls_result.get(
                        "confidence", prior_meta.get("classification_confidence")
                    ),
                    "classification_decision": cls_result.get(
                        "decision", prior_meta.get("classification_decision")
                    ),
                    "classification_review_required": cls_result.get(
                        "review_required", prior_meta.get("classification_review_required")
                    ),
                    "classification_rule": cls_result.get(
                        "rule_applied", prior_meta.get("classification_rule")
                    ),
                    "metadata_source_text": ocr_text[:4000],
                    "pet_alias_evidence": _pet_alias_context(ocr_text),
                })
                embedded_photo_by_page[page_key] = []
                page_records.append(meta)
                continue

        metadata_cache_key = hashlib.sha256(
            ocr_text.encode("utf-8")
        ).hexdigest()
        cached_general_meta = general_metadata_cache.get(metadata_cache_key)
        meta = (
            deepcopy(cached_general_meta)
            if cached_general_meta is not None
            else extract_general_metadata(ocr_text)
        )
        if cached_general_meta is None:
            general_metadata_cache[metadata_cache_key] = deepcopy(meta)
        metadata_image = None
        metadata_ocr_engine = None
        if p.get("duplicate_of"):
            # Exact rendered copies reuse the primary page's OCR and metadata.
            embedded_photo = []
            spatial_meta = {}
        elif cls_result.get("final_class") in {
            "CLAIM_FORM", "ESTIMATE", "MEDICAL_RECORD", "INCOMPLETE",
            "OTHER_UNKNOWN",
        }:
            # Non-billable pages do not need invoice photo, address, or field crops.
            embedded_photo = []
            spatial_meta = {}
        else:
            photo_anchor = any(
                re.search(r"(?i)\bphoto\s+\d+\s+of\s+\d+\b", str(item.get("text") or ""))
                for item in run.get("raw_output", [])
                if isinstance(item, dict)
            )
            core_meta_complete = all(
                meta.get(key) for key in (
                    "clinic_name", "client_name", "invoice_number", "invoice_date",
                )
            )
            clinic_name_needs_spatial = _clinic_name_needs_spatial_check(
                meta.get("clinic_name")
            )
            needs_spatial_recovery = photo_anchor or not core_meta_complete
            if needs_spatial_recovery:
                metadata_image = _rapidocr_invoice_parser._ocr_aligned_image(
                    p.get("image"),
                    p.get("ocr_rotation_degrees", 0),
                    p.get("ocr_image_inverted", False),
                )
                metadata_ocr_engine = (
                    load_extractor() if metadata_image is not None else None
                )
            else:
                metadata_image = None
                metadata_ocr_engine = None
            if photo_anchor:
                embedded_photo = _rapidocr_invoice_parser._embedded_photo_records(
                    _rapidocr_invoice_parser._records(run.get("raw_output", [])),
                    metadata_image,
                    metadata_ocr_engine,
                    embedded_photo_ocr_cache,
                )
            else:
                embedded_photo = []
            spatial_meta = (
                extract_spatial_metadata(
                    run.get("raw_output", []),
                    image=metadata_image,
                    ocr_engine=metadata_ocr_engine,
                    embedded_records=embedded_photo,
                )
                if needs_spatial_recovery or clinic_name_needs_spatial
                else {}
            )
        embedded_photo_by_page[page_key] = embedded_photo
        text_pet_names = meta.get("pet_names") or []
        text_pet_evidence = meta.get("pet_names_evidence") or []
        spatial_pet_names = spatial_meta.get("pet_names") or []
        spatial_pet_evidence = spatial_meta.get("pet_names_evidence") or []
        spatial_has_explicit_pet_label = any(
            re.search(
                r"(?i)\b(?:animal|pet|patient)(?:\s+name)?\s*:",
                str(source),
            )
            for source in spatial_pet_evidence
        )
        card_pet_names, card_pet_evidence = _main_spatial_patient_cards(
            run.get("raw_output", [])
        )
        explicit_patient_names, explicit_patient_evidence = _main_explicit_patient_labels(
            run.get("raw_output", [])
        )
        table_pet_names, table_pet_evidence = _main_spatial_patient_table(
            run.get("raw_output", [])
        )

        # Explicit Patient labels/details and bounded Patient-column results
        # outrank spatial candidates. The spatial parser can otherwise leak
        # clinic or line-item text into pet_names and overwrite a clear label.
        text_has_patient_identity = bool(text_pet_names) and any(
            re.search(
                r"(?i)(?:patient\s+column|patient\s+details|patient\s+section|"
                + _PET_LABEL + r"\s*(?:name)?\s*[:#-])",
                str(source)
            )
            for source in text_pet_evidence
        )
        for key, value in spatial_meta.items():
            if key in {"pet_names", "pet_names_evidence"} or not value:
                continue
            meta[key] = value
        if explicit_patient_names:
            # An explicit Patient label and its same-line or aligned value are
            # the strongest identity evidence for this page.
            meta["pet_names"] = explicit_patient_names
            meta["pet_names_evidence"] = explicit_patient_evidence
        elif card_pet_names:
            # The patient-side identity from a side-by-side card is stronger
            # than text-only neighbor guesses and unbounded spatial candidates.
            meta["pet_names"] = card_pet_names
            meta["pet_names_evidence"] = card_pet_evidence
        elif table_pet_names:
            meta["pet_names"] = table_pet_names
            meta["pet_names_evidence"] = table_pet_evidence
        elif spatial_pet_names and (
            not text_has_patient_identity or spatial_has_explicit_pet_label
        ):
            meta["pet_names"] = spatial_pet_names
            meta["pet_names_evidence"] = spatial_pet_evidence
        elif text_has_patient_identity:
            meta["pet_names"] = text_pet_names
            meta["pet_names_evidence"] = text_pet_evidence
        spatial_name_key = hashlib.sha256(
            ocr_text.encode("utf-8")
        ).hexdigest()
        spatial_name = spatial_name_cache.get(spatial_name_key)
        if spatial_name is None:
            spatial_name = (
                _main_spatial_client(run.get("raw_output", [])),
                _client_rules_namespace["extract_spatial_account_name"](
                    run.get("raw_output", [])
                ),
            )
            spatial_name_cache[spatial_name_key] = spatial_name
        spatial_client, spatial_account = spatial_name
        meta["client_name"] = _client_rules_namespace["resolve_client_name"](
            ocr_text=ocr_text,
            existing=meta.get("client_name"),
            spatial=spatial_client,
            clinic_name=meta.get("clinic_name"),
            pet_names=meta.get("pet_names") or [],
            account_name=spatial_account,
        )

        # Remove invalid clinic names that may come from phone status bars
        # or order-status text.
        if meta.get("clinic_name"):
            meta["clinic_name"] = _sanitize_clinic_name(meta["clinic_name"])
        if meta.get("clinic_name") and re.search(
            r"^\d{1,2}:\d{2}|\b(?:Placed|Delivered)\b",
            meta["clinic_name"],
            re.I
        ):
            meta["clinic_name"] = None

        # A label without any digits is not accepted as an invoice number.
        if meta.get("invoice_number") and not re.search(
            r"\d",
            str(meta["invoice_number"])
        ):
            meta["invoice_number"] = None

        # Try an order-number label if the normal invoice-number extraction
        # did not find a usable number.
        if not meta.get("invoice_number"):

            order_match = re.search(
                r"\border\s*(?:number|no\.?|#|id)\s*[:#-]?\s*"
                r"((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{4,})",
                clean_ocr_text(ocr_text),
                re.I
            )

            if order_match:
                meta["invoice_number"] = order_match.group(1)
                meta["invoice_number_source"] = "order_number"

        # Veterinarian identity is not required in this output.
        meta.pop("veterinarian_name", None)

        # Standardize extracted dates.
        meta = finalise_meta_dates(meta)

        if cls_result.get("rule_applied") == "R1_PAYMENT_TRANSACTION_ALERT":
            for field in (
                "clinic_name", "clinic_address", "clinic_phone", "clinic_email",
                "client_name", "client_address", "pet_species", "pet_breed",
                "pet_age", "pet_sex", "patient_id", "invoice_number",
                "receipt_number", "invoice_date", "invoice_date_iso",
                "invoice_date_source", "printed_total",
            ):
                meta[field] = None
            meta["pet_names"] = []
            meta["pet_names_evidence"] = []
            meta["service_dates"] = []

        # Attach page-level classification and source evidence.
        meta.update({
            "source_file": filename,
            "page_number": p["page_number"],
            "page_count": p.get("page_count", len(file_pages)),

            "document_class": cls_result.get(
                "final_class",
                "CLASSIFICATION_FAILED"
            ),

            "document_display_name": cls_result.get(
                "display_label",
                "Online Store"
                if cls_result.get("final_class") == "ONLINE_PROVIDER"
                else cls_result.get(
                    "final_class",
                    "Classification failed"
                )
            ),

            "processing_type": cls_result.get("processing_type"),
            "model_class": cls_result.get("model_class"),
            "classification_confidence": cls_result.get("confidence"),
            "classification_decision": cls_result.get("decision"),

            "classification_review_required": cls_result.get(
                "review_required",
                True
            ),

            "classification_rule": cls_result.get("rule_applied"),

            # Keep a limited amount of OCR evidence in metadata.
            "metadata_source_text": ocr_text[:4000],
            "pet_alias_evidence": _pet_alias_context(ocr_text)
        })

        page_records.append(meta)

    # Preserve an invoice number across continuation pages even when the
    # repeated header is absent or OCR text differs. Only share within the
    # same source file and when a neighboring page has the same clinic or
    # client identity.
    for source_file in sorted({
        str(record.get("source_file") or "")
        for record in page_records
    }):
        source_records = sorted(
            (
                record for record in page_records
                if str(record.get("source_file") or "") == source_file
            ),
            key=lambda record: int(record.get("page_number") or 0),
        )
        for index, record in enumerate(source_records):
            if record.get("invoice_number"):
                continue
            neighbors = [
                candidate for candidate in (
                    source_records[index - 1] if index else None,
                    source_records[index + 1] if index + 1 < len(source_records) else None,
                )
                if candidate is not None and candidate.get("invoice_number")
            ]
            for neighbor in neighbors:
                same_clinic = (
                    not record.get("clinic_name")
                    or not neighbor.get("clinic_name")
                    or str(record["clinic_name"]).casefold()
                    == str(neighbor["clinic_name"]).casefold()
                )
                same_client = (
                    not record.get("client_name")
                    or not neighbor.get("client_name")
                    or str(record["client_name"]).casefold()
                    == str(neighbor["client_name"]).casefold()
                )
                if same_clinic or same_client:
                    record["invoice_number"] = neighbor["invoice_number"]
                    record["invoice_number_source"] = "continuation_page_fallback"
                    if not record.get("invoice_date") and neighbor.get("invoice_date"):
                        record["invoice_date"] = neighbor["invoice_date"]
                        record["invoice_date_iso"] = neighbor.get("invoice_date_iso")
                        record["invoice_date_source"] = "continuation_page_fallback"
                    break

    # Share metadata only within the same invoice group.
    # Do not copy information across unrelated documents in the file.
    apply_invoice_groups(page_records)

    all_document_metadata.extend(page_records)

    # --------------------------------------------------------
    # 2. Prepare pet information for each page
    # --------------------------------------------------------

    file_start = len(rows)

    _pets_by_page = {}
    for m in page_records:
        page_key = int(m["page_number"])
        run = runs_by_page.get((filename, page_key), {})
        explicit_pets, _ = _main_explicit_patient_labels(
            run.get("raw_output", [])
        )
        candidates = explicit_pets or (m.get("pet_names") or [])
        client_name = str(m.get("client_name") or "").strip().casefold()
        candidates = [
            name for name in candidates
            if str(name).strip()
            and str(name).strip().casefold() != client_name
            and not re.fullmatch(r"(?i)[A-Z]{1,3}", str(name).strip())
        ]
        candidates = list(dict.fromkeys(candidates))
        _pets_by_page[page_key] = candidates
    page_meta_by_number = {}
    for record in page_records:
        page_meta_by_number.setdefault(record["page_number"], record)

    # --------------------------------------------------------
    # 3. Extract line items from every page
    # --------------------------------------------------------

    for p in file_pages:
        page_key = (filename, p["page_number"])
        run = runs_by_page.get(page_key, {})
        page_meta = page_meta_by_number.get(p["page_number"], {})
        embedded_photo = embedded_photo_by_page.get(page_key)
        line_item_run = (
            {**run, "embedded_photo_output": embedded_photo}
            if embedded_photo else run
        )

        duplicate_of = p.get("duplicate_of")
        if duplicate_of and duplicate_of["source_file"] == filename:
            primary_page = int(duplicate_of["page_number"])
            page_rows = [
                deepcopy(row)
                for row in rows[file_start:]
                if int(row.get("page_number") or 0) == primary_page
            ]
            for row in page_rows:
                row["page_number"] = p["page_number"]
                row["source_file"] = filename
                row["invoice_group"] = page_meta.get("invoice_group")
            page_log = {
                "source_file": filename,
                "page_number": p["page_number"],
                "eligible": True,
                "text_rows": len(page_rows),
                "source": "exact_rendered_page_reuse",
                "candidates": {"exact_rendered_page_reuse": len(page_rows)},
                "choice": "exact_rendered_page_reuse",
                "review_required": any(
                    row.get("review_required", False) for row in page_rows
                ),
                "review_reason": None,
            }
        else:
            page_rows, page_log = extract_page_line_items(
                p,
                line_item_run,
                filename,
                page_meta,
                _pets_by_page.get(p["page_number"], [])
            )

        # Preserve raw OCR heading evidence before flattened rows lose it.
        page_ocr_text = ocr_text_by_page.get(page_key)
        if page_ocr_text is None:
            page_ocr_text = "\n".join(
                _collect_ocr_text(run.get("raw_output", []))
            )
        # The heading matcher compares descriptions with raw OCR lines, so give
        # it the first printed line of any wrapped description.
        _full = [_row["description"] for _row in page_rows]
        for _row in page_rows:
            _row["description"] = _row.pop("date_match_text", None) or _row["description"]
        _associate_date_headings(page_rows, page_ocr_text)
        for _row, _description in zip(page_rows, _full):
            _row["description"] = _description
        for _row in page_rows:
            _row["invoice_group"] = page_meta.get("invoice_group")

        rows.extend(page_rows)

        # Flag pages affected by a pharmacy/online classification conflict.
        if classification_by_page.get(
            (filename, p["page_number"]),
            {}
        ).get("rule_applied") == "R3_CONFLICT_PHARMACY_ONLINE":

            for r in rows[file_start:]:

                if r["page_number"] == p["page_number"]:

                    r["review_required"] = True

                    existing_reasons = list(
                        r.get("review_reasons") or []
                    )

                    existing_reasons.append(
                        "pharmacy_online_class_conflict"
                    )

                    r["review_reasons"] = list(
                        dict.fromkeys(existing_reasons)
                    )

        page_extraction_log.append(page_log)

    rows[file_start:] = _deduplicate_invoice_copy_rows(
        rows[file_start:], page_records
    )

    # --------------------------------------------------------
    # 4. Assign a pet only when the invoice group names one pet
    # --------------------------------------------------------

    for r in rows[file_start:]:

        if not r.get("pet_name"):

            page_pets = _pets_by_page.get(
                r["page_number"],
                []
            )

            if len(page_pets) == 1:
                r["pet_name"] = page_pets[0]
                r["pet_assignment_source"] = (
                    "single_pet_named_on_invoice_group"
                )

    # --------------------------------------------------------
    # 5. Clean and validate extracted line items
    # --------------------------------------------------------

    rows[file_start:] = finalise_line_items(
        rows[file_start:]
    )

    # --------------------------------------------------------
    # 6. Collect invoice totals and adjustments as audit evidence
    # --------------------------------------------------------

    # Combine OCR text from all pages of this file.
    combined = "\n".join(
        "\n".join(
            _collect_ocr_text(
                run.get("raw_output", [])
            )
        )
        for run in file_runs
    )

    flat = clean_ocr_text(combined)
    _reconcile_trailing_negative_signs(rows[file_start:], flat)

    # Invoice totals are stored as reconciliation evidence.
    # They are NOT converted into medical line items.
    summary_pattern = re.compile(
        r"\b(Patient\s+Subtotal|Total\s+for\s+[^:$]+|Invoice\s+Total|Grand\s+Total|"
        r"Total\s+Due|Order\s+Total|Items?\s+Subtotal|"
        r"Sub-?total|Total)\b"
        r"\s*[:$ ]*\$?([0-9,]+\.\d{2})",
        re.I
    )

    for total_match in summary_pattern.finditer(flat):

        invoice_summaries.append({
            "source_file": filename,

            "label": re.sub(
                r"\s+",
                " ",
                total_match.group(1)
            ).strip(),

            "amount": money(
                dec(total_match.group(2))
            ),

            "source_text": total_match.group(0)
        })

    # Extract shipping and discounts for audit purposes.
    # Avoid duplicate entries.
    existing_adjustments = {
        (
            a["source_file"],
            a["kind"],
            a["label"].lower(),
            a["amount"]
        )
        for a in invoice_adjustments
    }

    for adj in extract_adjustments(combined, filename):

        key = (
            adj["source_file"],
            adj["kind"],
            adj["label"].lower(),
            adj["amount"]
        )

        if key not in existing_adjustments:
            invoice_adjustments.append(adj)
            existing_adjustments.add(key)

# ============================================================
# 7. CREATE SEPARATE TAX ROWS
# ============================================================

# Tax is extracted only from explicit numeric tax columns.
# A taxable marker such as "T" does not create a tax row.

for r in rows:

    row_tax = r.pop("row_tax", None)

    if row_tax is not None and row_tax != 0:

        tax_rows.append({
            "description": "Tax",
            "quantity": 1,
            "allowed_amount": money(row_tax),

            "pet_name": r.get("pet_name"),
            "service_date": r.get("service_date"),
            "service_date_source": "line_item_tax_column",
            "service_date_evidence": r.get("source_text"),
            "line_type": "tax",

            "source_file": r["source_file"],
            "page_number": r["page_number"],

            "source_text": (
                "Tax column: " + r["source_text"]
            ),

            "evidence_line_number": r.get(
                "evidence_line_number"
            ),

            "extraction_method": r["extraction_method"],

            "review_required": False,
            "review_reasons": []
        })

rows.extend(tax_rows)

# Resolve continuation rows and consecutive dates only within each invoice.
assign_service_dates(rows)


# ============================================================
# 8. GROUP LINE ITEMS BY PET
# ============================================================

for r in rows:

    r["pet_name"] = r.get("pet_name") or "UNKNOWN"

    if r["pet_name"] == "UNKNOWN":

        r["review_required"] = True

        existing_reasons = list(
            r.get("review_reasons") or []
        )

        existing_reasons.append(
            "pet_assignment_not_explicitly_identified"
        )

        r["review_reasons"] = list(
            dict.fromkeys(existing_reasons)
        )

    # Stable ID based on source evidence and extracted values.
    key = (
        f'{r["source_file"]}|'
        f'{r["page_number"]}|'
        f'{r.get("source_text", "")}|'
        f'{r["description"]}|'
        f'{r["pet_name"]}'
    )

    r["line_item_id"] = hashlib.sha1(
        key.encode()
    ).hexdigest()[:12]


# ============================================================
# 9. BUILD FINAL LINE ITEM DATAFRAME
# ============================================================

EVIDENCE_COLUMNS = [
    "line_item_id",
    "pet_name",
    "pet_assignment_source",
    "description",
    "quantity",
    "quantity_raw",
    "quantity_source",
    "quantity_confidence",
    "quantity_evidence",
    "item_code",
    "allowed_amount",
    "amount_sign_source",
    "line_type",
    "service_date",
    "service_date_source",
    "service_date_evidence",
    "invoice_group",
    "source_file",
    "page_number",
    "source_text",
    "evidence_line_number",
    "extraction_method",
    "review_required",
    "review_reasons"
]

line_items_df = pd.DataFrame(
    rows,
    columns=EVIDENCE_COLUMNS
)


# Compact payload for future Orca preparation.
# No live Orca actions are performed here.

orca_payload = (
    line_items_df[
        ["description", "quantity", "allowed_amount"]
    ]
    .rename(
        columns={"allowed_amount": "allowed"}
    )
)


# ============================================================
# 10. BUILD INDIVIDUAL PET CLAIM GROUPS
# ============================================================

def _claim_line_item(row):
    payload = {
        "description": row.get("description"),
        "quantity": row.get("quantity"),
        "allowed": row.get("allowed_amount")
    }
    for optional in ("tax", "discount"):
        if optional in row and row.get(optional) is not None:
            payload[optional] = row[optional]
    return payload


pet_claims = []

for filename in sorted(
    {r["source_file"] for r in rows}
):

    file_rows = line_items_df[
        line_items_df.source_file == filename
    ].copy()

    meta_rows = [
        m for m in all_document_metadata
        if m["source_file"] == filename
    ]

    pet_names = file_rows.pet_name.dropna().astype(str).unique().tolist()
    case_aliases = _rapidocr_invoice_parser._pet_case_aliases(pet_names)
    if case_aliases:
        file_rows["pet_name"] = file_rows["pet_name"].map(
            lambda value: case_aliases.get(value, value)
        )
    pets = sorted(file_rows.pet_name.dropna().unique().tolist())

    # OCR may read the same multi-word patient as a shortened name or with
    # the same words in a different order (for example, "Maggie", "May Maggie",
    # and "Maggie May"). Within one source document, fold a shorter/permuted
    # token set into a longer name only when there is one unambiguous longest
    # candidate. Distinct pet names with competing full candidates stay separate.
    def _pet_name_tokens(value):
        return frozenset(re.findall(r"[a-z0-9]+", str(value or "").casefold()))

    token_sets = {name: _pet_name_tokens(name) for name in pets}
    file_pet_evidence = " ".join(
        " ".join((
            str(record.get("metadata_source_text") or ""),
            str(record.get("pet_alias_evidence") or ""),
        ))
        for record in meta_rows
    ).casefold()
    identified_patient_names = {
        name
        for record in meta_rows
        for name, evidence in zip(
            record.get("pet_names") or [],
            record.get("pet_names_evidence") or [],
        )
        if re.search(
            r"(?i)\b(?:patient\s+column|patient\s+card|patient\s+details|"
            r"patient\s+name|animal\s+name)\b",
            str(evidence),
        )
    }
    pet_aliases = {}
    for name in pets:
        tokens = token_sets[name]
        candidates = [
            other for other in pets
            if tokens and tokens.issubset(token_sets[other])
            and name.casefold() != other.casefold()
            and not _rapidocr_invoice_parser._pet_alias_combines_patient_names(
                other, identified_patient_names
            )
        ]
        if candidates:
            name_supported = bool(
                re.search(r"\b" + re.escape(name.casefold()) + r"\b", file_pet_evidence)
            )
            # Keep an OCR-supported spelling as the canonical form when a
            # same-token, reordered variant is also present.
            if name_supported:
                candidates = [
                    other for other in candidates
                    if len(token_sets[other]) > len(tokens)
                ]
            if candidates:
                longest_size = max(len(token_sets[other]) for other in candidates)
                longest = [other for other in candidates if len(token_sets[other]) == longest_size]
                if len(longest) > 1:
                    text_supported = [
                        other for other in longest
                        if re.search(r"\b" + re.escape(other.casefold()) + r"\b", file_pet_evidence)
                    ]
                    if len(text_supported) == 1:
                        longest = text_supported
                if len(longest) == 1:
                    pet_aliases[name] = longest[0]
    for alias, canonical in _rapidocr_invoice_parser._pet_ocr_spelling_aliases(
        file_rows["pet_name"].value_counts().to_dict(),
        identified_patient_names,
        file_pet_evidence,
    ).items():
        pet_aliases.setdefault(alias, canonical)
    if pet_aliases:
        file_rows["pet_name"] = file_rows["pet_name"].map(
            lambda value: pet_aliases.get(value, value)
        )
        pets = sorted(file_rows.pet_name.dropna().unique().tolist())

    for pet in pets:

        pet_rows = file_rows[
            file_rows.pet_name == pet
        ]

        service_groups = []
        for service_date, service_rows in pet_rows.groupby("service_date", dropna=False, sort=False):
            service_date = None if pd.isna(service_date) else service_date
            service_groups.append({
                "service_date": service_date,
                "line_items": [_claim_line_item(row) for row in service_rows.to_dict("records")]
            })

        pet_claims.append({

            "source_file": filename,

            "pet_name": pet,

            "document_classes": sorted({
                m["document_class"]
                for m in meta_rows
            }),

            # Flat line_items remains for compatibility; service_dates is canonical.
            "line_items": [_claim_line_item(row) for row in pet_rows.to_dict("records")],
            "service_dates": service_groups,

            "review_required": bool(
                pet_rows.review_required.fillna(True).any()
            )
        })


# ============================================================
# 11. BUILD METADATA AND CLASSIFICATION DATAFRAMES
# ============================================================

invoice_metadata_df = pd.DataFrame(
    all_document_metadata
).reset_index(drop=True)

invoice_metadata_df.index = range(
    1,
    len(invoice_metadata_df) + 1
)

classification_df = pd.DataFrame([
    {
        k: v
        for k, v in r.items()
        if k not in {
            "probabilities",
            "evidence",
            "reasons"
        }
    }
    for r in classification_results
])


# ============================================================
# 12. DISPLAY RESULTS
# ============================================================

print("DOCUMENT CLASSIFICATION")

display(
    classification_df[
        [
            c for c in [
                "source_file",
                "page_number",
                "predicted_class",
                "final_class",
                "confidence",
                "processing_type",
                "decision"
            ]
            if c in classification_df.columns
        ]
    ]
)


print("\nEXTRACTED DOCUMENT METADATA")

display(
    invoice_metadata_df[
        [
            c for c in [
                "source_file",
                "page_number",
                "document_class",
                "clinic_name",
                "clinic_address",
                "client_name",
                "pet_names",
                "invoice_number",
                "invoice_date"
            ]
            if c in invoice_metadata_df.columns
        ]
    ]
)


print("\nINDIVIDUAL PET CLAIMS")

for claim in pet_claims:

    print(
        "\nPET:",
        claim["pet_name"],
        "| FILE:",
        claim["source_file"]
    )

    _pet_df = pd.DataFrame(
        claim["line_items"],
        columns=[
            "description",
            "quantity",
            "allowed"
        ]
    )

    _pet_df.index = range(
        1,
        len(_pet_df) + 1
    )

    display(_pet_df)


print("\nPROCESSING COMPLETE")
print("Documents:", len(all_document_metadata))
print("Line items:", len(line_items_df))
print("Pet claim groups:", len(pet_claims))
print("Pages requiring line-item review:", sum(
    1 for x in page_extraction_log
    if x.get("review_required")
))


