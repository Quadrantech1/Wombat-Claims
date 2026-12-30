import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def column_index(cell_reference: str) -> int:
    match = re.match(r"[A-Z]+", cell_reference.upper())
    if not match:
        raise ValueError(f"Invalid Excel cell reference: {cell_reference}")
    index = 0
    for character in match.group(0):
        index = index * 26 + ord(character) - ord("A") + 1
    return index - 1


def read_cell_value(cell: ElementTree.Element, shared_strings: list[str]) -> str:
    cell_type = cell.get("t")
    if cell_type == "inlineStr":
        return "".join(text.text or "" for text in cell.findall(f".//{{{MAIN_NS}}}t"))

    value = cell.find(f"{{{MAIN_NS}}}v")
    if value is None or value.text is None:
        return ""
    if cell_type == "s":
        return shared_strings[int(value.text)]
    return value.text


def read_claim_ids(workbook_path: Path, sheet_name: str) -> list[str]:
    with zipfile.ZipFile(workbook_path) as workbook:
        workbook_xml = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
        relationships_xml = ElementTree.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
        targets = {
            relation.get("Id"): relation.get("Target")
            for relation in relationships_xml.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
        }
        selected_sheet = next(
            (
                sheet
                for sheet in workbook_xml.findall(f".//{{{MAIN_NS}}}sheet")
                if sheet.get("name") == sheet_name
            ),
            None,
        )
        if selected_sheet is None:
            raise ValueError(f'Workbook must contain a "{sheet_name}" sheet.')

        relationship_id = selected_sheet.get(f"{{{REL_NS}}}id")
        target = targets.get(relationship_id)
        if not target:
            raise ValueError(f'Could not locate the "{sheet_name}" worksheet data.')
        worksheet_path = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.normpath(posixpath.join("xl", target))
        )
        worksheet_xml = ElementTree.fromstring(workbook.read(worksheet_path))

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            shared_xml = ElementTree.fromstring(workbook.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(text.text or "" for text in item.findall(f".//{{{MAIN_NS}}}t"))
                for item in shared_xml.findall(f"{{{MAIN_NS}}}si")
            ]

        rows: list[list[str]] = []
        for row in worksheet_xml.findall(f".//{{{MAIN_NS}}}sheetData/{{{MAIN_NS}}}row"):
            cells = row.findall(f"{{{MAIN_NS}}}c")
            values = [""] * (max((column_index(cell.get("r", "")) for cell in cells), default=-1) + 1)
            for cell in cells:
                values[column_index(cell.get("r", ""))] = read_cell_value(cell, shared_strings).strip()
            rows.append(values)

    if not rows:
        raise ValueError(f'"{sheet_name}" sheet is empty.')
    headers = rows[0]
    try:
        claim_column = headers.index("claimId")
    except ValueError as error:
        raise ValueError('The first row must contain a "claimId" column.') from error

    claim_ids = []
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(row):
            continue
        claim_id = row[claim_column] if claim_column < len(row) else ""
        if not claim_id:
            raise ValueError(f"Row {row_number} has no claimId.")
        claim_ids.append(claim_id)
    if not claim_ids:
        raise ValueError(f'"{sheet_name}" sheet contains no claim IDs.')
    if len(set(claim_ids)) != len(claim_ids):
        raise ValueError(f'"{sheet_name}" sheet contains duplicate claim IDs.')
    return claim_ids


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: read_orca_claim_ids.py <workbook.xlsx> <sheet-name>")
    workbook_path = Path(sys.argv[1]).resolve()
    if not workbook_path.is_file():
        raise FileNotFoundError(f"Claim workbook not found: {workbook_path}")
    claim_ids = read_claim_ids(workbook_path, sys.argv[2])
    print(json.dumps(claim_ids))


if __name__ == "__main__":
    main()
