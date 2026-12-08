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
        "fail_reasons": fail_reasons,
        "ok": not fail_reasons,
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
        print(
            f"{status} {path.name}: entries={rep['entries']} footer_match={rep['footer_match']} "
            f"sides4={b['exactly_4']} partial={b['partial_1_to_3']} zero={b['zero']} "
            f"unparsed={len(b['unparsed_with_raw'])} core_ok={rep['core_fields']['all_present']}"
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
