"""Customer-facing Preliminary Title Scrutiny Report (HTML).

Produces a clean, self-contained, offline HTML5 report written in plain advocate
prose with legitimate legal citations only (document number, date, official
Sub-Registrar's Office name, book/volume/page where on record).

Strict separation from the internal technical audit trail (``Title_Tree.html``):
  - Never emits internal QA / verification metrics, graph counts, matching-basis
    explanations, EC serial numbers, PDF filenames/page numbers, provenance badges,
    or raw engine enums / developer tokens.
  - All Tamil strings are passed through ``repair_displaced_tamil_marks`` so combining
    vowel-sign ordering is clean without altering already-normalized Unicode Tamil.
  - All SRO and district names are expanded to full official Tamil Nadu
    Registration Department names via ``engines/sro_official_names.py``.
  - Zero JavaScript, zero CDN links, zero external URLs.
"""
from __future__ import annotations

import html
import os
import re
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, _ENGINES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from sro_official_names import (  # noqa: E402
    official_district_name,
    official_sro_full,
    official_sro_short,
)

# ----------------------------------------------------------------------------------------
# text / date / formatting helpers
# ----------------------------------------------------------------------------------------
_MONTH_MAP = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
    "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}
_MONTH_NAMES = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_EMPTY_MARKERS = {"", "-", "--", "n/a", "na", "nil", "none", "null", "unknown"}


def _tamil(text: Any) -> str:
    if text is None:
        return ""
    s = PDFDeterministicExtractor.repair_displaced_tamil_marks(str(text))
    return re.sub(r"\s+", " ", s).strip()


def _clean(text: Any) -> Optional[str]:
    s = _tamil(text)
    if not s or s.lower() in _EMPTY_MARKERS:
        return None
    return s


def _esc(val: Any) -> str:
    return html.escape(_tamil(val), quote=True)


def _fmt_doc_prose(doc_id: str) -> str:
    """Format '1579/2021' -> '1579 of 2021' for formal legal prose."""
    s = _tamil(doc_id)
    m = re.match(r"^(\d+)\s*/\s*(\d{4})$", s)
    return f"{m.group(1)} of {m.group(2)}" if m else s


def _fmt_date_dmy(raw: Optional[str], date_iso: Optional[str] = None) -> Optional[str]:
    """Format a registration date cleanly as DD-MM-YYYY (e.g. '27-04-1983')."""
    if date_iso and re.match(r"^\d{4}-\d{2}-\d{2}$", str(date_iso)):
        y, m, d = str(date_iso).split("-")
        return f"{d}-{m}-{y}"
    s = _clean(raw)
    if not s:
        return None
    m = re.match(r"^(\d{1,2})[-/ ]([A-Za-z]{3,9})[-/ ](\d{4})$", s)
    if m:
        mon = _MONTH_MAP.get(m.group(2)[:3].lower())
        if mon:
            return f"{int(m.group(1)):02d}-{mon}-{m.group(3)}"
    m2 = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$", s)
    if m2:
        return f"{int(m2.group(1)):02d}-{int(m2.group(2)):02d}-{m2.group(3)}"
    return s


def _fmt_report_date(audit: Dict[str, Any]) -> str:
    """Return human-readable report date such as '03 December 2026'."""
    for key in ("generated_at", "timestamp", "report_date"):
        val = audit.get(key)
        if not val:
            continue
        s = str(val).strip()
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12:
                return f"{d:02d} {_MONTH_NAMES[mo]} {y}"
    now = datetime.now()
    return f"{now.day:02d} {_MONTH_NAMES[now.month]} {now.year}"


def _join_names(names: Sequence[str], *, fallback: str = "the party on record") -> str:
    cleaned = [n for n in (_clean(x) for x in (names or [])) if n]
    if not cleaned:
        return fallback
    if len(cleaned) == 1:
        return cleaned[0]
    if len(cleaned) == 2:
        return f"{cleaned[0]} and {cleaned[1]}"
    return ", ".join(cleaned[:-1]) + f", and {cleaned[-1]}"


def _fmt_sqft(sqft: Any) -> Optional[str]:
    try:
        v = float(sqft)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    if abs(v - round(v)) < 0.05:
        return f"{int(round(v)):,} sq. ft."
    return f"{v:,.2f} sq. ft."


def _deed_noun_and_verb(nature: Optional[str]) -> Tuple[str, str]:
    """Return (formal deed noun, past-tense conveyancing verb) for narrative prose."""
    low = (_clean(nature) or "").lower()
    if "sale" in low or "conveyance" in low:
        return ("Sale Deed", "sold")
    if "settlement" in low:
        return ("Settlement Deed", "settled")
    if "gift" in low:
        return ("Gift Deed", "gifted")
    if "partition" in low:
        return ("Partition Deed", "partitioned")
    if "release" in low:
        return ("Release Deed", "released")
    if "exchange" in low:
        return ("Exchange Deed", "exchanged")
    if "will" in low:
        return ("Will", "bequeathed")
    if "rectif" in low:
        return ("Rectification Deed", "rectified")
    if "cancel" in low:
        return ("Cancellation Deed", "cancelled")
    return ("Registered Deed", "conveyed")


def _encumbrance_phrase(nature: Optional[str]) -> str:
    low = (_clean(nature) or "").lower()
    if "deposit of title" in low or "modtd" in low or "memorandum" in low:
        return "a mortgage by deposit of title deeds (equitable mortgage)"
    if "simple mortgage" in low:
        return "a simple mortgage"
    if "mortgage" in low or "hypothecation" in low:
        return "a mortgage"
    if "lease" in low:
        return "a registered lease"
    if "agreement" in low:
        return "a registered sale agreement"
    if "attachment" in low:
        return "an attachment"
    return "an encumbrance"


def _amount_value(fin: Optional[Dict[str, Any]]) -> Optional[str]:
    if not fin:
        return None
    return _clean(fin.get("consideration_value_raw")) or _clean(fin.get("market_value_raw"))


def _book_vol_page_prose(reg: Optional[Dict[str, Any]]) -> str:
    if not reg:
        return ""
    parts: List[str] = []
    if _clean(reg.get("book_no")):
        parts.append(f"Book {_clean(reg.get('book_no'))}")
    if _clean(reg.get("volume_no")):
        parts.append(f"Volume {_clean(reg.get('volume_no'))}")
    if _clean(reg.get("page_no")):
        parts.append(f"Page {_clean(reg.get('page_no'))}")
    return ", ".join(parts)


def _node_sro_full(node: Dict[str, Any], fallback_sro: str = "") -> str:
    reg = node.get("registration") or {}
    raw = _clean(reg.get("sro_name")) or _clean(fallback_sro) or ""
    return official_sro_full(raw) if raw else ""


def _node_sro_short(node: Dict[str, Any], fallback_sro: str = "") -> str:
    reg = node.get("registration") or {}
    raw = _clean(reg.get("sro_name")) or _clean(fallback_sro) or ""
    return official_sro_short(raw) if raw else ""


# ----------------------------------------------------------------------------------------
# opinion, observations & requisitions (strictly plain English)
# ----------------------------------------------------------------------------------------
def _opinion_summary(
    audit: Dict[str, Any],
    nodes_by_id: Dict[str, Dict[str, Any]],
    target_doc: str,
    sro_full: str,
) -> Tuple[str, str, str, List[str]]:
    """Return (css_tone, short_heading, lead_sentence, plain_conditions)."""
    risk = str(audit.get("overall_title_risk") or "").upper()
    if risk == "CLEAR":
        tone = "clear"
        heading = "Clear Title"
        lead = (
            "Based on the registered records examined, the title to the property appears clear "
            "and marketable, with no subsisting encumbrances on record."
        )
    elif risk == "CONDITIONAL_CLEAR":
        tone = "conditional"
        heading = "Conditionally Clear"
        lead = "The title is conditionally clear, subject to the conditions below."
    elif risk in ("ADVERSE", "HIGH_RISK", "DEFECTIVE"):
        tone = "adverse"
        heading = "Adverse — Resolution Required"
        lead = (
            "Material title defects or adverse entries appear on record. The issues set out "
            "below must be resolved before proceeding with any transaction."
        )
    else:
        tone = "pending"
        heading = "Preliminary — Further Verification Required"
        lead = (
            "A conclusive title opinion cannot be issued on the present records alone. "
            "The points below must be verified and cleared before proceeding."
        )

    conditions: List[str] = []

    # 1. Active mortgages / encumbrances
    for m in audit.get("active_encumbrances") or []:
        did = str(m.get("mortgage_document_id") or "")
        node = nodes_by_id.get(did) or {}
        lender = _join_names(m.get("lender") or node.get("claimants") or [], fallback="the lending institution")
        amt = _amount_value(node.get("financials")) or _clean(m.get("consideration_value_raw")) or _clean(m.get("market_value_raw"))
        amt_txt = f" for {amt}" if amt else ""
        conditions.append(
            f"Obtain a registered discharge receipt and release of original title deeds from "
            f"{lender} in respect of Document No. {_fmt_doc_prose(did)}{amt_txt}."
        )

    # 2. Cancellations / rectifications affecting the chain
    for node in nodes_by_id.values():
        if node.get("role") in ("CANCELLATION", "RECTIFICATION"):
            did = node.get("document_id", "")
            kind_lbl = "cancellation deed" if node.get("role") == "CANCELLATION" else "rectification deed"
            conditions.append(
                f"Examine the registered {kind_lbl}, Document No. {_fmt_doc_prose(did)}, and obtain "
                f"an independent legal confirmation of its effect on the chain of title."
            )

    # 3. Post-target conveyances / adverse events (other than mortgages already listed above)
    active_ids = {str(m.get("mortgage_document_id") or "") for m in (audit.get("active_encumbrances") or [])}
    for node in nodes_by_id.values():
        did = node.get("document_id", "")
        if did in active_ids:
            continue
        if node.get("role") == "COLLATERAL_CONVEYANCE" and node.get("timing_vs_target") == "AFTER_TARGET":
            conditions.append(
                f"Verify Document No. {_fmt_doc_prose(did)} (a subsequent conveyance registered after "
                f"the latest title deed) to confirm that the seller's title has not been alienated."
            )

    # 4. Unreadable / rejected survey numbers
    for node in sorted(nodes_by_id.values(), key=lambda x: x.get("document_id", "")):
        if node.get("survey_number_status") == "LABEL_REJECTED" or "SURVEY_LABEL_REJECTED" in (node.get("flags") or []):
            did = node.get("document_id", "")
            office_txt = f" at the {sro_full}" if sro_full else " at the Sub-Registrar's Office"
            conditions.append(
                f"Confirm the survey number recorded under Document No. {_fmt_doc_prose(did)} by "
                f"inspecting the certified copy{office_txt}."
            )

    # 5. Missing earlier parent deed cited by earliest deed on record
    for node in nodes_by_id.values():
        if node.get("evidence_status") == "CITED_NOT_ON_RECORD":
            did = node.get("document_id", "")
            conditions.append(
                f"Obtain and verify the earlier prior deed, Document No. {_fmt_doc_prose(did)}, "
                f"referenced in the chain of title."
            )

    # 6. Coverage gap / incomplete search period (plain English, never enum names)
    cov_verdict = str((audit.get("coverage_assessment") or {}).get("coverage_verdict") or "").upper()
    if cov_verdict and cov_verdict not in ("COMPLETE", "COMPLETE_WITHIN_POLICY"):
        conditions.append(
            "Obtain a complete, continuous Encumbrance Certificate covering the full search period "
            "up to the date of registration so that no intervening entries are missed."
        )

    # Deduplicate while preserving order
    seen = set()
    uniq: List[str] = []
    for c in conditions:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return tone, heading, lead, uniq


def _build_chain_narrative(
    chain_ids: Sequence[str],
    nodes_by_id: Dict[str, Dict[str, Any]],
    fallback_sro: str,
) -> List[str]:
    """Build connected advocate prose paragraphs describing the chain of title."""
    recorded: List[Dict[str, Any]] = []
    cited_unrecorded: List[str] = []
    for cid in chain_ids:
        n = nodes_by_id.get(cid)
        if not n:
            continue
        if n.get("evidence_status") == "ON_RECORD":
            recorded.append(n)
        else:
            cited_unrecorded.append(cid)

    paragraphs: List[str] = []
    if not recorded:
        paragraphs.append(
            "No registered conveyance deeds were available in the records examined to establish a chain of title."
        )
        return paragraphs

    sentences: List[str] = []
    prev_sro_full = ""
    for idx, n in enumerate(recorded):
        did = _fmt_doc_prose(n.get("document_id", ""))
        deed_noun, verb = _deed_noun_and_verb(n.get("nature"))
        execs = _join_names(n.get("executants") or [], fallback="the prior owner")
        claims = _join_names(n.get("claimants") or [], fallback="the transferee")
        dt = _fmt_date_dmy(n.get("registration_date_raw"), n.get("date_iso"))
        date_part = f", dated {dt}" if dt else ""
        sro_f = _node_sro_full(n, fallback_sro)
        if sro_f:
            if prev_sro_full and sro_f == prev_sro_full:
                sro_part = ", at the same office"
            else:
                sro_part = f", registered at the {sro_f}"
            prev_sro_full = sro_f
        else:
            sro_part = ""
        bvp = _book_vol_page_prose(n.get("registration"))
        bvp_part = f" ({bvp})" if bvp else ""
        con_val = _clean((n.get("financials") or {}).get("consideration_value_raw"))
        con_part = f" for a consideration of {con_val}" if con_val else ""

        if idx == 0:
            sentences.append(
                f"The property was originally held by {execs}, who {verb} it to {claims} under "
                f"registered {deed_noun} No. {did}{date_part}{sro_part}{bvp_part}{con_part}."
            )
        else:
            sentences.append(
                f"{execs} subsequently {verb} the property to {claims} under registered "
                f"{deed_noun} No. {did}{date_part}{sro_part}{bvp_part}{con_part}."
            )

    paragraphs.append(" ".join(sentences))

    # Evolution / subdivision note across chain if parent & target extents or plot/building changed
    if len(recorded) >= 2:
        first_n, last_n = recorded[0], recorded[-1]
        first_ext = first_n.get("extent_sqft")
        last_ext = last_n.get("extent_sqft")
        change_bits: List[str] = []
        if first_ext and last_ext and abs(float(first_ext) - float(last_ext)) > 1.0:
            if float(last_ext) < float(first_ext):
                change_bits.append(
                    f"the larger parent land of {_fmt_sqft(first_ext)} was subdivided and the "
                    f"present parcel measures {_fmt_sqft(last_ext)}"
                )
            else:
                change_bits.append(
                    f"the recorded extent changed from {_fmt_sqft(first_ext)} to {_fmt_sqft(last_ext)}"
                )
        if not _clean(first_n.get("plot")) and _clean(last_n.get("plot")):
            change_bits.append(f"Plot No. {_clean(last_n.get('plot'))} was carved out from the parent tract")
        last_ptype = (_clean((last_n.get("location") or {}).get("property_type")) or "").lower()
        first_ptype = (_clean((first_n.get("location") or {}).get("property_type")) or "").lower()
        if "building" in last_ptype and "building" not in first_ptype:
            change_bits.append("a building was constructed on the plot")
        if change_bits:
            first_yr = (first_n.get("document_id") or "").split("/")[-1]
            last_yr = (last_n.get("document_id") or "").split("/")[-1]
            span = f"Between the {first_yr} and {last_yr} conveyances, " if first_yr and last_yr else "Across the chain of title, "
            joined = "; ".join(change_bits)
            paragraphs.append(span + joined + ".")

    if cited_unrecorded:
        cited_list = ", ".join(f"Document No. {_fmt_doc_prose(c)}" for c in cited_unrecorded)
        paragraphs.append(
            f"The earliest conveyance examined also refers to an earlier prior deed ({cited_list}), "
            f"which falls outside the search records currently examined."
        )

    return paragraphs


def _build_encumbrances_prose(
    audit: Dict[str, Any],
    nodes_by_id: Dict[str, Dict[str, Any]],
    edges: Sequence[Dict[str, Any]],
    fallback_sro: str,
) -> Tuple[List[str], List[str]]:
    """Return (active_encumbrance_paragraphs, discharged_encumbrance_paragraphs)."""
    active_paras: List[str] = []
    discharged_paras: List[str] = []

    # Map encumbrance doc -> discharging doc(s)
    discharged_by: Dict[str, List[str]] = {}
    for e in edges or []:
        if e.get("edge_type") == "DISCHARGES":
            discharged_by.setdefault(e.get("to", ""), []).append(e.get("from", ""))

    seen_active = set()
    for m in audit.get("active_encumbrances") or []:
        did = str(m.get("mortgage_document_id") or "")
        if not did or did in seen_active:
            continue
        seen_active.add(did)
        node = nodes_by_id.get(did) or {}
        mortgagor = _join_names(m.get("mortgagor") or node.get("executants") or [], fallback="The owner")
        lender = _join_names(m.get("lender") or node.get("claimants") or [], fallback="the lending institution")
        enc_phrase = _encumbrance_phrase(m.get("nature") or node.get("nature"))
        amt = _amount_value(node.get("financials")) or _clean(m.get("consideration_value_raw")) or _clean(m.get("market_value_raw"))
        amt_part = f" for {amt}" if amt else " for an amount not stated in the registered extract"
        dt = _fmt_date_dmy(m.get("registration_date") or node.get("registration_date_raw"), node.get("date_iso"))
        date_part = f", dated {dt}" if dt else ""
        sro_f = _node_sro_full(node, fallback_sro)
        sro_part = f", registered at the {sro_f}" if sro_f else ""
        active_paras.append(
            f"{mortgagor} has created {enc_phrase} in favour of {lender}{amt_part}, "
            f"vide Document No. {_fmt_doc_prose(did)}{date_part}{sro_part}. "
            f"This encumbrance remains outstanding and undischarged as on the date of this report."
        )

    for m in audit.get("discharged_encumbrances") or []:
        did = str(m.get("mortgage_document_id") or "")
        if not did or did in seen_active:
            continue
        node = nodes_by_id.get(did) or {}
        mortgagor = _join_names(m.get("mortgagor") or node.get("executants") or [], fallback="The owner")
        lender = _join_names(m.get("lender") or node.get("claimants") or [], fallback="the lending institution")
        amt = _amount_value(node.get("financials")) or _clean(m.get("consideration_value_raw")) or _clean(m.get("market_value_raw"))
        amt_part = f" ({amt})" if amt else ""
        receipts = discharged_by.get(did) or []
        if not receipts and m.get("discharge_document_id"):
            receipts = [str(m["discharge_document_id"])]
        if receipts:
            rec_parts = []
            for r_id in receipts:
                rn = nodes_by_id.get(r_id) or {}
                rdt = _fmt_date_dmy(rn.get("registration_date_raw"), rn.get("date_iso"))
                rec_parts.append(f"Document No. {_fmt_doc_prose(r_id)}" + (f" dated {rdt}" if rdt else ""))
            rec_txt = f", duly discharged vide {', '.join(rec_parts)}"
        else:
            rec_txt = ", which stands discharged on record"
        discharged_paras.append(
            f"A prior encumbrance created by {mortgagor} in favour of {lender}{amt_part} "
            f"vide Document No. {_fmt_doc_prose(did)}{rec_txt}."
        )

    return active_paras, discharged_paras


def _build_observations_and_requisitions(
    audit: Dict[str, Any],
    tree: Dict[str, Any],
    nodes_by_id: Dict[str, Dict[str, Any]],
    target_doc: str,
    fallback_sro: str,
) -> Tuple[List[str], List[str]]:
    """Return (observation_bullets, numbered_requisitions) in plain client language."""
    observations: List[str] = []
    requisitions: List[str] = []

    target_node = nodes_by_id.get(target_doc) or {}
    sro_f = _node_sro_full(target_node, fallback_sro)
    office_phrase = f"the {sro_f}" if sro_f else "the Sub-Registrar's Office"

    # 1. Current owner standing
    owners = _join_names(target_node.get("claimants") or [], fallback="")
    dt = _fmt_date_dmy(target_node.get("registration_date_raw"), target_node.get("date_iso"))
    if owners:
        observations.append(
            f"Current registered ownership vests with {owners} under Document No. "
            f"{_fmt_doc_prose(target_doc)}" + (f" dated {dt}." if dt else ".")
        )

    # 2. Active encumbrances
    active = audit.get("active_encumbrances") or []
    if active:
        docs_desc = []
        for m in active:
            did = str(m.get("mortgage_document_id") or "")
            node = nodes_by_id.get(did) or {}
            amt = _amount_value(node.get("financials")) or _clean(m.get("consideration_value_raw")) or _clean(m.get("market_value_raw"))
            lender = _join_names(m.get("lender") or node.get("claimants") or [], fallback="the lender")
            docs_desc.append(f"Document No. {_fmt_doc_prose(did)} ({lender}" + (f", {amt}" if amt else "") + ")")
            requisitions.append(
                f"Obtain a loan closure letter and no-objection certificate from {lender}, "
                f"have a registered Discharge Receipt / Memorandum of Release executed at {office_phrase} "
                f"cancelling Document No. {_fmt_doc_prose(did)}" + (f" ({amt})" if amt else "")
                + ", and collect all original title deeds held by the lender."
            )
        plural = "mortgages remain" if len(active) > 1 else "mortgage remains"
        observations.append(
            f"{len(active)} subsisting {plural} undischarged on record: {'; '.join(docs_desc)}."
        )
    else:
        observations.append("No subsisting mortgages or encumbrances were found on record.")

    # 3. Unreadable / label-rejected survey numbers
    for node in sorted(nodes_by_id.values(), key=lambda x: x.get("document_id", "")):
        if node.get("survey_number_status") == "LABEL_REJECTED" or "SURVEY_LABEL_REJECTED" in (node.get("flags") or []):
            did = node.get("document_id", "")
            observations.append(
                f"The survey number recorded against Document No. {_fmt_doc_prose(did)} could not be "
                f"read from the source extract and requires manual confirmation."
            )
            requisitions.append(
                f"Inspect the certified copy of Document No. {_fmt_doc_prose(did)} at {office_phrase} "
                f"to confirm the exact survey and subdivision number recorded in its schedule."
            )

    # 4. Cancellations / rectifications / subsequent conveyances
    active_ids = {str(m.get("mortgage_document_id") or "") for m in active}
    for node in sorted(nodes_by_id.values(), key=lambda x: x.get("document_id", "")):
        did = node.get("document_id", "")
        role = node.get("role")
        if role == "CANCELLATION":
            observations.append(
                f"A cancellation deed (Document No. {_fmt_doc_prose(did)}) appears on record affecting "
                f"the property chain."
            )
            requisitions.append(
                f"Obtain a certified copy of Cancellation Deed No. {_fmt_doc_prose(did)} and confirm "
                f"that the title remains valid and unencumbered before proceeding."
            )
        elif role == "RECTIFICATION":
            observations.append(
                f"A rectification deed (Document No. {_fmt_doc_prose(did)}) was registered affecting "
                f"particulars of a prior deed in the chain."
            )
            requisitions.append(
                f"Verify Rectification Deed No. {_fmt_doc_prose(did)} alongside the original deed to "
                f"confirm the corrected property description and boundaries."
            )
        elif role == "COLLATERAL_CONVEYANCE" and did not in active_ids and node.get("timing_vs_target") == "AFTER_TARGET":
            observations.append(
                f"A subsequent conveyance (Document No. {_fmt_doc_prose(did)}) was registered after "
                f"Document No. {_fmt_doc_prose(target_doc)}."
            )
            requisitions.append(
                f"Verify Document No. {_fmt_doc_prose(did)} at {office_phrase} to confirm whether "
                f"any portion of the subject property has been transferred subsequently."
            )

    # 5. Missing earlier parent deed
    for node in sorted(nodes_by_id.values(), key=lambda x: x.get("document_id", "")):
        if node.get("evidence_status") == "CITED_NOT_ON_RECORD":
            did = node.get("document_id", "")
            observations.append(
                f"An earlier prior deed referenced in the chain (Document No. {_fmt_doc_prose(did)}) "
                f"was not included in the records examined."
            )
            requisitions.append(
                f"Obtain and inspect a certified copy of prior Document No. {_fmt_doc_prose(did)} to "
                f"verify the earlier root of title."
            )

    # 5b. Prior deeds fetched but kept without Delta EC (older than 30y + 3 transfers), or legacy prune notes
    pruning = audit.get("pr_pruning_summary") if isinstance(audit.get("pr_pruning_summary"), dict) else {}
    pruned_list = pruning.get("pruned_pr_deeds") or []
    kept_no_delta = [
        str(p.get("doc_id") or "")
        for p in pruned_list
        if p.get("doc_id") and (
            p.get("reason_code") in ("PR_DEED_KEPT_WITHOUT_DELTA_EC", "SKIPPED_30YR_TRANSFER_CUTOFF")
            or p.get("legacy_reason_code") == "SKIPPED_30YR_TRANSFER_CUTOFF"
        )
    ]
    layout_skip_docs = [str(p.get("doc_id") or "") for p in pruned_list if p.get("reason_code") == "SKIPPED_LAYOUT_FANOUT_SUBSEQUENT_SALE" and p.get("doc_id")]
    if kept_no_delta:
        observations.append(
            f"Earlier prior deed(s) older than 30 years ({', '.join(_fmt_doc_prose(d) for d in kept_no_delta[:6])}) "
            "were fetched and kept in the chain, but encumbrance search was not re-run for that older geography "
            "because three or more registered title transfers were already verified within the last 30 years."
        )
    if layout_skip_docs:
        observations.append(
            f"Layout land-assembly prior deed(s) ({len(layout_skip_docs)} document(s) not reflected in the "
            "subject survey EC) were noted under a legacy subsequent-resale layout rule; current policy fetches "
            "cited missing prior deeds whenever possible."
        )

    # 5b2. Cited prior deeds that could not be fetched — honest named gaps (never silent)
    missing_prs = list(pruning.get("missing_pr_deeds") or []) if isinstance(pruning.get("missing_pr_deeds"), list) else []
    for mp in missing_prs[:8]:
        if not isinstance(mp, dict):
            continue
        did = str(mp.get("doc_id") or "").strip()
        gap = str(mp.get("report_gap") or "").strip()
        if not did:
            continue
        observations.append(
            gap or (
                f"Could not verify linked prior Document No. {_fmt_doc_prose(did)} — "
                "manual check required at the Sub-Registrar's Office."
            )
        )
        requisitions.append(
            f"Obtain and inspect a certified copy of prior Document No. {_fmt_doc_prose(did)}; "
            "automated fetch did not succeed."
        )

    # 5c. Full-remarks highlights (DTCP/LPA/CMDA layout approvals & road/park gift deeds)
    rem_sum = audit.get("remarks_intelligence_summary") if isinstance(audit.get("remarks_intelligence_summary"), dict) else {}
    approvals = [str(a).strip() for a in (rem_sum.get("layout_approvals") or []) if str(a).strip()]
    road_gifts = [str(r).strip() for r in (rem_sum.get("road_gift_refs") or []) if str(r).strip()]
    if approvals:
        observations.append(
            f"Layout approval reference(s) noted in full deed remarks: {'; '.join(approvals[:4])}."
        )
    if road_gifts:
        observations.append(
            f"Public road / open-space gift reference(s) noted in full deed remarks: {'; '.join(road_gifts[:3])}."
        )
    apartments = [str(a).strip() for a in (rem_sum.get("apartment_names") or []) if str(a).strip()]
    if apartments:
        observations.append(
            f"Building / apartment name(s) noted in schedule remarks: {'; '.join(apartments[:4])}."
        )
    tenure = rem_sum.get("tenure_extent") if isinstance(rem_sum.get("tenure_extent"), dict) else {}
    if tenure.get("uds_sqft") or tenure.get("share_fraction"):
        bits = []
        if tenure.get("share_fraction"):
            bits.append(f"share {' / '.join(tenure['share_fraction'][:2])}")
        if tenure.get("uds_sqft"):
            bits.append(f"UDS {' / '.join(str(x) for x in tenure['uds_sqft'][:2])} sq.ft")
        observations.append(
            "Undivided-share particulars noted in remarks: " + "; ".join(bits) + "."
        )
    municipal = rem_sum.get("municipal") if isinstance(rem_sum.get("municipal"), dict) else {}
    if municipal:
        mun_bits = []
        for label, key in (
            ("property tax / assessment", "property_tax_or_assessment"),
            ("new assessment", "assessment_new"),
            ("water tap", "water_tap"),
            ("new water tap", "water_tap_new"),
            ("EB service", "eb_service_no"),
        ):
            vals = municipal.get(key) or []
            if vals:
                mun_bits.append(f"{label} {', '.join(str(v) for v in vals[:2])}")
        if mun_bits:
            observations.append(
                "Municipal / utility identifiers noted in schedule remarks: "
                + "; ".join(mun_bits)
                + "."
            )
            requisitions.append(
                "Verify live property-tax, water-tap and electricity (EB) receipts against the "
                "assessment / connection numbers stated in the encumbrance or deed schedule remarks "
                f"({'; '.join(mun_bits[:4])})."
            )

    # 6. Standard practical conveyancing closing requisitions
    requisitions.append(
        "Inspect all original title deeds in the chain of title, together with the latest revenue "
        "records (Patta, Chitta / TSLR extract, and Field Measurement Book sketch), to verify "
        "matching boundaries, measurements, and subdivision numbers."
    )
    requisitions.append(
        f"Verify up-to-date property tax receipts and physical possession of the property, and obtain "
        f"a fresh Encumbrance Certificate from {office_phrase} up to the date of registration."
    )

    return observations, requisitions


# ----------------------------------------------------------------------------------------
# customer-safe inline SVG flow chart (plain terms ONLY, built from the exact tree graph)
# ----------------------------------------------------------------------------------------
def _svg_short_line(text: str, limit: int = 30) -> str:
    s = _tamil(text)
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 1)].rstrip() + "…"


def _customer_node_role_label(node: Dict[str, Any], target_doc: str) -> Tuple[str, str, str]:
    """Return (plain_label, fill_hex, stroke_hex) — zero internal jargon."""
    did = node.get("document_id", "")
    role = node.get("role", "")
    if did == target_doc:
        return ("Current owner", "#eff6ff", "#1d4ed8")
    if role == "CHAIN_DEED":
        noun, _ = _deed_noun_and_verb(node.get("nature"))
        return (noun.replace(" Deed", ""), "#f8fafc", "#334155")
    if role == "CITED_PARENT_NOT_ON_RECORD":
        return ("Prior deed", "#f8fafc", "#64748b")
    if role == "ENCUMBRANCE":
        is_discharged = any(
            f.get("kind") == "ENCUMBRANCE_STATUS" and f.get("status") == "DISCHARGED"
            for f in (node.get("findings") or [])
        )
        return ("Discharged mortgage" if is_discharged else "Mortgage", "#f0fdf4" if is_discharged else "#fef2f2",
                "#15803d" if is_discharged else "#b91c1c")
    if role == "DISCHARGE":
        return ("Discharge receipt", "#f0fdf4", "#15803d")
    if role == "CANCELLATION":
        return ("Cancellation", "#fef2f2", "#b91c1c")
    if role == "RECTIFICATION":
        return ("Rectification", "#fffbeb", "#b45309")
    if role == "COLLATERAL_CONVEYANCE":
        return ("Subsequent transfer" if node.get("timing_vs_target") == "AFTER_TARGET" else "Related transfer",
                "#fffbeb", "#b45309")
    return ("Registered deed", "#f8fafc", "#475569")


def _customer_edge_label(edge: Dict[str, Any], nodes_by_id: Dict[str, Dict[str, Any]]) -> Tuple[str, str]:
    """Return (plain_edge_label, color_hex) — zero matching-logic jargon."""
    et = edge.get("edge_type", "")
    src = nodes_by_id.get(edge.get("from", "")) or {}
    if et == "OWNERSHIP_LINK":
        noun, _ = _deed_noun_and_verb(src.get("nature"))
        return (noun.replace(" Deed", ""), "#15803d")
    if et == "DISCHARGES":
        return ("Discharged", "#15803d")
    # ATTACHED_TO -> describe legally by the attached document's role
    role = src.get("role", "")
    if role == "ENCUMBRANCE":
        is_discharged = any(
            f.get("kind") == "ENCUMBRANCE_STATUS" and f.get("status") == "DISCHARGED"
            for f in (src.get("findings") or [])
        )
        return ("Mortgage (discharged)" if is_discharged else "Active mortgage",
                "#15803d" if is_discharged else "#b91c1c")
    if role == "CANCELLATION":
        return ("Cancellation", "#b91c1c")
    if role == "RECTIFICATION":
        return ("Rectification", "#b45309")
    if role == "COLLATERAL_CONVEYANCE":
        return ("Subsequent sale", "#b45309")
    return ("Related deed", "#475569")


def _render_customer_flowchart_svg(tree: Dict[str, Any], target_doc: str) -> str:
    """Deterministic inline HTML5 SVG flow chart in plain client terminology."""
    nodes_list = list(tree.get("nodes") or [])
    edges_list = list(tree.get("edges") or [])
    if not nodes_list:
        return ""

    nodes_by_id = {n["document_id"]: n for n in nodes_list}
    chain = [cid for cid in (tree.get("chain") or []) if cid in nodes_by_id]
    chain_set = set(chain)

    attached_to: Dict[str, List[str]] = {}
    discharged_by: Dict[str, List[str]] = {}
    for e in edges_list:
        if e.get("edge_type") == "ATTACHED_TO":
            attached_to.setdefault(e["to"], []).append(e["from"])
        elif e.get("edge_type") == "DISCHARGES":
            discharged_by.setdefault(e["to"], []).append(e["from"])

    BOX_W, BOX_H = 264, 92
    COL_GAP, ROW_GAP = 164, 44
    PAD_X, PAD_Y = 26, 26

    positions: Dict[str, Tuple[int, int]] = {}
    y_cursor = PAD_Y

    for cid in chain:
        kids = [k for k in attached_to.get(cid, []) if k in nodes_by_id and k not in positions]
        row_start_y = y_cursor
        branch_y = row_start_y
        for kid in kids:
            positions[kid] = (PAD_X + BOX_W + COL_GAP, branch_y)
            dis_kids = [d for d in discharged_by.get(kid, []) if d in nodes_by_id and d not in positions]
            if dis_kids:
                sub_y = branch_y
                for dk in dis_kids:
                    positions[dk] = (PAD_X + 2 * (BOX_W + COL_GAP), sub_y)
                    sub_y += BOX_H + ROW_GAP
                branch_y = max(branch_y + BOX_H + ROW_GAP, sub_y)
            else:
                branch_y += BOX_H + ROW_GAP
        block_bottom = max(row_start_y + BOX_H, branch_y - ROW_GAP) if kids else (row_start_y + BOX_H)
        positions[cid] = (PAD_X, row_start_y + (block_bottom - row_start_y - BOX_H) // 2)
        y_cursor = block_bottom + ROW_GAP

    for n in nodes_list:
        did = n["document_id"]
        if did not in positions:
            positions[did] = (PAD_X + BOX_W + COL_GAP, y_cursor)
            y_cursor += BOX_H + ROW_GAP

    max_x = max(x + BOX_W for x, _ in positions.values()) + PAD_X
    max_y = max(y + BOX_H for _, y in positions.values()) + PAD_Y
    width = max(620, max_x)
    height = max(170, max_y)

    edge_svg: List[str] = []
    label_svg: List[str] = []

    for e in edges_list:
        src, dst = e.get("from", ""), e.get("to", "")
        if src not in positions or dst not in positions:
            continue
        x1, y1 = positions[src]
        x2, y2 = positions[dst]
        et = e.get("edge_type", "")
        lbl, color = _customer_edge_label(e, nodes_by_id)
        marker = "url(#c-arr-green)" if color == "#15803d" else (
            "url(#c-arr-red)" if color == "#b91c1c" else (
                "url(#c-arr-amber)" if color == "#b45309" else "url(#c-arr-slate)"
            )
        )

        if et == "OWNERSHIP_LINK" and x1 == x2:
            # Parent -> child chronologically downward
            cx = x2 + BOX_W // 2
            sy = y2 + BOX_H
            ey = y1
            if sy > ey:
                sy, ey = y1 + BOX_H, y2
            path_d = f"M {cx} {sy} L {cx} {ey}"
            lx, ly = cx + 10, (sy + ey) // 2 + 4
            anchor = "start"
            dash = ""
        else:
            # Branch card on right pointing left to chain card (or discharge -> mortgage)
            sx, sy = x1, y1 + BOX_H // 2
            ex, ey = x2 + BOX_W, y2 + BOX_H // 2
            if abs(sy - ey) <= 4:
                path_d = f"M {sx} {sy} L {ex} {ey}"
                lx, ly = (sx + ex) // 2, sy - 9
                anchor = "middle"
            else:
                trunk_x = ex + 26
                path_d = f"M {sx} {sy} L {trunk_x} {sy} L {trunk_x} {ey} L {ex} {ey}"
                lx, ly = (sx + trunk_x) // 2, sy - 9
                anchor = "middle"
            dash = " stroke-dasharray='5 3'" if et == "DISCHARGES" else ""

        edge_svg.append(
            f"<g class='c-svg-edge' data-edge-type='{_esc(et)}' data-from='{_esc(src)}' data-to='{_esc(dst)}'>"
            f"<path d='{path_d}' fill='none' stroke='{color}' stroke-width='2'{dash} marker-end='{marker}'/>"
            f"</g>"
        )
        pill_w = max(72, len(lbl) * 6 + 18)
        rx = lx if anchor == "start" else lx - pill_w // 2
        label_svg.append(
            f"<g>"
            f"<rect x='{rx - 3}' y='{ly - 11}' width='{pill_w}' height='16' rx='8' "
            f"fill='#ffffff' stroke='{color}' stroke-width='0.9'/>"
            f"<text x='{rx - 3 + pill_w // 2}' y='{ly}' text-anchor='middle' font-size='9.5' "
            f"font-weight='600' fill='{color}'>{_esc(lbl)}</text></g>"
        )

    node_svg: List[str] = []
    used_roles = set()
    for n in nodes_list:
        did = n["document_id"]
        if did not in positions:
            continue
        x, y = positions[did]
        role_lbl, fill, stroke = _customer_node_role_label(n, target_doc)
        used_roles.add(role_lbl)
        dt = _fmt_date_dmy(n.get("registration_date_raw"), n.get("date_iso")) or "Date not stated"
        ex_list = n.get("executants") or []
        cl_list = n.get("claimants") or []
        if ex_list or cl_list:
            ex_txt = _svg_short_line(ex_list[0] + (f" +{len(ex_list)-1}" if len(ex_list) > 1 else ""), 15) if ex_list else "—"
            cl_txt = _svg_short_line(cl_list[0] + (f" +{len(cl_list)-1}" if len(cl_list) > 1 else ""), 15) if cl_list else "—"
            parties_line = f"{ex_txt} → {cl_txt}"
        else:
            parties_line = "Prior deed referenced in chain"
        amt = _amount_value(n.get("financials"))
        line3 = f"{role_lbl} · {amt}" if amt else role_lbl
        stroke_w = "2.4" if did == target_doc else "1.4"
        dash = " stroke-dasharray='5 3'" if n.get("evidence_status") == "CITED_NOT_ON_RECORD" else ""

        node_svg.append(
            f"<g class='c-svg-node' data-doc-id='{_esc(did)}'>"
            f"<rect x='{x}' y='{y}' width='{BOX_W}' height='{BOX_H}' rx='8' "
            f"fill='{fill}' stroke='{stroke}' stroke-width='{stroke_w}'{dash}/>"
            f"<rect x='{x}' y='{y}' width='6' height='{BOX_H}' rx='2' fill='{stroke}'/>"
            f"<text x='{x + 15}' y='{y + 22}' font-size='12' font-weight='700' fill='#0f172a'>"
            f"Doc {_esc(_fmt_doc_prose(did))}</text>"
            f"<text x='{x + BOX_W - 10}' y='{y + 22}' text-anchor='end' font-size='10' fill='#475569'>"
            f"{_esc(dt)}</text>"
            f"<text x='{x + 15}' y='{y + 45}' font-size='10.5' font-weight='600' fill='{stroke}'>"
            f"{_esc(_svg_short_line(line3, 35))}</text>"
            f"<text x='{x + 15}' y='{y + 68}' font-size='10' fill='#334155'>"
            f"{_esc(_svg_short_line(parties_line, 36))}</text>"
            f"</g>"
        )

    svg = (
        f"<div class='flow-wrap'>"
        f"<svg viewBox='0 0 {width} {height}' width='{width}' height='{height}' "
        f"role='img' aria-label='Title chain and encumbrance flow chart'>"
        f"<defs>"
        f"<marker id='c-arr-green' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        f"<path d='M 0 1 L 10 5 L 0 9 z' fill='#15803d'/></marker>"
        f"<marker id='c-arr-red' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        f"<path d='M 0 1 L 10 5 L 0 9 z' fill='#b91c1c'/></marker>"
        f"<marker id='c-arr-amber' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        f"<path d='M 0 1 L 10 5 L 0 9 z' fill='#b45309'/></marker>"
        f"<marker id='c-arr-slate' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        f"<path d='M 0 1 L 10 5 L 0 9 z' fill='#475569'/></marker>"
        f"</defs>"
        + "".join(edge_svg)
        + "".join(node_svg)
        + "".join(label_svg)
        + "</svg></div>"
    )

    legend = (
        "<div class='flow-legend'>"
        "<span><i class='sw' style='background:#f8fafc;border-color:#334155'></i>Prior sale / transfer</span>"
        "<span><i class='sw' style='background:#eff6ff;border-color:#1d4ed8'></i>Current owner</span>"
        "<span><i class='sw' style='background:#fef2f2;border-color:#b91c1c'></i>Active mortgage / encumbrance</span>"
        "<span><i class='sw' style='background:#f0fdf4;border-color:#15803d'></i>Discharged mortgage / release</span>"
        "</div>"
    )
    return svg + legend


# ----------------------------------------------------------------------------------------
# main HTML renderer
# ----------------------------------------------------------------------------------------
def _build_revenue_section_html(audit: Dict[str, Any], sec_num: int) -> str:
    """Build the customer-facing Revenue & Cadastral Records Verification section.

    Hard Identity Gate: asserts revenue facts ONLY when ``customer_display_allowed`` is
    True (``CONFIRMED_EXACT`` or ``CONFIRMED_PARENT_SURVEY``). Any unconfirmed or
    unresolved lookup renders strictly as a plain-English recommendation for manual
    verification — zero unconfirmed facts and zero internal enum/filename leakage.
    """
    rev = audit.get("revenue_verification")
    if not isinstance(rev, dict):
        return ""

    if not rev.get("customer_display_allowed"):
        return (
            "<section class='rpt-sec'>"
            f"<h2>{sec_num}. Revenue &amp; Cadastral Records Verification</h2>"
            "<p class='prose'>Automated verification of Tamil Nadu revenue records "
            "(Patta, Chitta, TSLR Extract, and A-Register) could not be conclusively confirmed "
            "for this parcel. Manual verification of the revenue records and Field Measurement Book "
            "(FMB) / Town Survey Sketch at the jurisdictional Taluk Office or Tamil Nilam portal "
            "is required before completing any transaction.</p>"
            "</section>"
        )

    primary = rev.get("primary_evaluation") or {}
    rec = primary.get("record") or {}
    gate = primary.get("identity_gate") or {}
    ext_chk = primary.get("extent_check") or {}
    pat_chk = primary.get("pattadar_check") or {}
    cls_chk = primary.get("classification_check") or {}
    vis = primary.get("cadastral_visual") or {}

    is_parent = gate.get("status") == "CONFIRMED_PARENT_SURVEY"
    scope_label = (
        "Mother / Parent Survey Record (individual plot sub-division Patta not yet issued)"
        if is_parent else "Exact Parcel Sub-division Record"
    )

    regime_labels = {
        "URBAN_TSLR": "Urban Town Survey Land Register (TSLR)",
        "RURAL_RYOTWARI": "Rural Patta / Chitta (Ryotwari)",
        "GRAMA_NATHAM": "Grama Natham House-Site Settlement",
        "TRANSITIONAL_SEMI_URBAN": "Transitional Semi-Urban Revenue Record",
    }
    regime_str = regime_labels.get(str(rec.get("tenure_regime") or ""), "Tamil Nadu Revenue Record")

    loc = rec.get("location") or {}
    loc_str = ", ".join(
        _clean(x) for x in (loc.get("village_or_town"), loc.get("taluk"), loc.get("revenue_district")) if _clean(x)
    ) or "As per revenue register"

    tslr = rec.get("urban_tslr") or {}
    rural = rec.get("rural_or_natham") or {}
    if tslr.get("ts_no"):
        surv_str = (
            f"Ward {tslr.get('ward') or ''}, Block {tslr.get('block') or ''}, "
            f"T.S. No. {tslr.get('ts_no')}"
            + (f"/{tslr['ts_subdivision']}" if tslr.get("ts_subdivision") else "")
        )
        old_list = [str(x) for x in (rec.get("old_survey_numbers") or []) if x]
        if old_list:
            surv_str += f" (Correlated Old S.F. No. {', '.join(old_list)})"
    else:
        surv_str = f"S.F. No. {rural.get('survey_no') or ''}" + (
            f"/{rural['subdivision_no']}" if rural.get("subdivision_no") else ""
        )

    pattadars = [_clean(p) for p in (pat_chk.get("pattadars_verbatim") or rec.get("pattadars") or []) if _clean(p)]
    pattadar_str = ", ".join(pattadars) if pattadars else "Not stated in revenue record"

    cls_str = _clean(cls_chk.get("land_classification") or cls_chk.get("poramboke_status") or "") or "As per revenue register"

    # Plain-English ownership / mutation reconciliation summary (zero internal enum strings)
    pat_st = pat_chk.get("status")
    prior_docs = ", ".join(str(d) for d in (pat_chk.get("matched_prior_doc_ids") or []) if d)
    if pat_st == "GOVT_OR_RESTRICTED_HOLDING_ALERT":
        owner_status_prose = (
            "Adverse alert: the confirmed revenue record indicates Government, Poramboke, "
            "waterbody, or restricted tenure. Private marketable title is not established."
        )
    elif pat_st == "MATCHES_CURRENT_OWNER":
        owner_status_prose = "Registered holder in the revenue record matches the current registered owner."
    elif pat_st == "MATCHES_CURRENT_OWNER_JOINT":
        owner_status_prose = (
            "Current registered owner appears as a joint holder in the mother survey / joint holding; "
            "separate sub-division Patta / TSLR Extract may be obtained for exclusive demarcation."
        )
    elif pat_st == "MATCHES_CURRENT_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR":
        owner_status_prose = (
            "Current registered owner is recorded jointly with another holder not appearing in the "
            "verified title chain; clarification and sub-division Patta are required."
        )
    elif pat_st == "MATCHES_PRIOR_CHAIN_OWNER":
        owner_status_prose = (
            "Revenue record continues in the name of a predecessor owner in the verified chain of title"
            + (f" (Document No. {_fmt_doc_prose(prior_docs)})" if prior_docs else "")
            + "; revenue mutation (Patta / TSLR transfer) into the current owner's name is pending."
        )
    elif pat_st == "PRIOR_OWNER_JOINT_WITH_UNEXPLAINED_COPATTADAR":
        owner_status_prose = (
            "Revenue record stands in a predecessor owner's name jointly with an unrelated holder; "
            "clarification and Patta / TSLR mutation are required."
        )
    elif pat_st == "STRANGER_NAME_MISMATCH_ALERT":
        owner_status_prose = (
            "Mismatch alert: the registered holder on this confirmed revenue record does not match "
            "the current owner or any predecessor in the verified title chain. Verification of Patta "
            "Transfer Orders and UDR A-Register at the Taluk Office is required."
        )
    else:
        owner_status_prose = "Registered holder particulars require verification at the Taluk Office."

    # Extent comparison prose
    rev_sqft = ext_chk.get("revenue_extent_sqft")
    deed_sqft = ext_chk.get("deed_extent_sqft")
    ext_prose = _clean(ext_chk.get("explanation") or "")
    if rev_sqft and deed_sqft:
        extent_cell = f"{rev_sqft:,.2f} sq.ft in revenue record vs {deed_sqft:,.2f} sq.ft in deed. {ext_prose}"
    elif rev_sqft:
        extent_cell = f"{rev_sqft:,.2f} sq.ft in revenue record. {ext_prose}"
    else:
        extent_cell = ext_prose or "Extent not stated in revenue record."

    rows = [
        ("Verification Level", scope_label),
        ("Revenue Register", regime_str),
        ("Revenue Location", loc_str),
        ("Survey / Town Survey Reference", surv_str),
    ]
    if rec.get("patta_no"):
        rows.append(("Patta / TSLR Number", _clean(rec["patta_no"])))
    rows.extend([
        ("Registered Holder(s) on Revenue Record", pattadar_str),
        ("Land Classification", cls_str),
        ("Extent Comparison", extent_cell),
        ("Mutation &amp; Ownership Reconciliation", owner_status_prose),
    ])

    table_html = (
        "<table class='spec-table'><tbody>"
        + "".join(f"<tr><th>{k}</th><td>{_esc(v)}</td></tr>" for k, v in rows)
        + "</tbody></table>"
    )

    banner_html = ""
    if pat_st == "GOVT_OR_RESTRICTED_HOLDING_ALERT":
        banner_html = (
            "<div class='enc-item'><p class='prose'><strong>Critical Revenue Alert:</strong> "
            f"{_esc(owner_status_prose)}</p></div>"
        )
    elif is_parent:
        banner_html = (
            "<p class='prose muted-prose'><em>Note: The revenue record verified below pertains to the "
            "mother / parent survey holding rather than an individually sub-divided plot Patta.</em></p>"
        )

    visual_html = ""
    if vis.get("render_allowed") and vis.get("svg_markup"):
        visual_html = (
            "<h3 class='subhead'>Indicative Cadastral Boundary Diagram</h3>"
            f"<div class='flow-wrap'>{vis['svg_markup']}</div>"
        )

    return (
        "<section class='rpt-sec'>"
        f"<h2>{sec_num}. Revenue &amp; Cadastral Records Verification</h2>"
        f"{banner_html}{table_html}{visual_html}"
        "</section>"
    )


def _build_layout_parent_extents_html(audit: Dict[str, Any]) -> str:
    """Render parent PR individual extents and combined total extent for a direct layout first sale."""
    lpe = audit.get("layout_parent_extent_summary")
    if not isinstance(lpe, dict) or not lpe.get("applicable"):
        return ""
    rows = lpe.get("parent_deeds") or []
    if not rows:
        return ""

    comb_sqft = float(lpe.get("combined_parent_extent_sqft") or 0.0)
    comb_cents = float(lpe.get("combined_parent_extent_cents") or 0.0)
    comb_acres = float(lpe.get("combined_parent_extent_acres") or 0.0)
    tgt_sqft = float(lpe.get("target_extent_sqft") or 0.0)
    src_doc = str(lpe.get("source_deed_id") or "")

    lead = (
        f"As the subject conveyance is a direct first sale from layout formation "
        f"(referencing {len(rows)} parent prior deeds on Document No. {_fmt_doc_prose(src_doc)}), "
        "each parent prior deed's recorded land extent and their combined total extent are set out below."
    )
    if comb_sqft > 0 and tgt_sqft > 0:
        lead += (
            f" The subject plot extent ({_fmt_sqft(tgt_sqft)}) falls within the combined parent layout land "
            f"extent of {comb_sqft:,.2f} sq.ft ({comb_acres:.4f} acres / {comb_cents:.2f} cents)."
            if lpe.get("target_within_combined_parent") is not False
            else f" Note: the subject plot extent ({_fmt_sqft(tgt_sqft)}) exceeds the summed parent extents "
                 f"on record ({comb_sqft:,.2f} sq.ft) and requires verification of any omitted parent deed extents."
        )

    tr_html = []
    for r in rows:
        did = str(r.get("document_id") or "")
        nat = _clean(r.get("nature")) or "Not stated"
        raw_ext = _clean(r.get("extent_raw")) or "Not stated"
        sqft = float(r.get("extent_sqft") or 0.0)
        eq_txt = (
            f"{sqft:,.2f} sq.ft ({float(r.get('extent_cents') or 0.0):.2f} cents / {float(r.get('extent_acres') or 0.0):.4f} acres)"
            if sqft > 0
            else "Not stated on record"
        )
        tr_html.append(
            f"<tr><td>Document No. {_esc(_fmt_doc_prose(did))}</td>"
            f"<td>{_esc(nat)}</td>"
            f"<td>{_esc(raw_ext)}</td>"
            f"<td>{_esc(eq_txt)}</td></tr>"
        )

    total_txt = (
        f"{comb_sqft:,.2f} sq.ft ({comb_cents:.2f} cents / {comb_acres:.4f} acres)"
        if comb_sqft > 0
        else "Not stated on record"
    )
    tr_html.append(
        f"<tr><th colspan='3'>Combined Parent Land Extent ({int(lpe.get('parent_deeds_with_extent') or 0)}/{len(rows)} deed(s) with extent)</th>"
        f"<th>{_esc(total_txt)}</th></tr>"
    )

    return (
        "<h3 class='subhead'>Layout Parent Prior Deeds &amp; Combined Land Extent</h3>"
        f"<p class='prose'>{_esc(lead)}</p>"
        "<table class='spec-table'><thead><tr>"
        "<th>Parent Deed</th><th>Nature</th><th>Recorded Extent</th><th>Standardized Extent</th>"
        "</tr></thead><tbody>"
        + "".join(tr_html)
        + "</tbody></table>"
    )


def render_customer_scrutiny_report_html(
    report: Dict[str, Any],
    title_tree: Optional[Dict[str, Any]] = None,
) -> str:
    """Render the self-contained customer-facing Preliminary Title Scrutiny Report HTML."""
    audit = report.get("title_scrutiny_audit") or {}
    tp = audit.get("target_property") or {}
    target_doc = str(tp.get("document_id") or (title_tree or {}).get("target_document_id") or "")

    tree = title_tree or {}
    nodes_list = list(tree.get("nodes") or [])
    nodes_by_id = {n["document_id"]: n for n in nodes_list}
    edges_list = list(tree.get("edges") or [])
    chain_ids = list(tree.get("chain") or [])

    # Fallback if tree was not passed: synthesise minimal node from target_property
    target_node = nodes_by_id.get(target_doc) or {}
    loc = target_node.get("location") or {}
    reg = target_node.get("registration") or {}
    fin = target_node.get("financials") or {}
    bounds = target_node.get("boundaries") or {}

    raw_sro = _clean(reg.get("sro_name")) or _clean(tp.get("sro_name")) or ""
    sro_short = official_sro_short(raw_sro)
    sro_full = official_sro_full(raw_sro)

    raw_village = _clean(loc.get("village")) or _clean(tp.get("village"))
    village = (
        re.sub(r"\bWard\s*-\s*([A-Za-z0-9]+)\b", r"Ward \1", raw_village, flags=re.I)
        if raw_village
        else None
    )
    street = _clean(loc.get("street"))
    taluk = _clean(loc.get("taluk")) or _clean(tp.get("taluk"))
    district = official_district_name(_clean(loc.get("district")) or _clean(tp.get("district"))) or None
    ward = _clean(loc.get("ward"))
    block = _clean(loc.get("block"))
    door = _clean(loc.get("door"))
    flat = _clean(loc.get("flat"))
    floor = _clean(loc.get("floor"))
    prop_type = _clean(loc.get("property_type"))

    plot_no = _clean(target_node.get("plot")) or _clean(tp.get("canonical_plot"))
    survey_no = _clean(target_node.get("survey_number"))
    if not survey_no and target_node.get("survey_number_status") != "LABEL_REJECTED":
        survey_no = _clean(tp.get("survey_number"))
    extent_str = _fmt_sqft(target_node.get("extent_sqft") or tp.get("extent_sqft"))

    # Property headline for header
    headline_parts: List[str] = []
    if plot_no:
        headline_parts.append(f"Plot No. {plot_no}")
    if flat:
        headline_parts.append(f"Flat No. {flat}")
    if survey_no:
        headline_parts.append(f"Survey No. {survey_no}")
    if village:
        headline_parts.append(village)
    if district:
        headline_parts.append(district)
    property_headline = ", ".join(headline_parts) or f"Document No. {_fmt_doc_prose(target_doc)}"

    report_date = _fmt_report_date(audit)
    ref_slug = re.sub(r"[^A-Za-z0-9]+", "-", target_doc).strip("-") or "REPORT"
    ref_no = f"PTSR/{ref_slug}"

    # Section 1: Opinion summary
    tone, opinion_heading, opinion_lead, conditions = _opinion_summary(audit, nodes_by_id, target_doc, sro_full)
    if conditions:
        cond_html = "<ol class='cond-list'>" + "".join(f"<li>{_esc(c)}</li>" for c in conditions) + "</ol>"
    else:
        cond_html = ""

    # Section 2: Property description & boundaries
    # Only include door number in address if it is a clean door-number code (not boundary prose)
    clean_door = door if (door and re.match(r"^[A-Za-z0-9/\-.,\s]+$", door) and len(door) <= 24) else None
    # Avoid repeating "Ward AG" if village already states "Ward -AG (...)"
    ward_already_in_village = bool(
        ward and village and re.search(rf"\bward\s*[\-:\.]?\s*{re.escape(ward)}\b", village, re.I)
    )
    addr_bits = [b for b in (
        f"Door No. {clean_door}" if clean_door else None,
        f"Flat No. {flat}" if flat else None,
        f"Floor {floor}" if floor else None,
        street,
        village,
        f"Ward {ward}" if (ward and not ward_already_in_village) else None,
        f"Block {block}" if block else None,
        f"{taluk} Taluk" if taluk else None,
        f"{district} District" if district else None,
    ) if b]
    address_display = ", ".join(addr_bits) if addr_bits else "Not stated in deed"

    owners_display = _join_names(target_node.get("claimants") or [], fallback="Not stated in deed")
    target_dt = _fmt_date_dmy(target_node.get("registration_date_raw"), target_node.get("date_iso"))
    target_noun, _ = _deed_noun_and_verb(target_node.get("nature"))
    target_con = _clean(fin.get("consideration_value_raw"))
    latest_deed_str = f"{target_noun} No. {_fmt_doc_prose(target_doc)}"
    if target_dt:
        latest_deed_str += f", dated {target_dt}"
    if target_con:
        latest_deed_str += f" (Consideration: {target_con})"

    survey_display = (
        survey_no if survey_no
        else ("Requires manual confirmation at the Sub-Registrar's Office"
              if target_node.get("survey_number_status") == "LABEL_REJECTED"
              else "Not stated in deed")
    )

    # EC search period disclosure (from coverage_assessment.search_period — never invented)
    cov_sp = (audit.get("coverage_assessment") or {}).get("search_period")
    ec_period_str: Optional[str] = None
    if isinstance(cov_sp, dict):
        sp_start = _fmt_date_dmy(cov_sp.get("start"), None)
        sp_end = _fmt_date_dmy(cov_sp.get("end"), None)
        if sp_start and sp_end:
            ec_period_str = f"{sp_start} to {sp_end}"

    prop_rows = [
        ("Property Location", address_display),
        ("Sub-Registrar's Office", sro_full or "Not stated in deed"),
        ("Survey / Subdivision No.", survey_display),
        ("Plot / Unit Identifier", f"Plot No. {plot_no}" if plot_no else (f"Flat No. {flat}" if flat else "Not stated in deed")),
        ("Extent", extent_str or "Not stated in deed"),
        ("Nature of Property", prop_type or "Not stated in deed"),
        ("Current Registered Owner(s)", owners_display),
        ("Latest Title Deed", latest_deed_str),
    ]
    if ec_period_str:
        prop_rows.append(("Encumbrance Certificate Period", ec_period_str))
    prop_table_html = (
        "<table class='spec-table'><tbody>"
        + "".join(f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>" for k, v in prop_rows)
        + "</tbody></table>"
    )

    bound_rows_html = []
    for side_key, side_label in (("north", "North"), ("south", "South"), ("east", "East"), ("west", "West")):
        val = _clean(bounds.get(side_key))
        cell = _esc(val) if val else "<span class='muted'>Not stated in deed</span>"
        bound_rows_html.append(f"<tr><th>{side_label}</th><td>{cell}</td></tr>")
    boundaries_html = (
        "<h3 class='subhead'>Four Boundaries (as stated in the latest deed)</h3>"
        "<table class='spec-table bounds-table'><tbody>"
        + "".join(bound_rows_html)
        + "</tbody></table>"
    )

    # Section 3: Chain of title narrative
    chain_paras = _build_chain_narrative(chain_ids, nodes_by_id, raw_sro)
    chain_html = "".join(f"<p class='prose'>{_esc(p)}</p>" for p in chain_paras)
    layout_extents_html = _build_layout_parent_extents_html(audit)
    if layout_extents_html:
        chain_html += layout_extents_html

    # Section 4: Current encumbrances
    active_paras, discharged_paras = _build_encumbrances_prose(audit, nodes_by_id, edges_list, raw_sro)
    if active_paras:
        enc_html = "".join(f"<div class='enc-item'><p class='prose'>{_esc(p)}</p></div>" for p in active_paras)
    else:
        enc_html = (
            "<p class='prose'>No subsisting mortgages, charges, or other encumbrances were found "
            "on record against this property as on the date of this report.</p>"
        )
    if discharged_paras:
        enc_html += (
            "<h3 class='subhead'>Discharged Prior Encumbrances</h3>"
            + "".join(f"<p class='prose muted-prose'>{_esc(p)}</p>" for p in discharged_paras)
        )

    # Optional Section 5: Revenue & Cadastral Records Verification (Engine R)
    has_revenue = isinstance(audit.get("revenue_verification"), dict)
    rev_section = _build_revenue_section_html(audit, 5) if has_revenue else ""
    obs_num = 6 if has_revenue else 5
    req_num = 7 if has_revenue else 6
    flow_num = 8 if has_revenue else 7

    # Observations and Recommendations/Requisitions
    observations, requisitions = _build_observations_and_requisitions(audit, tree, nodes_by_id, target_doc, raw_sro)
    obs_html = "<ul class='bullet-list'>" + "".join(f"<li>{_esc(o)}</li>" for o in observations) + "</ul>"
    req_html = "<ol class='req-list'>" + "".join(f"<li>{_esc(r)}</li>" for r in requisitions) + "</ol>"

    # Customer-safe inline SVG flow chart
    flow_svg_html = _render_customer_flowchart_svg(tree, target_doc) if nodes_list else ""
    flow_section = (
        "<section class='rpt-sec'>"
        f"<h2>{flow_num}. Title &amp; Encumbrance Flow Chart</h2>"
        "<p class='prose muted-prose'>Visual summary of the ownership transfers and encumbrances described above.</p>"
        + flow_svg_html
        + "</section>"
    ) if flow_svg_html else ""

    disclaimer_num = str(flow_num + 1 if flow_section else flow_num)
    if ec_period_str:
        period_clause = (
            f"the official Encumbrance Certificate extracts examined for the period "
            f"{ec_period_str} and the registered deed particulars on record"
        )
    else:
        period_clause = (
            "the official Encumbrance Certificate extracts and registered deed particulars "
            "examined for the period covered"
        )
    disclaimer_text = (
        f"This is a preliminary title scrutiny report prepared solely from {period_clause}. It does "
        "not constitute a formal legal opinion under the Advocates Act, 1961, nor does it substitute "
        "for physical inspection of original title deeds, verification of revenue records (Patta, "
        "Chitta, Adangal, TSLR, and FMB sketch), court litigation searches, or independent verification "
        "by a qualified advocate before completing any property transaction."
    )

    css = (
        "*{box-sizing:border-box}"
        "body{font-family:Georgia,'Times New Roman',serif;margin:0;padding:28px 20px;background:#f3f4f6;color:#111827;line-height:1.6}"
        ".page{max-width:900px;margin:0 auto;background:#ffffff;border:1px solid #d1d5db;border-radius:6px;padding:40px 48px;box-shadow:0 2px 10px rgba(15,23,42,.06)}"
        ".hdr{display:flex;justify-content:space-between;align-items:flex-start;gap:24px;border-bottom:2px solid #0f172a;padding-bottom:18px;margin-bottom:26px}"
        ".hdr-kicker{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:11px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#475569;margin-bottom:6px}"
        ".hdr h1{margin:0 0 6px;font-size:24px;font-weight:700;color:#0f172a;line-height:1.25}"
        ".hdr-prop{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:13.5px;color:#334155;margin:0}"
        ".hdr-meta{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:12px;color:#334155;text-align:right;min-width:210px;line-height:1.7}"
        ".hdr-meta strong{color:#0f172a}"
        ".rpt-sec{margin:0 0 26px}"
        ".rpt-sec h2{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:13.5px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:#0f172a;border-bottom:1px solid #e2e8f0;padding-bottom:6px;margin:0 0 12px}"
        ".subhead{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:12.5px;font-weight:700;color:#334155;margin:16px 0 8px}"
        ".opinion{border-left:4px solid #475569;background:#f8fafc;border-radius:0 6px 6px 0;padding:14px 18px}"
        ".opinion.clear{border-left-color:#15803d;background:#f0fdf4}"
        ".opinion.conditional{border-left-color:#b45309;background:#fffbeb}"
        ".opinion.adverse{border-left-color:#b91c1c;background:#fef2f2}"
        ".opinion.pending{border-left-color:#1d4ed8;background:#eff6ff}"
        ".op-title{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:15px;font-weight:700;color:#0f172a;margin:0 0 6px}"
        ".opinion.clear .op-title{color:#166534}"
        ".opinion.conditional .op-title{color:#92400e}"
        ".opinion.adverse .op-title{color:#991b1b}"
        ".opinion.pending .op-title{color:#1e40af}"
        ".prose{margin:0 0 10px;font-size:14.5px;color:#1f2937;text-align:justify}"
        ".muted-prose{color:#475569;font-size:13.5px}"
        ".muted{color:#64748b;font-style:italic}"
        ".cond-list,.req-list,.bullet-list{margin:8px 0 0;padding-left:22px;font-size:14px;color:#1f2937}"
        ".cond-list li,.req-list li,.bullet-list li{margin:6px 0}"
        ".spec-table{width:100%;border-collapse:collapse;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:13px;margin:0 0 8px}"
        ".spec-table th,.spec-table td{border:1px solid #e2e8f0;padding:8px 12px;vertical-align:top;text-align:left}"
        ".spec-table th{width:230px;background:#f8fafc;color:#334155;font-weight:600}"
        ".spec-table td{color:#0f172a}"
        ".bounds-table th{width:110px}"
        ".enc-item{border-left:3px solid #b91c1c;background:#fef2f2;padding:10px 14px;border-radius:0 6px 6px 0;margin:0 0 10px}"
        ".enc-item .prose{margin:0}"
        ".flow-wrap{overflow-x:auto;border:1px solid #e2e8f0;border-radius:6px;background:#ffffff;padding:8px;margin-top:8px}"
        ".flow-wrap svg{display:block;margin:0 auto;max-width:100%;height:auto;font-family:system-ui,-apple-system,'Segoe UI',sans-serif}"
        ".flow-legend{display:flex;flex-wrap:wrap;gap:16px;margin-top:10px;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:11.5px;color:#475569}"
        ".flow-legend span{display:inline-flex;align-items:center;gap:6px}"
        ".sw{display:inline-block;width:12px;height:12px;border-radius:3px;border:1.5px solid #475569}"
        ".disc{border-top:1px solid #cbd5e1;padding-top:14px;margin-top:26px;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;font-size:11.5px;color:#475569;line-height:1.55}"
        "@media print{body{background:#fff;padding:0}.page{border:none;box-shadow:none;padding:16px 20px}}"
    )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>Preliminary Title Scrutiny Report — Document No. {_esc(_fmt_doc_prose(target_doc))}</title>"
        f"<style>{css}</style></head><body><main class='page'>"
        "<header class='hdr'>"
        "<div>"
        "<div class='hdr-kicker'>Title Scrutiny</div>"
        "<h1>Preliminary Title Scrutiny Report</h1>"
        f"<p class='hdr-prop'>{_esc(property_headline)}</p>"
        "</div>"
        "<div class='hdr-meta'>"
        f"<div><strong>Date:</strong> {_esc(report_date)}</div>"
        f"<div><strong>Reference:</strong> {_esc(ref_no)}</div>"
        + (f"<div><strong>Jurisdiction:</strong> {_esc(sro_short)}</div>" if sro_short else "")
        + "</div></header>"
        "<section class='rpt-sec'>"
        "<h2>1. Opinion Summary</h2>"
        f"<div class='opinion {tone}'>"
        f"<div class='op-title'>{_esc(opinion_heading)}</div>"
        f"<p class='prose'>{_esc(opinion_lead)}</p>"
        f"{cond_html}</div></section>"
        "<section class='rpt-sec'>"
        "<h2>2. Property Description</h2>"
        f"{prop_table_html}{boundaries_html}</section>"
        "<section class='rpt-sec'>"
        "<h2>3. Chain of Title</h2>"
        f"{chain_html}</section>"
        "<section class='rpt-sec'>"
        "<h2>4. Current Encumbrances</h2>"
        f"{enc_html}</section>"
        f"{rev_section}"
        "<section class='rpt-sec'>"
        f"<h2>{obs_num}. Observations</h2>"
        f"{obs_html}</section>"
        "<section class='rpt-sec'>"
        f"<h2>{req_num}. Recommendations &amp; Requisitions</h2>"
        f"{req_html}</section>"
        f"{flow_section}"
        f"<footer class='disc'><strong>{disclaimer_num}. Disclaimer:</strong> {_esc(disclaimer_text)}</footer>"
        "</main></body></html>"
    )
