#!/usr/bin/env python3
"""Audit EC PDF → JSON conversion fidelity for one or more PDFs / extraction JSONs.

Fails (exit 2) when:
  - footer total_entries_count disagrees with extracted entry count
  - any schedule is UNPARSED with non-empty raw (text present but sides not split)
  - any entry is missing a core table field

Partial sides (1–3) with non-empty raw are reported as WARN (exit 1 if --strict-partial).
Genuine EMPTY_ON_CERTIFICATE / NOT_ON_CERTIFICATE blanks are OK.

Examples:
  python scripts/audit_ec_pdf_json.py path/to/Master_EC.pdf
  python scripts/audit_ec_pdf_json.py path/to/02_pdf_detailed_extraction.json
  python scripts/audit_ec_pdf_json.py --dir path/to/_reconvert_folder
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT / "engines", _ROOT / "engines" / "engine_a", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from pdf_deterministic_extractor import PDFDeterministicExtractor as X  # noqa: E402

SIDES = ("north", "south", "east", "west")
CORE_FIELDS = (
    "document_id",
    "nature_of_deed",
    "registration_date",
    "executants",
    "claimants",
    "has_schedule",
    "survey_raw",
    "extent",
    "village",
    "property_type",
)


def _load_extraction(path: Path) -> Dict[str, Any]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "entries" in data:
            return data
        raise ValueError(f"JSON is not an extraction result with entries: {path}")
    if path.suffix.lower() == ".pdf":
        return X.extract_from_pdf(str(path))
    raise ValueError(f"unsupported file type: {path}")


def _doc_id(entry: Dict[str, Any]) -> str:
    reg = entry.get("registration_particulars") or {}
    return str(reg.get("document_id") or entry.get("document_id") or "").strip()


def _core_missing(entry: Dict[str, Any]) -> List[str]:
    reg = entry.get("registration_particulars") or {}
    dates = reg.get("dates") or {}
    parties = entry.get("parties") or {}
    scheds = entry.get("schedules") or []
    checks = {
        "document_id": bool(_doc_id(entry)),
        "nature_of_deed": bool(str(reg.get("nature_of_deed") or "").strip()),
        "registration_date": bool(str(dates.get("registration_date") or "").strip()),
        "executants": bool(parties.get("executants")),
        "claimants": bool(parties.get("claimants")),
        "has_schedule": bool(scheds),
        "survey_raw": any(str((s.get("survey_number") or {}).get("raw") or "").strip() for s in scheds),
        "extent": any(
            (s.get("extent") or {}).get("raw") or (s.get("extent") or {}).get("sqft") for s in scheds
        ),
        "village": any(str(s.get("village") or "").strip() for s in scheds),
        "property_type": any(str(s.get("property_type") or "").strip() for s in scheds),
    }
    return [k for k, ok in checks.items() if not ok]


def audit_extraction(data: Dict[str, Any], *, source: str = "") -> Dict[str, Any]:
    entries = data.get("entries") or []
    meta = data.get("document_metadata") or {}
    footer_n = meta.get("total_entries_count")
    side_counts: Counter = Counter()
    families: Counter = Counter()
    unparsed: List[Dict[str, Any]] = []
    partial: List[Dict[str, Any]] = []
    empty_ok: List[Dict[str, Any]] = []
    core_miss_rows: List[Dict[str, Any]] = []
    sched_total = 0

    for entry in entries:
        miss = _core_missing(entry)
        if miss:
            core_miss_rows.append({"document_id": _doc_id(entry), "missing": miss})
        for si, sched in enumerate(entry.get("schedules") or []):
            sched_total += 1
            b = sched.get("boundaries") or {}
            fam = str(b.get("layout_family") or "") or "(blank)"
            families[fam] += 1
            sides = sum(1 for k in SIDES if str(b.get(k) or "").strip())
            side_counts[sides] += 1
            raw = str(b.get("raw") or "").strip()
            did = _doc_id(entry)
            if fam == "UNPARSED" and raw:
                unparsed.append({"document_id": did, "schedule": si, "raw": raw[:160]})
            elif sides == 0 and fam in ("EMPTY_ON_CERTIFICATE", "NOT_ON_CERTIFICATE", ""):
                empty_ok.append({"document_id": did, "schedule": si, "family": fam, "raw": raw[:80]})
            elif 0 < sides < 4 and raw:
                partial.append(
                    {
                        "document_id": did,
                        "schedule": si,
                        "sides": sides,
                        "family": fam,
                        "raw": raw[:160],
                    }
                )
            elif sides == 0 and raw:
                # Non-empty raw but zero sides and not labeled empty → treat as unparsed-class fail
                unparsed.append({"document_id": did, "schedule": si, "raw": raw[:160], "note": "zero_sides_with_raw"})

    footer_ok = footer_n is None or int(footer_n) == len(entries)
    fail_reasons = []
    if not data.get("success", True) and data.get("error"):
        fail_reasons.append(f"extract_error:{data.get('error')}")
    if not footer_ok:
        fail_reasons.append(f"footer_mismatch:footer={footer_n} extracted={len(entries)}")
    if unparsed:
        fail_reasons.append(f"unparsed_with_raw:{len(unparsed)}")
    if core_miss_rows:
        fail_reasons.append(f"core_fields_missing_rows:{len(core_miss_rows)}")

    coverage = _field_coverage(entries)
    # Hard fail only when remarks clearly name a Flat/Door *number* that stayed empty,
    # or Tamil party names still carry orphan vowel-sign garble at scale.
    if coverage["remarks_flat_miss"] > 0:
        fail_reasons.append(f"remarks_flat_not_structured:{coverage['remarks_flat_miss']}")
    if coverage["remarks_door_miss"] > 0:
        fail_reasons.append(f"remarks_door_not_structured:{coverage['remarks_door_miss']}")
    if coverage["tamil_orphan_vowel_parties"] > max(2, int(0.05 * max(1, coverage["party_name_samples"]))):
        fail_reasons.append(
            f"tamil_orphan_vowels:{coverage['tamil_orphan_vowel_parties']}/{coverage['party_name_samples']}"
        )
    # Soft municipal cue misses are reported in coverage only (not hard fail) — clerks
    # often write partial numbers; facets are best-effort.

    return {
        "source": source,
        "success": data.get("success", True),
        "error": data.get("error"),
        "entries": len(entries),
        "schedules": sched_total,
        "footer_total_entries_count": footer_n,
        "footer_match": footer_ok,
        "boundaries": {
            "exactly_4": side_counts[4],
            "partial_1_to_3": sum(side_counts[i] for i in (1, 2, 3)),
            "zero": side_counts[0],
            "by_family": dict(families),
            "unparsed_with_raw": unparsed,
            "partial_with_raw": partial,
            "empty_on_certificate_or_missing": empty_ok,
        },
        "core_fields": {
            "rows_missing_any": core_miss_rows,
            "all_present": not core_miss_rows,
        },
        "coverage": coverage,
        "fail_reasons": fail_reasons,
        "ok": not fail_reasons,
    }


def _filled(v: Any) -> bool:
    s = str(v or "").strip()
    return bool(s) and s not in ("-", "0", "None", "none")


def _field_coverage(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts used by the conversion audit gate (Market Value / remarks / flat / door / Tamil)."""
    import re

    market_numeric = 0
    market_captured = 0  # includes literal '-' printed on the certificate
    sched_rem = 0
    doc_rem = 0
    flat = floor = door = building = 0
    remarks_flat_cue = remarks_flat_miss = 0
    remarks_door_cue = remarks_door_miss = 0
    facet_tax = facet_eb = facet_water = facet_uds = facet_schedules = 0
    tax_cue_miss = eb_cue_miss = water_cue_miss = 0
    orphan = 0
    party_samples = 0
    # Orphan pre-base vowel not attached to a preceding consonant (visual-order leftover).
    orphan_re = re.compile(r"(?<![\u0B95-\u0BB9])[\u0BC6\u0BC7\u0BC8][\u0B95-\u0BB9]")
    flat_no_cue = re.compile(
        r"(?i)(?:Flat\s*No\.?\s*:?\s*[0-9A-Za-z]|"
        r"அடுக்குமாடி(?:க்|\s*குடியிருப்பு)?\s*(?:எண்|நெ|நம்பர்)\s*:?\s*[0-9A-Za-z\u0B80-\u0BFF])"
    )
    door_no_cue = re.compile(
        r"(?i)(?:(?:New\s+|Old\s+)?Door\s*No\.?\s*:?\s*[0-9A-Za-z]|"
        r"கதவு\s*(?:எண்|நெ|நம்பர்)\s*:?\s*[0-9A-Za-z])"
    )
    for entry in entries:
        fin = entry.get("financials") or {}
        mraw = str(fin.get("market_value_raw") or "").strip()
        if mraw:
            market_captured += 1
        if _filled(mraw):
            market_numeric += 1
        if _filled(entry.get("document_remarks")):
            doc_rem += 1
        parties = entry.get("parties") or {}
        for role in ("executants", "claimants"):
            for p in parties.get(role) or []:
                text = ""
                if isinstance(p, dict):
                    text = str(p.get("raw") or p.get("name") or "")
                else:
                    text = str(p)
                if not text.strip():
                    continue
                party_samples += 1
                if orphan_re.search(text):
                    orphan += 1
        for sched in entry.get("schedules") or []:
            rem = str(sched.get("schedule_remarks_full") or "")
            if _filled(rem):
                sched_rem += 1
            if _filled(sched.get("flat_no")):
                flat += 1
            if _filled(sched.get("floor_no")):
                floor += 1
            if _filled(sched.get("door_no")) or _filled(sched.get("new_door_no")) or _filled(sched.get("old_door_no")):
                door += 1
            if _filled(sched.get("apartment_name")) or _filled(sched.get("building_block")):
                building += 1
            if flat_no_cue.search(rem):
                remarks_flat_cue += 1
                if not _filled(sched.get("flat_no")):
                    remarks_flat_miss += 1
            if door_no_cue.search(rem):
                remarks_door_cue += 1
                if not (
                    _filled(sched.get("door_no"))
                    or _filled(sched.get("new_door_no"))
                    or _filled(sched.get("old_door_no"))
                ):
                    remarks_door_miss += 1
            facets = sched.get("remarks_facets") if isinstance(sched.get("remarks_facets"), dict) else {}
            if facets:
                facet_schedules += 1
            mun = facets.get("municipal") or {}
            ten = facets.get("tenure_extent") or {}

            def _has_facet(group: Dict[str, Any], key: str) -> bool:
                cell = (group or {}).get(key)
                return isinstance(cell, dict) and bool(str(cell.get("value") or "").strip())

            if _has_facet(mun, "property_tax_or_assessment") or _has_facet(mun, "assessment_new"):
                facet_tax += 1
            elif re.search(r"(?i)Assessment\s*No|Property\s*Tax", rem):
                tax_cue_miss += 1
            if _has_facet(mun, "eb_service_no"):
                facet_eb += 1
            elif re.search(r"(?i)E\.?\s*B\.?\s*Sc|Electric(?:ity)?\s*(?:Service|Connection)", rem):
                eb_cue_miss += 1
            if _has_facet(mun, "water_tap") or _has_facet(mun, "water_tap_new"):
                facet_water += 1
            elif re.search(r"(?i)Water\s*Tap", rem):
                water_cue_miss += 1
            if _has_facet(ten, "uds_sqft") or _has_facet(ten, "share_fraction"):
                facet_uds += 1
    return {
        "market_value": market_numeric,
        "market_value_captured": market_captured,
        "schedule_remarks": sched_rem,
        "document_remarks": doc_rem,
        "flat": flat,
        "floor": floor,
        "door": door,
        "building": building,
        "remarks_flat_cue": remarks_flat_cue,
        "remarks_flat_miss": remarks_flat_miss,
        "remarks_door_cue": remarks_door_cue,
        "remarks_door_miss": remarks_door_miss,
        "facet_schedules": facet_schedules,
        "facet_tax": facet_tax,
        "facet_eb": facet_eb,
        "facet_water": facet_water,
        "facet_uds": facet_uds,
        "tax_cue_miss": tax_cue_miss,
        "eb_cue_miss": eb_cue_miss,
        "water_cue_miss": water_cue_miss,
        "tamil_orphan_vowel_parties": orphan,
        "party_name_samples": party_samples,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="*", help="PDF or extraction JSON paths")
    ap.add_argument("--dir", type=str, default="", help="Audit all *extraction*.json under this folder")
    ap.add_argument("--strict-partial", action="store_true", help="Also fail when partial sides remain")
    ap.add_argument("--json-out", type=str, default="", help="Write full audit JSON here")
    args = ap.parse_args(argv)

    targets: List[Path] = [Path(p) for p in args.paths]
    if args.dir:
        d = Path(args.dir)
        targets.extend(sorted(d.rglob("*extraction*.json")))
        targets.extend(sorted(d.glob("*.pdf")))
    if not targets:
        ap.error("provide paths and/or --dir")

    reports = []
    worst = 0  # 0 ok, 1 warn, 2 fail
    for path in targets:
        if not path.is_file():
            print(f"SKIP missing {path}")
            continue
        try:
            data = _load_extraction(path)
        except Exception as exc:  # noqa: BLE001 — audit surface
            print(f"FAIL {path}: load/extract error: {exc}")
            worst = 2
            reports.append({"source": str(path), "ok": False, "fail_reasons": [str(exc)]})
            continue
        rep = audit_extraction(data, source=str(path))
        reports.append(rep)
        status = "OK"
        if not rep["ok"]:
            status = "FAIL"
            worst = 2
        elif args.strict_partial and rep["boundaries"]["partial_with_raw"]:
            status = "WARN-STRICT"
            worst = max(worst, 1)
        elif rep["boundaries"]["partial_with_raw"]:
            status = "OK-WITH-PARTIAL"
            worst = max(worst, 0 if worst == 2 else worst)
        b = rep["boundaries"]
        cov = rep.get("coverage") or {}
        print(
            f"{status} {path.name}: entries={rep['entries']} footer_match={rep['footer_match']} "
            f"sides4={b['exactly_4']} partial={b['partial_1_to_3']} zero={b['zero']} "
            f"unparsed={len(b['unparsed_with_raw'])} core_ok={rep['core_fields']['all_present']}"
        )
        if cov:
            print(
                f"  coverage: market={cov.get('market_value')}/{cov.get('market_value_captured')} "
                f"sched_rem={cov.get('schedule_remarks')} "
                f"doc_rem={cov.get('document_remarks')} flat={cov.get('flat')} floor={cov.get('floor')} "
                f"door={cov.get('door')} building={cov.get('building')} "
                f"facets={cov.get('facet_schedules')} tax={cov.get('facet_tax')} "
                f"eb={cov.get('facet_eb')} water={cov.get('facet_water')} uds={cov.get('facet_uds')} "
                f"tamil_orphan={cov.get('tamil_orphan_vowel_parties')}/{cov.get('party_name_samples')}"
            )
        if rep["fail_reasons"]:
            print("  fail:", "; ".join(rep["fail_reasons"]))
        if b["partial_with_raw"][:5]:
            for p in b["partial_with_raw"][:5]:
                print(f"  partial {p['document_id']} sides={p['sides']} fam={p['family']}")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", args.json_out)

    return worst if worst else 0


if __name__ == "__main__":
    sys.exit(main())
