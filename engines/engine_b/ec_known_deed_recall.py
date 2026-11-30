"""Known-deed recall: every target and verified PR/parent deed must appear in the ledger."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

CONTRADICTED_NIL = "CONTRADICTED_NIL"
KNOWN_DEED_MISSING = "KNOWN_DEED_MISSING"
RECALL_OK = "FOUND"


def _ws(s: Any) -> str:
    return str(s or "").strip()


def _doc_id(doc_no: Any, year: Any) -> str:
    return f"{_ws(doc_no)}/{_ws(year)}"


def _parse_date(raw: str) -> Optional[datetime]:
    raw = _ws(raw)
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def known_deeds_from_lineage(pr_lineage_deeds: Sequence[Dict[str, Any]] | None) -> List[Dict[str, Any]]:
    """Collect the target deed and every verified PR/parent deed (doc/year/date/sro)."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for i, deed in enumerate(pr_lineage_deeds or []):
        reg = deed.get("registration_particulars") or {}
        d_no = _ws(reg.get("document_number") or deed.get("doc_no"))
        year = _ws(reg.get("registration_year") or deed.get("year"))
        if not d_no or not year:
            continue
        doc_id = _doc_id(d_no, year)
        if doc_id in seen:
            continue
        seen.add(doc_id)
        dates = reg.get("dates") or {}
        raw_date = dates.get("registration_date") or dates.get("execution_date") or deed.get("registration_date") or ""
        role = "TARGET" if i == 0 or deed.get("is_target") or deed.get("role") == "TARGET" else "PR_PARENT"
        # Engine A lists the root first; also honour explicit flags.
        if deed.get("is_root") or str(deed.get("track") or "").upper().startswith("ROOT"):
            role = "TARGET"
        out.append({
            "doc_id": doc_id,
            "doc_no": d_no,
            "year": year,
            "sro_name": _ws(reg.get("sro_name") or deed.get("sro_name")),
            "registration_date": _ws(raw_date),
            "role": role,
        })
    if out and not any(d["role"] == "TARGET" for d in out):
        out[0]["role"] = "TARGET"
    return out


def _ledger_ids(ledger_entries: Iterable[Dict[str, Any]]) -> set:
    ids = set()
    for e in ledger_entries or []:
        reg = e.get("registration_particulars") or {}
        d_id = _ws(reg.get("document_id"))
        if d_id:
            ids.add(d_id)
        d_no, yr = _ws(reg.get("document_number")), _ws(reg.get("registration_year"))
        if d_no and yr:
            ids.add(_doc_id(d_no, yr))
    return ids


def _windows_covering(windows: Sequence[Dict[str, Any]], when: Optional[datetime]) -> List[Dict[str, Any]]:
    if when is None:
        return []
    hit = []
    for w in windows or []:
        s = _parse_date(w.get("date_start") or "")
        e = _parse_date(w.get("date_end") or "")
        if s and e and s <= when <= e:
            hit.append(w)
    return hit


def check_known_deed_recall(
    known_deeds: Sequence[Dict[str, Any]],
    ledger_entries: Sequence[Dict[str, Any]] | None,
    windows: Sequence[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    """
    Returns {ok, findings, contradicted_nil, missing}.

    - A known deed whose date falls in a NIL_VERIFIED window -> CONTRADICTED_NIL
      (the search specification is suspected wrong, not the window as empty).
    - A known deed missing from a certified/matched window that covers its date
      -> KNOWN_DEED_MISSING.
    """
    ids = _ledger_ids(ledger_entries or [])
    findings: List[Dict[str, Any]] = []
    for deed in known_deeds or []:
        doc_id = deed.get("doc_id") or _doc_id(deed.get("doc_no"), deed.get("year"))
        when = _parse_date(deed.get("registration_date") or "")
        covering = _windows_covering(windows or [], when)
        found = doc_id in ids
        status = RECALL_OK if found else KNOWN_DEED_MISSING
        reason = "present in ledger" if found else "not present in the final ledger"
        if not found:
            nils = [w for w in covering if str(w.get("status") or "").upper() in ("NIL_VERIFIED", "NIL")]
            certified = [w for w in covering if str(w.get("status") or "").upper() in (
                "CERTIFIED", "MATCHED", "TAIL_GREW",
            )]
            if nils:
                status = CONTRADICTED_NIL
                reason = (
                    f"known deed {doc_id} falls in NIL window "
                    f"{nils[0].get('date_start')} .. {nils[0].get('date_end')}; "
                    "search specification suspected wrong"
                )
            elif certified:
                reason = (
                    f"known deed {doc_id} is missing from certified window "
                    f"{certified[0].get('date_start')} .. {certified[0].get('date_end')}"
                )
            elif covering:
                reason = (
                    f"known deed {doc_id} not in ledger; covering window status "
                    f"{covering[0].get('status')}"
                )
        findings.append({
            "doc_id": doc_id,
            "role": deed.get("role") or "",
            "registration_date": deed.get("registration_date") or "",
            "sro_name": deed.get("sro_name") or "",
            "status": status,
            "reason": reason,
            "covering_windows": [
                {"date_start": w.get("date_start"), "date_end": w.get("date_end"), "status": w.get("status")}
                for w in covering
            ],
        })
    contradicted = [f for f in findings if f["status"] == CONTRADICTED_NIL]
    missing = [f for f in findings if f["status"] == KNOWN_DEED_MISSING]
    ok = not contradicted and not missing
    return {
        "ok": ok,
        "findings": findings,
        "contradicted_nil": contradicted,
        "missing": missing,
        "blocks_clear": bool(contradicted) or bool(missing),
        "widen_spec": widen_spec_feedback(contradicted, missing),
    }


def blocks_clear(recall: Dict[str, Any] | None) -> bool:
    """A known-deed contradiction or miss blocks any CLEAR verdict."""
    if not recall:
        return False
    if recall.get("blocks_clear"):
        return True
    return bool(recall.get("contradicted_nil") or recall.get("missing"))


def widen_spec_feedback(
    contradicted: Sequence[Dict[str, Any]] | None = None,
    missing: Sequence[Dict[str, Any]] | None = None,
) -> Optional[Dict[str, Any]]:
    """Planner feedback: widen villages / surveys / SROs; not just a warning.

    CONTRADICTED_NIL means the search specification is suspected wrong
    (the deed exists, the NIL window does not). KNOWN_DEED_MISSING in a
    certified window is the same class of coverage failure.
    """
    contradicted = list(contradicted or [])
    missing = list(missing or [])
    if not contradicted and not missing:
        return None
    sros, reasons, doc_ids = [], [], []
    for f in contradicted + missing:
        if f.get("sro_name") and f["sro_name"] not in sros:
            sros.append(f["sro_name"])
        if f.get("doc_id"):
            doc_ids.append(f["doc_id"])
        if f.get("reason") and f["reason"] not in reasons:
            reasons.append(f["reason"])
    return {
        "action": "WIDEN_SEARCH_SPEC",
        "widen_villages": True,
        "widen_surveys": True,
        "widen_sros": True,
        "blocks_clear": True,
        "doc_ids": doc_ids,
        "sros": sros,
        "reason": "; ".join(reasons) or "known-deed recall failed",
        "status": CONTRADICTED_NIL if contradicted else KNOWN_DEED_MISSING,
    }
