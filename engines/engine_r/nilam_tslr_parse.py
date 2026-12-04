"""Read the urban TSLR extract PDF that Nilam generates (table layout, offline, no network).

The certificate has a header table (District, Taluk, Town, Ward, Block) and one data row per
register entry with 22 fixed columns. A different column count is reported, never guessed.
Tamil text is kept as printed (only the known displaced-vowel-sign repair is applied).
Owner names stay verbatim; nothing is transliterated.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, _ENGINES, os.path.join(_ENGINES, "engine_b"), os.path.join(_ENGINES, "engine_c")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from patta_document_parser import RecordType, normalize_revenue_record  # noqa: E402
from revenue_identity_resolver import (  # noqa: E402
    TenureRegime,
    extract_tngis_ward_letters,
    extract_tngis_ward_village,
)
from nilam_tslr_query import normalize_name  # noqa: E402

SOURCE_CHANNEL = "NILAM_TSLR_PDF"
EXPECTED_COLUMNS = 22
COLUMNS = (
    "sl_no", "street", "survey_field", "sub_division", "old_survey", "municipal_door_no",
    "tenure", "dry_wet_use", "irrigation", "double_crop", "soil_class_and_sort", "tarum", "rate_per_acre",
    "hectare", "are", "square_meter", "assessment_municipal", "assessment_government",
    "municipal_register", "adangal_owners", "how_holding_is_utilised", "remarks",
)

VERIFIED = "VERIFIED"
VERIFIED_WITHOUT_WARD_NAME = "VERIFIED_WITHOUT_WARD_NAME"
MISMATCH = "MISMATCH"
NOT_A_TSLR_TABLE = "NOT_A_TSLR_TABLE"


def _fix(text: Any) -> str:
    return PDFDeterministicExtractor.repair_displaced_tamil_marks(str(text or ""))


def _one_line(text: Any) -> str:
    return re.sub(r"\s+", " ", _fix(text)).strip()


def _glued(text: Any) -> str:
    return re.sub(r"\s+", "", _fix(text))


def _header_from_tables(tables: Sequence[Sequence[Sequence[Any]]]) -> Dict[str, str]:
    for table in tables:
        for row in table:
            joined = " ".join(str(c or "") for c in row)
            if "District:" in joined and "Block:" in joined:
                out: Dict[str, str] = {}
                for cell in row:
                    text = _one_line(cell)
                    m = re.match(r"(District|Taluk|Town|Ward|Block)\s*:\s*(.*)$", text, re.I)
                    if m:
                        out[m.group(1).lower()] = m.group(2).strip()
                return out
    return {}


def _owner_names(cell: Any) -> List[str]:
    text = _one_line(cell)
    parts = [p.strip(" ,;") for p in re.split(r"(?:^|\s)\d{1,2}\s*[.)]\s*", text) if p.strip(" ,;")]
    if not parts and text:
        parts = [text]
    seen: List[str] = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return seen


def _num(text: Any) -> Optional[float]:
    t = str(text or "").replace(",", "").strip()
    if t in ("", "-"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _normalize_old_survey(text: str) -> List[str]:
    out: List[str] = []
    for part in re.split(r"[,;\s]+", text.strip()):
        part = part.strip().upper()
        if not part or part in ("-", "0", "NIL"):
            continue
        part = re.sub(r"^(\d+)\s*-\s*([0-9A-Z]+)$", r"\1/\2", part)
        if part not in out:
            out.append(part)
    return out


def _certificate_meta(text: str) -> Dict[str, Optional[str]]:
    def find(pattern: str) -> Optional[str]:
        m = re.search(pattern, text, re.I)
        return re.sub(r"\s+", " ", m.group(1)).strip() if m else None

    return {
        "digital_signature_date": find(r"DIGITAL SIGNATURE\s*:\s*(\d{2}-\d{2}-\d{4})"),
        "signed_by_designation": find(r"Designation\s*:\s*([^\n]+)"),
        "printed_on": find(r"printed on\s+(\d{2}-\d{2}-\d{4}\s+at\s+\d{2}:\d{2}:\d{2})"),
    }


def parse_tslr_tables(tables: Sequence[Sequence[Sequence[Any]]], text: str = "", *,
                      source_file: str = "") -> Dict[str, Any]:
    """Pure: tables and text in, parsed header, rows and canonical Engine R records out."""
    header = _header_from_tables(tables)
    warnings: List[str] = []
    raw_rows: List[List[Any]] = []
    for table in tables:
        for row in table:
            if row and re.fullmatch(r"\d{1,3}", str(row[0] or "").strip()) and len(row) > 10:
                raw_rows.append(list(row))

    if not header or not raw_rows:
        return {"ok": False, "reason": NOT_A_TSLR_TABLE, "header": header, "rows": [], "records": [],
                "certificate": _certificate_meta(text), "warnings": ["no TSLR header or data row found"]}

    rows: List[Dict[str, Any]] = []
    for raw in raw_rows:
        if len(raw) != EXPECTED_COLUMNS:
            return {"ok": False, "reason": "UNEXPECTED_COLUMN_COUNT", "header": header, "rows": [], "records": [],
                    "certificate": _certificate_meta(text),
                    "warnings": ["data row has %d columns, expected %d; not guessed" % (len(raw), EXPECTED_COLUMNS)]}
        cells = dict(zip(COLUMNS, raw))
        rows.append({
            "sl_no": str(cells["sl_no"]).strip(),
            "street": _one_line(cells["street"]),
            "survey_field": _glued(cells["survey_field"]).upper(),
            "sub_division": _glued(cells["sub_division"]).upper(),
            "old_survey": _glued(cells["old_survey"]).upper(),
            "municipal_door_no": _glued(cells["municipal_door_no"]),
            "tenure": _glued(cells["tenure"]),
            "dry_wet_use": _glued(cells["dry_wet_use"]),
            "soil_class_and_sort": _glued(cells["soil_class_and_sort"]),
            "rate_per_acre": _one_line(cells["rate_per_acre"]),
            "hectare": _num(cells["hectare"]),
            "are": _num(cells["are"]),
            "square_meter": _num(cells["square_meter"]),
            "assessment_government": _one_line(cells["assessment_government"]),
            "owners": _owner_names(cells["adangal_owners"]),
            "how_holding_is_utilised": _glued(cells["how_holding_is_utilised"]),
            "mutation_refs_raw": _glued(cells["remarks"]),
        })

    ward_label = header.get("ward", "")
    ward_letters = extract_tngis_ward_letters(ward_label) or ward_label
    village = extract_tngis_ward_village(ward_label)
    records: List[Dict[str, Any]] = []
    for row in rows:
        classification = " | ".join(x for x in (row["tenure"], row["dry_wet_use"]) if x)
        records.append(normalize_revenue_record({
            "record_type": RecordType.TSLR_EXTRACT,
            "tenure_regime": TenureRegime.URBAN_TSLR,
            "source_channel": SOURCE_CHANNEL,
            "source_file": source_file or None,
            "district": header.get("district", ""),
            "taluk": header.get("taluk", ""),
            "village_or_town": village or header.get("town", ""),
            "ward": ward_letters,
            "block": header.get("block", ""),
            "ts_no": row["survey_field"],
            "ts_subdivision": row["sub_division"],
            "old_survey_numbers": _normalize_old_survey(row["old_survey"]),
            "pattadars": row["owners"],
            "land_classification": classification or None,
            "hectares": row["hectare"],
            "ares": row["are"],
            "sq_meters": row["square_meter"],
            "remarks": row["mutation_refs_raw"] or None,
            "record_found": True,
        }))
    return {"ok": True, "reason": None, "header": header, "rows": rows, "records": records,
            "certificate": _certificate_meta(text), "warnings": warnings}


def parse_nilam_tslr_pdf(pdf_path: str) -> Dict[str, Any]:
    """Read a downloaded TSLR PDF from disk. No network. Returns the same shape as ``parse_tslr_tables``."""
    import pdfplumber

    tables: List[Any] = []
    texts: List[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            try:
                PDFDeterministicExtractor._fix_tamil_combining_glyph_coords(page)
            except Exception:
                pass
            tables.extend(page.extract_tables() or [])
            texts.append(page.extract_text() or "")
    return parse_tslr_tables(tables, "\n".join(texts), source_file=os.path.basename(pdf_path))


def _same_name(a: Any, b: Any) -> bool:
    return normalize_name(str(a or "")) == normalize_name(str(b or ""))


def _same_number(a: Any, b: Any) -> bool:
    ta, tb = str(a or "").strip().upper(), str(b or "").strip().upper()
    if ta.isdigit() and tb.isdigit():
        return int(ta) == int(tb)
    return ta == tb


def verify_tslr_header(parsed: Dict[str, Any], *, names: Optional[Dict[str, Any]] = None,
                       codes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Check that the certificate is for the place we asked for.

    ``names`` and ``codes`` come from the resolver. Every available field is compared; a mismatch
    on any of them is a hard MISMATCH. A ward trusted only by code is reported, not hidden.
    """
    names, codes = names or {}, codes or {}
    header = parsed.get("header") or {}
    if not parsed.get("ok"):
        return {"status": MISMATCH, "checks": [], "mismatches": ["the PDF could not be read as a TSLR extract: %s" % parsed.get("reason")]}
    checks: List[Dict[str, Any]] = []
    mismatches: List[str] = []

    def compare(label: str, expected: Any, found: Any, same) -> None:
        if expected in (None, ""):
            return
        ok = bool(same(expected, found))
        checks.append({"field": label, "expected": str(expected), "found": str(found or ""), "ok": ok})
        if not ok:
            mismatches.append("%s: asked for %s, certificate says %s" % (label, expected, found or "nothing"))

    compare("district", names.get("district"), header.get("district"), _same_name)
    compare("taluk", names.get("taluk"), header.get("taluk"), _same_name)
    compare("town", names.get("town"), header.get("town"), _same_name)
    compare("ward", names.get("ward"), header.get("ward"), _same_name)
    compare("block", codes.get("block"), header.get("block"), _same_number)

    want_survey, want_sub = codes.get("surveyno"), codes.get("subdivno")
    if want_survey not in (None, ""):
        hit = any(_same_number(want_survey, r["survey_field"]) and _same_number(want_sub if want_sub not in (None, "") else "0", r["sub_division"] or "0")
                  for r in parsed.get("rows") or [])
        found = ", ".join("%s/%s" % (r["survey_field"], r["sub_division"] or "0") for r in parsed.get("rows") or [])
        checks.append({"field": "survey/sub-division", "expected": "%s/%s" % (want_survey, want_sub or "0"), "found": found, "ok": hit})
        if not hit:
            mismatches.append("survey/sub-division: asked for %s/%s, certificate has %s" % (want_survey, want_sub or "0", found or "no rows"))

    if mismatches:
        status = MISMATCH
    elif not names.get("ward"):
        status = VERIFIED_WITHOUT_WARD_NAME
    else:
        status = VERIFIED
    return {"status": status, "checks": checks, "mismatches": mismatches}
