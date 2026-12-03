#!/usr/bin/env python3
"""
========================================================================================
ENGINE C / WP-5: DETERMINISTIC TITLE TREE BUILDER  (Rs. 199 base tier, zero-LLM)
========================================================================================
Builds the verified ownership "Title Tree" from the evidence the scrutiny pass already
holds and writes it as machine-readable JSON plus a self-contained HTML page:

    <run_dir>/07_title_tree.json
    <run_dir>/FINAL_OUTPUT/Title_Tree.json      (byte-identical copy for the bundle)
    <run_dir>/FINAL_OUTPUT/Title_Tree.html      (offline, no scripts, no network)

Hard invariants (enforced by ``verify_title_tree`` and embedded in the output):

  1. NO INVENTED ROOT. The top of the tree is only ever "the oldest document the evidence
     reaches". V1 never declares a root deed (``root_declared`` is always False); the
     chain-top status says exactly why the tree stops (no parent cited / parent cited but
     not on record / citation could not be followed).
  2. NO GUESSED DATES. A date appears only if the source record carries a date string that
     parses; otherwise ``date_iso`` is null with an explicit ``date_status``. Ordering
     anomalies are flagged, never "corrected".
  3. NO PLACEHOLDER FACTS. A document that is cited but absent from the evidence is shown
     as an explicit ``CITED_NOT_ON_RECORD`` node carrying no date, parties, extent,
     nature or provenance.
  4. EVERY EDGE STATES ITS BASIS (enum), and every non-chain node is attached to the tree
     through an edge whose basis explains why (citation / identity trace / sweep / display
     anchor). Nothing is attached silently.
  5. DETERMINISTIC. The output has no timestamps and a canonical node/edge order, so two
     runs over identical input are byte-identical.

The builder is pure (dicts in, dict out). Only the final ``write_title_tree`` touches disk.
No portal calls, no LLM.
"""

import html
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINES = os.path.dirname(_HERE)
for _p in (_HERE, _ENGINES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ec_property_tracer as T  # noqa: E402
from pdf_deterministic_extractor import PDFDeterministicExtractor  # noqa: E402
from sro_official_names import official_district_name, official_sro_full  # noqa: E402

TREE_SCHEMA_VERSION = "1.0"
TREE_JSON_NAME = "07_title_tree.json"
FINAL_OUTPUT_DIRNAME = "FINAL_OUTPUT"
FINAL_TREE_JSON_NAME = "Title_Tree.json"
FINAL_TREE_HTML_NAME = "Title_Tree.html"


class NodeRole:
    TARGET_DEED = "TARGET_DEED"
    CHAIN_DEED = "CHAIN_DEED"
    CITED_PARENT_NOT_ON_RECORD = "CITED_PARENT_NOT_ON_RECORD"
    ENCUMBRANCE = "ENCUMBRANCE"
    DISCHARGE_RECORD = "DISCHARGE_RECORD"
    ALTERATION_RECORD = "ALTERATION_RECORD"
    CONVEYANCE_OUTSIDE_CHAIN = "CONVEYANCE_OUTSIDE_CHAIN"
    POST_TARGET_EVENT = "POST_TARGET_EVENT"
    OTHER_TARGET_PARCEL_RECORD = "OTHER_TARGET_PARCEL_RECORD"


ALL_NODE_ROLES: Tuple[str, ...] = (
    NodeRole.TARGET_DEED,
    NodeRole.CHAIN_DEED,
    NodeRole.CITED_PARENT_NOT_ON_RECORD,
    NodeRole.ENCUMBRANCE,
    NodeRole.DISCHARGE_RECORD,
    NodeRole.ALTERATION_RECORD,
    NodeRole.CONVEYANCE_OUTSIDE_CHAIN,
    NodeRole.POST_TARGET_EVENT,
    NodeRole.OTHER_TARGET_PARCEL_RECORD,
)


class EdgeType:
    OWNERSHIP_LINK = "OWNERSHIP_LINK"
    ATTACHED_TO = "ATTACHED_TO"
    DISCHARGES = "DISCHARGES"


_EDGE_TYPE_RANK = {EdgeType.OWNERSHIP_LINK: 0, EdgeType.ATTACHED_TO: 1, EdgeType.DISCHARGES: 2}


class EdgeBasis:
    PR_CITATION = "PR_CITATION"
    CITES_CHAIN_DEED = "CITES_CHAIN_DEED"
    SAME_PARCEL_IDENTITY_TRACE = "SAME_PARCEL_IDENTITY_TRACE"
    POST_TARGET_SWEEP = "POST_TARGET_SWEEP"
    VERIFIED_DISCHARGE_MATCH = "VERIFIED_DISCHARGE_MATCH"
    DISPLAY_ANCHOR_TARGET = "DISPLAY_ANCHOR_TARGET"


ALL_EDGE_BASES: Tuple[str, ...] = (
    EdgeBasis.PR_CITATION,
    EdgeBasis.CITES_CHAIN_DEED,
    EdgeBasis.SAME_PARCEL_IDENTITY_TRACE,
    EdgeBasis.POST_TARGET_SWEEP,
    EdgeBasis.VERIFIED_DISCHARGE_MATCH,
    EdgeBasis.DISPLAY_ANCHOR_TARGET,
)


class ChainTopStatus:
    NO_PARENT_CITED = "NO_PARENT_CITED"
    CITED_NOT_ON_RECORD = "CITED_NOT_ON_RECORD"
    PARENT_CITATION_NOT_FOLLOWED = "PARENT_CITATION_NOT_FOLLOWED"


ALL_CHAIN_TOP_STATUSES: Tuple[str, ...] = (
    ChainTopStatus.NO_PARENT_CITED,
    ChainTopStatus.CITED_NOT_ON_RECORD,
    ChainTopStatus.PARENT_CITATION_NOT_FOLLOWED,
)

_CHAIN_TOP_NOTES = {
    ChainTopStatus.NO_PARENT_CITED: (
        "This is the oldest document the evidence reaches. It cites no parent document, so no "
        "earlier owner is shown. It is not declared a root deed; the origin of title beyond it "
        "is not traced."
    ),
    ChainTopStatus.CITED_NOT_ON_RECORD: (
        "The oldest document in the chain is cited by its successor but is not present in the "
        "deeds or EC records examined. Nothing about it (date, parties, extent) is shown."
    ),
    ChainTopStatus.PARENT_CITATION_NOT_FOLLOWED: (
        "This document cites a parent that could not be followed (unreadable document number "
        "or circular citation). The listed citations are shown as recorded."
    ),
}

NOT_ON_RECORD = "NOT_ON_RECORD"
DATE_ON_RECORD = "ON_RECORD"
DATE_NOT_ON_RECORD = "NOT_ON_RECORD"
DATE_UNPARSEABLE = "UNPARSEABLE"

EVIDENCE_ON_RECORD = "ON_RECORD"
EVIDENCE_CITED_NOT_ON_RECORD = "CITED_NOT_ON_RECORD"

FLAG_NO_DETERMINED_CHAIN_BASIS = "NO_DETERMINED_CHAIN_BASIS"

TIMING_TARGET = "TARGET"
TIMING_BEFORE = "BEFORE_TARGET"
TIMING_AFTER = "AFTER_TARGET"
TIMING_SAME_DATE = "SAME_DATE_AS_TARGET"
TIMING_NOT_DETERMINABLE = "NOT_DETERMINABLE"

_FAR_FUTURE = "9999-12-31"


# ----------------------------------------------------------------------------------------
# Record helpers. Date parsing, party-name cleaning and provenance extraction have ONE
# implementation, in ec_property_tracer (shared with the scrutiny engine, which delegates to
# it). This module deliberately holds no copy of them.
# ----------------------------------------------------------------------------------------
_parse_date = T.parse_registration_date


def _party_list(tx: Optional[Dict[str, Any]], role: str) -> List[str]:
    out: List[str] = []
    for p in T.party_names(tx or {}, role):
        c = PDFDeterministicExtractor.repair_displaced_tamil_marks(T.display_party(p) or "").strip()
        if c and c not in out:
            out.append(c)
    return out


def _provenance(tx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    prov = dict(T.tx_provenance(tx))
    prov["source_pdf"] = prov["source_pdf"] or None
    return prov


def _date_fields(tx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    dates = (((tx or {}).get("registration_particulars") or {}).get("dates") or {})
    raw = str(dates.get("registration_date") or dates.get("execution_date") or "").strip()
    if not raw:
        return {"registration_date_raw": None, "date_iso": None, "date_status": DATE_NOT_ON_RECORD}
    dt = _parse_date(raw)
    if dt is None:
        return {"registration_date_raw": raw, "date_iso": None, "date_status": DATE_UNPARSEABLE}
    return {"registration_date_raw": raw, "date_iso": dt.date().isoformat(), "date_status": DATE_ON_RECORD}


def _timing_vs_target(date_iso: Optional[str], target_iso: Optional[str]) -> str:
    if not date_iso or not target_iso:
        return TIMING_NOT_DETERMINABLE
    if date_iso > target_iso:
        return TIMING_AFTER
    if date_iso < target_iso:
        return TIMING_BEFORE
    return TIMING_SAME_DATE


_EMPTY_SENTINELS = {"", "-", "--", "nil", "n/a", "na", "none", "null", "not_on_record"}


def _clean_val(raw: Any) -> Optional[str]:
    s = PDFDeterministicExtractor.repair_displaced_tamil_marks(str(raw or "")).strip()
    if not s or s.lower() in _EMPTY_SENTINELS:
        return None
    return s


def _clean_num(raw: Any) -> Optional[float]:
    try:
        v = float(raw)
        return round(v, 2) if v > 0.0 else None
    except (TypeError, ValueError):
        return None


def _extract_boundaries(tx: Dict[str, Any], target_property: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {"north": None, "south": None, "east": None, "west": None}
    for sch in (tx.get("schedules") or []):
        b = sch.get("boundaries") or {}
        if not isinstance(b, dict):
            continue
        for side in ("north", "south", "east", "west"):
            if out[side] is None:
                out[side] = _clean_val(b.get(side))
        if any(out.values()):
            break
    if target_property and not any(out.values()):
        tb = target_property.get("boundaries") or {}
        if isinstance(tb, dict):
            for side in ("north", "south", "east", "west"):
                out[side] = _clean_val(tb.get(side))
    return out


def _extract_financials(tx: Dict[str, Any]) -> Dict[str, Any]:
    fin = tx.get("financials") or {}
    con_raw = _clean_val(fin.get("consideration_value_raw"))
    con_num = _clean_num(fin.get("consideration_value_num"))
    if con_raw and not any(ch.isdigit() for ch in con_raw):
        con_raw = None
    if con_raw is None and con_num is not None:
        con_raw = f"Rs. {con_num:,.0f}/-"
    mkt_raw = _clean_val(fin.get("market_value_raw"))
    mkt_num = _clean_num(fin.get("market_value_num"))
    if mkt_raw and not any(ch.isdigit() for ch in mkt_raw):
        mkt_raw = None
    if mkt_raw is None and mkt_num is not None:
        mkt_raw = f"Rs. {mkt_num:,.0f}/-"
    currency = _clean_val(fin.get("currency")) if (con_raw or mkt_raw) else None
    return {
        "consideration_value_raw": con_raw,
        "consideration_value_num": con_num,
        "market_value_raw": mkt_raw,
        "market_value_num": mkt_num,
        "currency": currency,
    }


def _mortgage_amount_text(fin: Optional[Dict[str, Any]], *, short: bool = False) -> Optional[str]:
    """Return human-readable mortgage/loan amount from financials, or None if not stated."""
    if not fin:
        return None
    if fin.get("consideration_value_raw"):
        return str(fin["consideration_value_raw"])
    if fin.get("market_value_raw"):
        return str(fin["market_value_raw"]) if short else f"{fin['market_value_raw']} (recorded under market value on EC)"
    return None


def _extract_location(tx: Dict[str, Any], fp: Dict[str, Any],
                      target_property: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[str]]:
    schedules = tx.get("schedules") or []
    sch = schedules[0] if schedules else {}
    rp = tx.get("registration_particulars") or {}
    tp = target_property or {}
    doors = [d for d in (_clean_val(x) for x in (fp.get("doors") or [])) if d]
    return {
        "village": _clean_val(sch.get("village")),
        "street": _clean_val(sch.get("street")),
        "taluk": _clean_val(sch.get("taluk") or tx.get("taluk") or rp.get("taluk") or tp.get("taluk")),
        "district": _clean_val(sch.get("district") or tx.get("district") or rp.get("district") or tp.get("district")),
        "property_type": _clean_val(sch.get("property_type")),
        "ward": _clean_val(fp.get("ward")),
        "block": _clean_val(fp.get("block")),
        "door": ", ".join(doors) if doors else None,
        "flat": _clean_val(fp.get("flat")),
        "floor": _clean_val(fp.get("floor")),
    }


def _extract_registration(tx: Dict[str, Any],
                          target_property: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[str]]:
    rp = tx.get("registration_particulars") or {}
    dates = rp.get("dates") or {}
    tp = target_property or {}
    return {
        "sro_name": _clean_val(rp.get("sro_name") or tp.get("sro_name")),
        "book_no": _clean_val(rp.get("book_no")),
        "volume_no": _clean_val(rp.get("volume_no")),
        "page_no": _clean_val(rp.get("page_no")),
        "execution_date": _clean_val(dates.get("execution_date")),
        "presentation_date": _clean_val(dates.get("presentation_date")),
        "registration_date": _clean_val(dates.get("registration_date")),
    }


# ----------------------------------------------------------------------------------------
# node construction
# ----------------------------------------------------------------------------------------
def _placeholder_node(doc_id: str, chain_position: Optional[int],
                      cited_ids: Sequence[str]) -> Dict[str, Any]:
    return {
        "document_id": doc_id,
        "role": NodeRole.CITED_PARENT_NOT_ON_RECORD,
        "evidence_status": EVIDENCE_CITED_NOT_ON_RECORD,
        "chain_position": chain_position,
        "nature": None,
        "nature_category": None,
        "registration_date_raw": None,
        "date_iso": None,
        "date_status": DATE_NOT_ON_RECORD,
        "executants": [],
        "claimants": [],
        "plot": None,
        "survey_number": None,
        "survey_number_status": NOT_ON_RECORD,
        "extent_sqft": None,
        "extent_status": NOT_ON_RECORD,
        "boundaries": None,
        "financials": None,
        "location": None,
        "registration": None,
        "schedule_remarks": None,
        "pr_cited": [],
        "unfollowed_citations": [],
        "provenance": {"ec_serial": None, "source_pdf": None, "source_page": None, "source_page_end": None},
        "timing_vs_target": TIMING_NOT_DETERMINABLE,
        "flags": ["CITED_NOT_ON_RECORD"],
        "findings": [],
        "handoff_candidate_ids": [],
    }


def _record_node(doc_id: str, tx: Dict[str, Any], *, role: str, category: str,
                 chain_position: Optional[int], cited_ids: Sequence[str],
                 target_iso: Optional[str], target_property: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    nature = str(((tx.get("registration_particulars") or {}).get("nature_of_deed")) or "").strip()
    fp = T.fingerprint(tx)
    plot = str(fp.get("plot") or "").strip() or None
    survey = str(fp.get("survey_raw") or "").strip() or None
    survey_status = fp.get("survey_status") or (T.SURVEY_OK if survey else T.SURVEY_NOT_ON_RECORD)
    extent = float(fp.get("extent_sqft") or 0.0)
    if target_property is not None:
        if not plot:
            tp = str(target_property.get("canonical_plot") or "").strip()
            plot = tp if tp and tp != "NOT_ON_RECORD" else None
        if not survey and survey_status != T.SURVEY_LABEL_REJECTED:
            survey = T.clean_survey_raw(target_property.get("survey_number"))[0] or None
            if survey:
                survey_status = T.SURVEY_OK
        if extent <= 0.0:
            extent = float(target_property.get("extent_sqft") or 0.0)
    execs = _party_list(tx, "executants")
    claims = _party_list(tx, "claimants")
    prov = _provenance(tx)
    date_f = _date_fields(tx)
    boundaries = _extract_boundaries(tx, target_property=target_property)
    financials = _extract_financials(tx)
    location = _extract_location(tx, fp, target_property=target_property)
    registration = _extract_registration(tx, target_property=target_property)
    schedules = tx.get("schedules") or []
    schedule_remarks = _clean_val((schedules[0] if schedules else {}).get("schedule_remarks_full"))
    flags: List[str] = []
    if date_f["date_status"] != DATE_ON_RECORD:
        flags.append("DATE_" + date_f["date_status"])
    if not execs and not claims:
        flags.append("PARTIES_NOT_ON_RECORD")
    if extent <= 0.0:
        flags.append("EXTENT_NOT_ON_RECORD")
    if not prov["source_pdf"]:
        flags.append("PROVENANCE_NOT_ON_RECORD")
    elif prov["source_page"] is None and prov["ec_serial"] is None:
        flags.append("PROVENANCE_PAGE_NOT_ON_RECORD")
    if survey_status == T.SURVEY_LABEL_REJECTED:
        flags.append("SURVEY_LABEL_REJECTED")
    timing = TIMING_TARGET if role == NodeRole.TARGET_DEED else _timing_vs_target(date_f["date_iso"], target_iso)
    return {
        "document_id": doc_id,
        "role": role,
        "evidence_status": EVIDENCE_ON_RECORD,
        "chain_position": chain_position,
        "nature": nature or None,
        "nature_category": category,
        **date_f,
        "executants": execs,
        "claimants": claims,
        "plot": plot,
        "survey_number": survey,
        "survey_number_status": survey_status,
        "extent_sqft": round(extent, 2) if extent > 0.0 else None,
        "extent_status": EVIDENCE_ON_RECORD if extent > 0.0 else NOT_ON_RECORD,
        "boundaries": boundaries,
        "financials": financials,
        "location": location,
        "registration": registration,
        "schedule_remarks": schedule_remarks,
        "pr_cited": sorted(set(cited_ids)),
        "unfollowed_citations": [],
        "provenance": prov,
        "timing_vs_target": timing,
        "flags": flags,
        "findings": [],
        "handoff_candidate_ids": [],
    }


def _node_sort_key(n: Dict[str, Any]) -> Tuple[Any, ...]:
    return (n["date_iso"] or _FAR_FUTURE, n["document_id"])


def _edge_sort_key(e: Dict[str, Any]) -> Tuple[Any, ...]:
    return (_EDGE_TYPE_RANK[e["edge_type"]], e["from"], e["to"], e["basis"])


# ----------------------------------------------------------------------------------------
# public builder
# ----------------------------------------------------------------------------------------
def build_title_tree(
    report_data: Dict[str, Any],
    *,
    tx_lookup: Dict[str, Dict[str, Any]],
    full_title_chain: Sequence[str],
    pr_citations_map: Dict[str, List[str]],
    cited_ids_map: Dict[str, Sequence[str]],
    cat_of: Dict[str, str],
    tier1_doc_ids: Sequence[str] = (),
    run_label: str = "",
) -> Dict[str, Any]:
    """Assemble the Title Tree dict from the scrutiny report and its evidence index.

    ``report_data`` is the engine's report (``title_scrutiny_audit``).
    ``tier1_doc_ids`` are the target-parcel ledger records (identity trace SAME_PARCEL).
    ``pr_citations_map`` holds the structured PR citations used to build the chain;
    ``cited_ids_map`` holds every id a record cites (structured + remarks) and is used only
    to anchor non-chain nodes.
    """
    audit = report_data.get("title_scrutiny_audit") or {}
    target_property = audit.get("target_property") or {}
    chain: List[str] = [str(d) for d in full_title_chain]
    if not chain:
        raise ValueError("title tree requires a non-empty title chain")
    target_doc_id = str(target_property.get("document_id") or chain[-1])
    if target_doc_id != chain[-1]:
        raise ValueError(f"title chain must end at the target deed ({chain[-1]} != {target_doc_id})")
    chain_set: Set[str] = set(chain)

    def _cat(d: str) -> str:
        tx = tx_lookup.get(d) or {}
        return cat_of.get(d) or T.classify_nature(
            str(((tx.get("registration_particulars") or {}).get("nature_of_deed")) or ""))

    target_tx = tx_lookup.get(target_doc_id) or {}
    target_date = _date_fields(target_tx)
    target_iso = target_date["date_iso"]

    handoff_by_doc: Dict[str, List[str]] = {}
    for cand in audit.get("llm_handoff_candidates") or []:
        handoff_by_doc.setdefault(str(cand.get("document_id") or ""), []).append(str(cand.get("candidate_id") or ""))

    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []

    # ---- chain nodes (oldest -> target) -------------------------------------------------
    for pos, d in enumerate(chain):
        tx = tx_lookup.get(d)
        if tx is None:
            node = _placeholder_node(d, pos, [])
        else:
            role = NodeRole.TARGET_DEED if d == target_doc_id else NodeRole.CHAIN_DEED
            node = _record_node(
                d, tx, role=role, category=_cat(d), chain_position=pos,
                cited_ids=cited_ids_map.get(d, []), target_iso=target_iso,
                target_property=target_property if d == target_doc_id else None)
        followed = chain[pos - 1] if pos > 0 else None
        node["unfollowed_citations"] = sorted({c for c in (pr_citations_map.get(d) or []) if c != followed})
        nodes[d] = node

    # ---- chain top: never a declared root -----------------------------------------------
    top = chain[0]
    top_cites = sorted(set(pr_citations_map.get(top) or []))
    if top not in tx_lookup:
        top_status = ChainTopStatus.CITED_NOT_ON_RECORD
    elif not top_cites:
        top_status = ChainTopStatus.NO_PARENT_CITED
    else:
        top_status = ChainTopStatus.PARENT_CITATION_NOT_FOLLOWED
    chain_top = {
        "document_id": top,
        "top_status": top_status,
        "root_declared": False,
        "cited_documents": top_cites,
        "note": _CHAIN_TOP_NOTES[top_status],
    }

    # ---- chain edges (ownership links) --------------------------------------------------
    steps = {(s.get("predecessor"), s.get("successor")): s for s in audit.get("chain_continuity_steps") or []}
    for i in range(len(chain) - 1):
        a, b = chain[i], chain[i + 1]
        st = steps.get((a, b)) or {}
        da, db = nodes[a]["date_iso"], nodes[b]["date_iso"]
        if da and db:
            date_order = "CONSISTENT" if db >= da else "ANOMALY_SUCCESSOR_DATED_BEFORE_PREDECESSOR"
        else:
            date_order = "NOT_VERIFIABLE_DATE_NOT_ON_RECORD"
        if date_order.startswith("ANOMALY"):
            nodes[b]["flags"].append("DATE_BEFORE_PREDECESSOR")
        edges.append({
            "edge_type": EdgeType.OWNERSHIP_LINK,
            "from": a,
            "to": b,
            "basis": EdgeBasis.PR_CITATION,
            "continuity": st.get("continuity") or "NOT_EVALUATED",
            "legal_bridge": st.get("legal_bridge") or "NOT_EVALUATED",
            "unaccounted_predecessor_owners": list(st.get("unaccounted_predecessor_owners") or []),
            "co_owner_release_documents": sorted(
                {str(r.get("release_deed")) for r in st.get("co_owner_releases") or [] if r.get("release_deed")}),
            "date_order": date_order,
        })

    # ---- classification of every non-chain document the report surfaces ------------------
    encumbrance_info: Dict[str, Dict[str, Any]] = {}
    for rec in audit.get("active_encumbrances") or []:
        encumbrance_info[str(rec.get("mortgage_document_id"))] = {
            "status": rec.get("status"), "encumbrance_type": rec.get("encumbrance_type"),
            "lender": [str(x) for x in rec.get("lender") or []], "discharge_document_id": None,
        }
    discharge_pairs: List[Tuple[str, str]] = []
    for rec in audit.get("discharged_encumbrances") or []:
        m_id = str(rec.get("mortgage_document_id"))
        dis_id = rec.get("matching_discharge_deed")
        encumbrance_info[m_id] = {
            "status": rec.get("status") or "DISCHARGED",
            "encumbrance_type": rec.get("encumbrance_type") or "MORTGAGE",
            "lender": [str(x) for x in rec.get("lender") or []],
            "discharge_document_id": str(dis_id) if dis_id else None,
        }
        if dis_id:
            discharge_pairs.append((str(dis_id), m_id))
    discharge_doc_ids = {p[0] for p in discharge_pairs}

    alteration_docs: Dict[str, Dict[str, Any]] = {}
    for alt in audit.get("alterations") or []:
        if alt.get("type") in ("CANCELLATION", "RECTIFICATION") and alt.get("document"):
            alteration_docs[str(alt["document"])] = alt

    post_events: Dict[str, Dict[str, Any]] = {
        str(ev.get("document_id")): ev for ev in audit.get("post_target_events") or [] if ev.get("document_id")}

    tier1_ids: List[str] = [str(d) for d in tier1_doc_ids]

    extra_ids: List[str] = []
    for d in list(tier1_ids) + sorted(encumbrance_info) + sorted(discharge_doc_ids) \
            + sorted(alteration_docs) + sorted(post_events):
        if d and d not in chain_set and d not in extra_ids:
            extra_ids.append(d)

    tier1_set = set(tier1_ids)
    for d in extra_ids:
        tx = tx_lookup.get(d)
        if tx is None:
            continue
        cat = _cat(d)
        if d in alteration_docs:
            role = NodeRole.ALTERATION_RECORD
        elif d in encumbrance_info:
            role = NodeRole.ENCUMBRANCE
        elif d in discharge_doc_ids:
            role = NodeRole.DISCHARGE_RECORD
        elif d in post_events and d not in tier1_set:
            role = NodeRole.POST_TARGET_EVENT
        elif cat in T.CONVEYANCE_CATEGORIES:
            role = NodeRole.CONVEYANCE_OUTSIDE_CHAIN
        elif cat in ("MORTGAGE_DISCHARGE", "RELEASE"):
            role = NodeRole.DISCHARGE_RECORD
        else:
            role = NodeRole.OTHER_TARGET_PARCEL_RECORD
        node = _record_node(d, tx, role=role, category=cat, chain_position=None,
                            cited_ids=cited_ids_map.get(d, []), target_iso=target_iso)
        if d in encumbrance_info:
            ei = encumbrance_info[d]
            node["findings"].append({
                "kind": "ENCUMBRANCE_STATUS", "status": ei["status"],
                "encumbrance_type": ei["encumbrance_type"], "lender": ei["lender"],
                "amount": _mortgage_amount_text(node.get("financials")),
                "discharge_document_id": ei["discharge_document_id"],
            })
            if ei["discharge_document_id"] and ei["discharge_document_id"] not in tx_lookup:
                node["flags"].append("DISCHARGE_DOCUMENT_NOT_IN_EVIDENCE")
        if d in alteration_docs:
            alt = alteration_docs[d]
            node["findings"].append({
                "kind": alt["type"], "severity": alt.get("severity"),
                "chain_documents": list(alt.get("cancels_chain_docs") or alt.get("rectifies_chain_docs") or []),
                "referenced_documents": list(alt.get("cancels") or alt.get("rectifies") or []),
            })
        if d in post_events:
            ev = post_events[d]
            node["findings"].append({
                "kind": "POST_TARGET_EVENT", "event_type": ev.get("event_type"),
                "severity": ev.get("severity"), "scope": ev.get("scope"),
                "executed_by_target_owner": ev.get("executed_by_target_owner"),
            })
        nodes[d] = node

    for pos_doc, alt_list in _alterations_by_document(audit.get("alterations") or []).items():
        if pos_doc in nodes:
            for alt in alt_list:
                nodes[pos_doc]["findings"].append({"kind": "ALTERATION", "type": alt.get("type")})

    # ---- attachment edges (every non-chain node states why it hangs where it hangs) -----
    discharge_target = {dis: m for dis, m in discharge_pairs if dis in nodes and m in nodes}
    for dis, m in sorted(discharge_target.items()):
        edges.append({
            "edge_type": EdgeType.DISCHARGES, "from": dis, "to": m,
            "basis": EdgeBasis.VERIFIED_DISCHARGE_MATCH,
        })
    for d in sorted((k for k in nodes if k not in chain_set), key=lambda k: _node_sort_key(nodes[k])):
        if d in discharge_target:
            continue
        cited_chain = [c for c in cited_ids_map.get(d, []) if c in chain_set]
        if cited_chain:
            anchor = max(cited_chain, key=chain.index)
            basis = EdgeBasis.CITES_CHAIN_DEED
        elif d in post_events and d not in tier1_set:
            anchor, basis = target_doc_id, EdgeBasis.POST_TARGET_SWEEP
        elif d in tier1_set:
            anchor, basis = target_doc_id, EdgeBasis.SAME_PARCEL_IDENTITY_TRACE
        else:
            anchor, basis = target_doc_id, EdgeBasis.DISPLAY_ANCHOR_TARGET
            nodes[d]["flags"].append(FLAG_NO_DETERMINED_CHAIN_BASIS)
        edges.append({"edge_type": EdgeType.ATTACHED_TO, "from": d, "to": anchor, "basis": basis})

    for d, n in nodes.items():
        n["handoff_candidate_ids"] = sorted(c for c in handoff_by_doc.get(d, []) if c)
        n["flags"] = sorted(set(n["flags"]))
        n["findings"].sort(key=lambda f: json.dumps(f, sort_keys=True, default=str))

    display_anchor_docs = sorted(
        e["from"] for e in edges
        if e["edge_type"] == EdgeType.ATTACHED_TO and e["basis"] == EdgeBasis.DISPLAY_ANCHOR_TARGET)

    ordered_nodes = [nodes[d] for d in chain] + sorted(
        (n for k, n in nodes.items() if k not in chain_set), key=_node_sort_key)
    edges.sort(key=_edge_sort_key)

    ledger = audit.get("remaining_extent_ledger") or {}
    split = (audit.get("split_containment_analysis") or [{}])[0] if audit.get("split_containment_analysis") else {}
    extent_context = {
        "parent_deed": ledger.get("parent_deed"),
        "parent_extent_sqft": ledger.get("parent_extent_sqft"),
        "parent_extent_status": ledger.get("parent_extent_status"),
        "total_conveyed_sqft": ledger.get("total_conveyed_sqft"),
        "remaining_sqft": ledger.get("remaining_sqft"),
        "extent_relation_code": ledger.get("extent_relation_code"),
        "ledger_status": ledger.get("status"),
        "overflow_at_document": ledger.get("overflow_at_document"),
        "target_extent_relation_code": split.get("extent_relation_code"),
        "conveyance_documents": [c.get("document_id") for c in ledger.get("conveyances_out_of_parent") or []],
    } if ledger else None

    role_counts: Dict[str, int] = {}
    for n in ordered_nodes:
        role_counts[n["role"]] = role_counts.get(n["role"], 0) + 1
    coverage = audit.get("coverage_assessment") or {}
    tree: Dict[str, Any] = {
        "schema_version": TREE_SCHEMA_VERSION,
        "run_label": run_label,
        "target_document_id": target_doc_id,
        "scrutiny_disclaimer": audit.get("scrutiny_disclaimer"),
        "chain_top": chain_top,
        "chain": chain,
        "nodes": ordered_nodes,
        "edges": edges,
        "extent_context": extent_context,
        "summary": {
            "overall_title_risk": audit.get("overall_title_risk"),
            "chain_continuity_status": audit.get("chain_continuity_status"),
            "ec_coverage_verdict": coverage.get("coverage_verdict"),
            "chain_length": len(chain),
            "node_count": len(ordered_nodes),
            "edge_count": len(edges),
            "node_counts_by_role": {k: role_counts[k] for k in sorted(role_counts)},
            "cited_not_on_record_count": sum(1 for n in ordered_nodes if n["evidence_status"] == EVIDENCE_CITED_NOT_ON_RECORD),
            "display_anchor_count": len(display_anchor_docs),
            "display_anchor_documents": display_anchor_docs,
            "handoff_candidate_count": len(audit.get("llm_handoff_candidates") or []),
        },
    }
    tree["verification"] = verify_title_tree(tree)
    return tree


def _alterations_by_document(alterations: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for alt in alterations:
        if alt.get("type") in ("CANCELLATION", "RECTIFICATION"):
            continue
        for key in ("to_document", "document"):
            d = alt.get(key)
            if d:
                out.setdefault(str(d), []).append(alt)
                break
    return out


# ----------------------------------------------------------------------------------------
# verification
# ----------------------------------------------------------------------------------------
def verify_title_tree(tree: Dict[str, Any]) -> Dict[str, Any]:
    """Re-check every invariant from the finished structure alone (not from builder state)."""
    nodes: List[Dict[str, Any]] = tree.get("nodes") or []
    edges: List[Dict[str, Any]] = tree.get("edges") or []
    chain: List[str] = tree.get("chain") or []
    checks: List[Dict[str, Any]] = []

    def _check(check_id: str, ok: bool, detail: str = "") -> None:
        checks.append({"check_id": check_id, "passed": bool(ok), "detail": "" if ok else detail})

    ids = [n.get("document_id") for n in nodes]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    _check("UNIQUE_NODE_IDS", not dupes, f"duplicate node ids: {dupes}")

    id_set = set(ids)
    bad_edges = [f"{e.get('from')}->{e.get('to')}" for e in edges
                 if e.get("from") not in id_set or e.get("to") not in id_set]
    _check("EDGE_ENDPOINTS_EXIST", not bad_edges, f"edges with unknown endpoint: {bad_edges}")

    bad_roles = sorted({str(n.get("role")) for n in nodes if n.get("role") not in ALL_NODE_ROLES})
    _check("NODE_ROLES_VALID", not bad_roles, f"unknown roles: {bad_roles}")

    targets = [n for n in nodes if n.get("role") == NodeRole.TARGET_DEED]
    _check("SINGLE_TARGET_NODE",
           len(targets) == 1 and targets[0].get("document_id") == tree.get("target_document_id")
           and bool(chain) and chain[-1] == tree.get("target_document_id"),
           "exactly one target node, equal to the last chain document, is required")

    positions = sorted(n["chain_position"] for n in nodes if n.get("chain_position") is not None)
    link_edges = [e for e in edges if e.get("edge_type") == EdgeType.OWNERSHIP_LINK]
    link_ok = (
        positions == list(range(len(chain)))
        and len(link_edges) == max(0, len(chain) - 1)
        and all(chain.index(e["from"]) + 1 == chain.index(e["to"])
                for e in link_edges if e.get("from") in chain and e.get("to") in chain)
        and all(e.get("from") in chain and e.get("to") in chain for e in link_edges)
    )
    _check("CHAIN_ORDER_MATCHES_EDGES", link_ok,
           "chain positions must be contiguous and ownership links must join consecutive chain documents")

    top = tree.get("chain_top") or {}
    no_root = (
        top.get("root_declared") is False
        and top.get("top_status") in ALL_CHAIN_TOP_STATUSES
        and bool(chain) and top.get("document_id") == chain[0]
        and not any("ROOT" in str(n.get("role")) for n in nodes)
    )
    _check("NO_INVENTED_ROOT", no_root,
           "root_declared must be false, chain_top must name the oldest chain document with a known status")

    bad_placeholder = [
        n["document_id"] for n in nodes
        if n.get("evidence_status") == EVIDENCE_CITED_NOT_ON_RECORD and (
            n.get("date_iso") or n.get("registration_date_raw") or n.get("executants") or n.get("claimants")
            or n.get("extent_sqft") or n.get("nature") or n.get("plot") or n.get("survey_number")
            or n.get("boundaries") or n.get("financials") or n.get("location")
            or n.get("registration") or n.get("schedule_remarks")
            or any(v is not None for v in (n.get("provenance") or {}).values())
            or n.get("role") != NodeRole.CITED_PARENT_NOT_ON_RECORD)
    ]
    _check("PLACEHOLDER_HAS_NO_FACTS", not bad_placeholder,
           f"cited-not-on-record nodes carry facts: {bad_placeholder}")

    bad_dates: List[str] = []
    for n in nodes:
        raw, iso, status = n.get("registration_date_raw"), n.get("date_iso"), n.get("date_status")
        parsed = _parse_date(raw)
        if status == DATE_ON_RECORD:
            ok = bool(raw) and parsed is not None and iso == parsed.date().isoformat()
        elif status == DATE_UNPARSEABLE:
            ok = bool(raw) and parsed is None and iso is None
        else:
            ok = status == DATE_NOT_ON_RECORD and not raw and iso is None
        if not ok:
            bad_dates.append(str(n.get("document_id")))
    _check("NO_GUESSED_DATES", not bad_dates, f"date fields not backed by the source string: {bad_dates}")

    bad_basis = [f"{e.get('from')}->{e.get('to')}" for e in edges if e.get("basis") not in ALL_EDGE_BASES]
    _check("EDGES_STATE_VALID_BASIS", not bad_basis, f"edges without a valid basis: {bad_basis}")

    anchor_edges = sorted(e["from"] for e in edges
                          if e.get("edge_type") == EdgeType.ATTACHED_TO and e.get("basis") == EdgeBasis.DISPLAY_ANCHOR_TARGET)
    anchor_flagged = sorted(n["document_id"] for n in nodes if FLAG_NO_DETERMINED_CHAIN_BASIS in (n.get("flags") or []))
    summary = tree.get("summary") or {}
    _check("DISPLAY_ANCHOR_ACCOUNTING",
           anchor_edges == anchor_flagged
           and summary.get("display_anchor_documents") == anchor_edges
           and summary.get("display_anchor_count") == len(anchor_edges),
           "records displayed without a determined chain basis must be flagged, listed and counted consistently")

    bad_survey = [str(n.get("document_id")) for n in nodes
                  if n.get("survey_number") and T.clean_survey_raw(n["survey_number"])[1] != T.SURVEY_OK]
    _check("SURVEY_NUMBER_IS_A_VALUE", not bad_survey,
           f"survey number shown is a field label or not a survey code: {bad_survey}")

    attached = {e["from"] for e in edges if e.get("edge_type") in (EdgeType.ATTACHED_TO, EdgeType.DISCHARGES)}
    orphans = [n["document_id"] for n in nodes if n.get("chain_position") is None and n["document_id"] not in attached]
    _check("NO_ORPHAN_NODES", not orphans, f"non-chain nodes not attached to the tree: {orphans}")

    chain_nodes = nodes[:len(chain)]
    rest = nodes[len(chain):]
    ordered = (
        [n.get("document_id") for n in chain_nodes] == chain
        and rest == sorted(rest, key=_node_sort_key)
        and edges == sorted(edges, key=_edge_sort_key)
    )
    _check("CANONICAL_ORDER", ordered, "nodes and edges must be in canonical deterministic order")

    violations = [c for c in checks if not c["passed"]]
    return {"passed": not violations, "checks": checks, "violations": violations}


# ----------------------------------------------------------------------------------------
# HTML rendering (self-contained; every dynamic value is escaped)
# ----------------------------------------------------------------------------------------
_E = html.escape

_ROLE_LABEL = {
    NodeRole.TARGET_DEED: "Target deed",
    NodeRole.CHAIN_DEED: "Chain deed",
    NodeRole.CITED_PARENT_NOT_ON_RECORD: "Cited, not on record",
    NodeRole.ENCUMBRANCE: "Encumbrance",
    NodeRole.DISCHARGE_RECORD: "Discharge / release record",
    NodeRole.ALTERATION_RECORD: "Cancellation / rectification",
    NodeRole.CONVEYANCE_OUTSIDE_CHAIN: "Conveyance outside the chain",
    NodeRole.POST_TARGET_EVENT: "Event after the target deed",
    NodeRole.OTHER_TARGET_PARCEL_RECORD: "Other record on the parcel",
}
_ROLE_CLASS = {
    NodeRole.TARGET_DEED: "target",
    NodeRole.CHAIN_DEED: "chain",
    NodeRole.CITED_PARENT_NOT_ON_RECORD: "missing",
    NodeRole.ENCUMBRANCE: "risk",
    NodeRole.DISCHARGE_RECORD: "ok",
    NodeRole.ALTERATION_RECORD: "risk",
    NodeRole.CONVEYANCE_OUTSIDE_CHAIN: "warn",
    NodeRole.POST_TARGET_EVENT: "warn",
    NodeRole.OTHER_TARGET_PARCEL_RECORD: "neutral",
}
_CONTINUITY_CLASS = {
    "INTACT": "ok", "INTACT_WITH_RELEASE": "ok", "UNVERIFIED_LINK": "warn",
    "BRIDGED_WITH_POA": "warn", "BRIDGED_WITH_LEGAL_HEIR": "warn", "BRIDGED_WITH_STATUTORY_AUCTION": "warn",
    "JOINT_OWNER_GAP": "risk", "BROKEN": "risk",
}
_CSS = """
:root{--ink:#1d2433;--mute:#667085;--line:#d0d5dd;--bg:#f6f7fb;--card:#fff;--ok:#067647;--okbg:#ecfdf3;
--warn:#b54708;--warnbg:#fffaeb;--risk:#b42318;--riskbg:#fef3f2;--target:#175cd3;--targetbg:#eff8ff;--neutral:#475467;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 18px 60px}h1{margin:0 0 4px;font-size:24px}
.sub{color:var(--mute);margin-bottom:18px}.badges{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 18px}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid var(--line);background:#fff}
.badge.ok{color:var(--ok);background:var(--okbg);border-color:#abefc6}.badge.warn{color:var(--warn);background:var(--warnbg);border-color:#fedf89}
.badge.risk{color:var(--risk);background:var(--riskbg);border-color:#fecdca}.badge.target{color:var(--target);background:var(--targetbg);border-color:#b2ddff}
.badge.missing{color:var(--neutral);background:#f2f4f7;border-style:dashed}.badge.neutral{color:var(--neutral)}
.notice{border-left:4px solid var(--warn);background:var(--warnbg);padding:10px 14px;border-radius:6px;margin:0 0 18px}
.notice.ok{border-color:var(--ok);background:var(--okbg)}.notice.risk{border-color:var(--risk);background:var(--riskbg)}
.section-title{margin:24px 0 10px;font-size:17px;color:var(--ink)}
.flow-panel{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:0 0 22px}
.flow-panel h2{margin:0 0 4px;font-size:17px}.flow-sub{color:var(--mute);font-size:13px;margin:0 0 10px}
.flow-legend{display:flex;flex-wrap:wrap;gap:12px;margin:0 0 10px;font-size:12px;color:var(--mute)}
.flow-legend span{display:inline-flex;align-items:center;gap:5px}
.swatch{display:inline-block;width:11px;height:11px;border-radius:3px;border:1px solid rgba(0,0,0,.15)}
.flow-wrap{overflow-x:auto;border:1px solid #eaecf0;border-radius:8px;background:#fcfcfd;padding:8px}
.flow-wrap svg{display:block;max-width:100%;height:auto}
.flow-wrap a{text-decoration:none}
.card{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--neutral);border-radius:8px;padding:14px 16px;margin:0}
.card.target{border-left-color:var(--target)}.card.chain{border-left-color:#344054}.card.missing{border-style:dashed;border-left-color:#98a2b3;background:#fcfcfd}
.card.risk{border-left-color:var(--risk)}.card.warn{border-left-color:var(--warn)}.card.ok{border-left-color:var(--ok)}
.card-head{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px}
.card h3{margin:0 0 2px;font-size:17px}.meta{color:var(--mute);font-size:13px;display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:6px}
.kv{display:grid;grid-template-columns:168px 1fr;gap:4px 12px;margin:8px 0 0;font-size:14px}
.kv dt{color:var(--mute);font-weight:500}.kv dd{margin:0;word-break:break-word}
.muted{color:var(--mute);font-style:italic}
.bounds-box{margin-top:10px;padding:8px 10px;background:#f9fafb;border:1px solid #eaecf0;border-radius:6px}
.bounds-title{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.03em;color:var(--mute);margin-bottom:4px}
.bounds-grid{display:grid;grid-template-columns:80px 1fr;gap:3px 10px;margin:0;font-size:13.5px}
.bounds-grid dt{color:var(--mute);font-weight:600}.bounds-grid dd{margin:0;word-break:break-word}
.party-list{margin:0;padding-left:18px}.party-list li{margin:0}
details.more{margin-top:10px;border-top:1px solid #eaecf0;padding-top:8px}
details.more summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--target);user-select:none}
details.more .kv{margin-top:8px;font-size:13.5px}
.link{display:flex;align-items:center;gap:10px;margin:0 0 0 28px;padding:8px 0 8px 18px;border-left:2px solid var(--line);color:var(--mute);font-size:13px}
.attached{margin:8px 0 0 30px;padding-left:16px;border-left:2px dashed var(--line);display:grid;gap:10px}
.attached .card{padding:12px 14px}.attached h3{font-size:15.5px}.flags{margin-top:10px;display:flex;flex-wrap:wrap;gap:6px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin-top:22px}.panel h2{margin:0 0 6px;font-size:16px}
.disc{margin-top:26px;color:var(--mute);font-size:12.5px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left}
@media print{body{background:#fff}.wrap{padding:0}details.more{display:block}}
"""

_NOT_STATED = "Not stated in deed"


def _doc_anchor_id(doc_id: str) -> str:
    safe = "".join(ch if ch.isalnum() else "-" for ch in str(doc_id))
    return f"doc-{safe}"


def _kv(label: str, value: Any) -> str:
    if value is None or value == "" or value == []:
        return ""
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    return f"<dt>{_E(label)}</dt><dd>{_E(str(value))}</dd>"


def _kv_or_missing(label: str, value: Optional[str], missing_text: str = _NOT_STATED) -> str:
    if value:
        return f"<dt>{_E(label)}</dt><dd>{_E(str(value))}</dd>"
    return f"<dt>{_E(label)}</dt><dd><span class='muted'>{_E(missing_text)}</span></dd>"


def _kv_parties(label: str, names: Sequence[str]) -> str:
    if not names:
        return f"<dt>{_E(label)}</dt><dd><span class='muted'>{_E(_NOT_STATED)}</span></dd>"
    if len(names) == 1:
        return f"<dt>{_E(label)}</dt><dd>{_E(names[0])}</dd>"
    items = "".join(f"<li>{_E(nm)}</li>" for nm in names)
    return f"<dt>{_E(label)} ({len(names)})</dt><dd><ol class='party-list'>{items}</ol></dd>"


def _prov_text(p: Dict[str, Any]) -> str:
    if not p or not p.get("source_pdf"):
        return ""
    page = p.get("source_page")
    end = p.get("source_page_end")
    pages = "" if page is None else (f", page {page}" if end in (None, page) else f", pages {page}-{end}")
    serial = "" if p.get("ec_serial") is None else f", EC serial {p['ec_serial']}"
    if not pages and not serial:
        return f"{p['source_pdf']} (page and EC serial not on record)"
    return f"{p['source_pdf']}{pages}{serial}"


_FLAG_LABELS = {
    "CITED_NOT_ON_RECORD": "Cited, but the document is not in the evidence",
    "DATE_NOT_ON_RECORD": "Date not on record",
    "DATE_UNPARSEABLE": "Date could not be read (shown as written)",
    "DATE_BEFORE_PREDECESSOR": "Dated before its predecessor (not corrected)",
    "PARTIES_NOT_ON_RECORD": "Parties not on record",
    "EXTENT_NOT_ON_RECORD": "Extent not on record",
    "PROVENANCE_NOT_ON_RECORD": "Source PDF and page not on record",
    "PROVENANCE_PAGE_NOT_ON_RECORD": "Source PDF recorded; page and EC serial not on record",
    "SURVEY_LABEL_REJECTED": "Survey number not read (a field label was captured instead)",
    "DISCHARGE_DOCUMENT_NOT_IN_EVIDENCE": "Discharge document not in the evidence",
    FLAG_NO_DETERMINED_CHAIN_BASIS: "Shown without a determined chain basis",
}


_EXTENT_LABELS = {
    "parent_deed": "Oldest parent deed",
    "parent_extent_sqft": "Parent extent (sq.ft)",
    "parent_extent_status": "Parent extent status",
    "total_conveyed_sqft": "Total conveyed out of the parent (sq.ft)",
    "remaining_sqft": "Remaining with the parent owner (sq.ft)",
    "extent_relation_code": "Extent relation (whole chain)",
    "ledger_status": "Extent ledger status",
    "target_extent_relation_code": "Extent relation (target deed)",
    "conveyance_documents": "Conveyance documents counted",
}

_ENCUMBRANCE_STATUS_LABELS = {
    "NO_DISCHARGE_ON_RECORD (ACTIVE_HIGH_ALERT)": "Active — no discharge on record",
    "NO_DISCHARGE_ON_RECORD": "Active — no discharge on record",
    "DISCHARGED_ON_RECORD": "Discharged on record",
    "DISCHARGED": "Discharged on record",
    "UNVERIFIED_NO_EC_SEARCH": "Unverified (EC not searched)",
    "SUBSISTING_ON_RECORD": "Subsisting on record",
    "COURT_RELEASE_RECORD": "Court order released",
}

_ALTERATION_LABELS = {
    "BUILDING_CONSTRUCTED": "Building constructed on the parcel",
    "EXTENT_CHANGE": "Land area changed from the parent deed",
    "PLOT_FORMATION_FROM_PARENT_LAND": "Plot formed from parent land",
    "SURVEY_SUBDIVISION": "Survey number sub-divided",
    "LAND_USE_CONVERSION": "Land use converted",
    "AMALGAMATION": "Plots amalgamated",
}

_POST_EVENT_LABELS = {
    "POST_TARGET_MORTGAGE_ACTIVE": "Active mortgage registered after the target deed",
    "POST_TARGET_MORTGAGE_DISCHARGED": "Discharged mortgage registered after the target deed",
    "POST_TARGET_SALE": "Sale registered after the target deed",
    "POST_TARGET_GIFT": "Gift or settlement registered after the target deed",
    "POST_TARGET_CONVEYANCE": "Conveyance registered after the target deed",
    "POST_TARGET_CANCELLATION": "Cancellation deed registered after the target deed",
    "POST_TARGET_RECTIFICATION": "Rectification deed registered after the target deed",
    "POST_TARGET_COURT_ORDER": "Court order or attachment registered after the target deed",
    "POST_TARGET_LEASE": "Lease registered after the target deed",
}

_EDGE_BASIS_LABELS = {
    EdgeBasis.PR_CITATION: "PR citation",
    EdgeBasis.CITES_CHAIN_DEED: "Cites chain deed",
    EdgeBasis.SAME_PARCEL_IDENTITY_TRACE: "Same parcel trace",
    EdgeBasis.POST_TARGET_SWEEP: "Post-target sweep",
    EdgeBasis.VERIFIED_DISCHARGE_MATCH: "Verified discharge",
    EdgeBasis.DISPLAY_ANCHOR_TARGET: "Display anchor only",
}

_CONTINUITY_LABELS = {
    "INTACT": "Intact",
    "INTACT_WITH_RELEASE": "Intact (with release)",
    "UNVERIFIED_LINK": "Unverified link",
    "BRIDGED_WITH_POA": "Bridged via POA",
    "BRIDGED_WITH_LEGAL_HEIR": "Bridged via legal heir",
    "BRIDGED_WITH_STATUTORY_AUCTION": "Bridged via auction",
    "JOINT_OWNER_GAP": "Joint owner gap",
    "BROKEN": "Broken",
    "NOT_EVALUATED": "Not evaluated",
}


def _extent_value(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(_extent_value(x) for x in v)
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:,.2f}"
    s = str(v)
    return s.replace("_", " ").lower() if s.isupper() and "_" in s else s


def _human(code: Any) -> str:
    return str(code or "").replace("_", " ").strip().lower()


def _finding_sentence(f: Dict[str, Any]) -> str:
    """One plain-language sentence for a node finding; never emits raw developer tokens."""
    kind = f.get("kind")
    if kind == "ENCUMBRANCE_STATUS":
        enc_type = _human(f.get("encumbrance_type") or "encumbrance").capitalize()
        raw_status = str(f.get("status") or "")
        st_label = _ENCUMBRANCE_STATUS_LABELS.get(raw_status) or _human(raw_status).capitalize() or "Recorded"
        text = f"{enc_type}: {st_label}"
        if f.get("amount"):
            text += f" · Amount: {f['amount']}"
        else:
            text += f" · Amount: {_NOT_STATED}"
        if f.get("lender"):
            text += f" · Lender: {', '.join(map(str, f['lender']))}"
        if f.get("discharge_document_id"):
            text += f" · Discharged by Doc {f['discharge_document_id']}"
        return text
    if kind == "ALTERATION":
        alt_code = str(f.get("type") or "")
        return _ALTERATION_LABELS.get(alt_code) or f"Property change recorded: {_human(alt_code)}"
    if kind in ("CANCELLATION", "RECTIFICATION"):
        verb = "Cancels" if kind == "CANCELLATION" else "Rectifies"
        docs = ", ".join(map(str, f.get("chain_documents") or [])) or "none identified"
        text = f"{verb} chain document(s): {docs}"
        if f.get("referenced_documents"):
            text += f" (refers to {', '.join(map(str, f['referenced_documents']))})"
        return text
    if kind == "POST_TARGET_EVENT":
        ev_code = str(f.get("event_type") or "")
        text = _POST_EVENT_LABELS.get(ev_code) or f"Registered after the target deed ({_human(ev_code)})"
        if f.get("scope"):
            text += f" — {_human(f['scope'])}"
        if f.get("executed_by_target_owner") is not None:
            who = "executed by the target owner" if f["executed_by_target_owner"] else "not executed by the target owner"
            text += f", {who}"
        return text
    # Fallback: never emit raw developer key tokens such as kind:/type:/status:/severity:/scope:
    vals = []
    for k, v in f.items():
        if k in ("kind", "severity") or v in (None, "", []):
            continue
        if isinstance(v, list):
            vals.append(", ".join(str(x) for x in v))
        elif isinstance(v, bool):
            vals.append("yes" if v else "no")
        else:
            vals.append(_human(v) if str(v).isupper() and "_" in str(v) else str(v))
    return " · ".join(vals) or _human(kind).capitalize() or "Recorded finding"


def _reg_summary(reg: Optional[Dict[str, Optional[str]]]) -> str:
    reg = reg or {}
    book = f"Book {reg['book_no']}" if reg.get("book_no") else "Book not stated"
    vol = f"Vol {reg['volume_no']}" if reg.get("volume_no") else "Volume not stated"
    page = f"Page {reg['page_no']}" if reg.get("page_no") else "Page not stated"
    return f"{book} · {vol} · {page}"


def _location_summary(loc: Optional[Dict[str, Optional[str]]]) -> str:
    loc = loc or {}
    parts = [
        f"Village: {loc['village'] or _NOT_STATED}",
        f"Taluk: {loc['taluk'] or _NOT_STATED}",
        f"District: {loc['district'] or _NOT_STATED}",
    ]
    if loc.get("street"):
        parts.append(f"Street: {loc['street']}")
    return " · ".join(parts)


def _trunc(text: str, limit: int) -> str:
    s = str(text or "").strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


# ----------------------------------------------------------------------------------------
# Inline SVG Flow-Chart (pure Python, deterministic, self-contained, zero network/JS)
# ----------------------------------------------------------------------------------------
_SVG_COLORS = {
    "target": ("#eff8ff", "#175cd3", "#175cd3"),
    "chain": ("#ffffff", "#344054", "#344054"),
    "missing": ("#f2f4f7", "#98a2b3", "#667085"),
    "risk": ("#fef3f2", "#b42318", "#b42318"),
    "ok": ("#ecfdf3", "#067647", "#067647"),
    "warn": ("#fffaeb", "#b54708", "#b54708"),
    "neutral": ("#ffffff", "#667085", "#475467"),
}


def _render_flowchart_svg(tree: Dict[str, Any]) -> str:
    """Render an inline HTML5 SVG diagram directly from tree['chain'], tree['nodes'], tree['edges']."""
    nodes_list: List[Dict[str, Any]] = tree.get("nodes") or []
    edges: List[Dict[str, Any]] = tree.get("edges") or []
    chain: List[str] = list(tree.get("chain") or [])
    node_map = {n["document_id"]: n for n in nodes_list}
    node_order = {n["document_id"]: idx for idx, n in enumerate(nodes_list)}

    children: Dict[str, List[str]] = {}
    for e in edges:
        if e.get("edge_type") in (EdgeType.ATTACHED_TO, EdgeType.DISCHARGES):
            parent_id, child_id = e.get("to"), e.get("from")
            if parent_id in node_map and child_id in node_map and child_id != parent_id:
                kids = children.setdefault(parent_id, [])
                if child_id not in kids:
                    kids.append(child_id)
    for parent_id in children:
        children[parent_id].sort(key=lambda d: node_order.get(d, 0))

    BOX_W = 248
    BOX_H = 88
    COL_GAP = 172
    ROW_GAP = 54
    PAD_X = 24
    PAD_Y = 24

    placed: Dict[str, Tuple[int, int]] = {}  # doc_id -> (col, row_slot)

    def _subtree_slots(doc_id: str, seen: Set[str]) -> int:
        kids = [k for k in children.get(doc_id, []) if k not in seen]
        if not kids:
            return 1
        total = 0
        for k in kids:
            total += _subtree_slots(k, seen | {k})
        return max(1, total)

    def _place_attached(parent_id: str, col: int, start_row: int, seen: Set[str]) -> int:
        kids = [k for k in children.get(parent_id, []) if k not in seen]
        cur = start_row
        for k in kids:
            placed[k] = (col, cur)
            sub_used = _place_attached(k, col + 1, cur, seen | {k})
            cur += max(1, sub_used)
        return cur - start_row

    cur_row = 0
    visited: Set[str] = set(chain)
    for c in chain:
        if c not in node_map:
            continue
        placed[c] = (0, cur_row)
        used = _place_attached(c, 1, cur_row, visited)
        cur_row += max(1, used)

    # Safety net: place any node not reached above so every JSON node appears in the diagram
    for n in nodes_list:
        did = n["document_id"]
        if did not in placed:
            placed[did] = (0, cur_row)
            cur_row += 1

    max_col = max((c for c, _ in placed.values()), default=0)
    max_row = max((r for _, r in placed.values()), default=0)
    coords: Dict[str, Tuple[int, int]] = {
        did: (PAD_X + col * (BOX_W + COL_GAP), PAD_Y + row * (BOX_H + ROW_GAP))
        for did, (col, row) in placed.items()
    }
    svg_w = PAD_X * 2 + (max_col + 1) * BOX_W + max_col * COL_GAP
    svg_h = PAD_Y * 2 + (max_row + 1) * BOX_H + max_row * ROW_GAP

    edge_svg: List[str] = []
    for e in edges:
        src, dst = e.get("from"), e.get("to")
        if src not in coords or dst not in coords:
            continue
        sx, sy = coords[src]
        dx, dy = coords[dst]
        etype = e.get("edge_type")
        basis = e.get("basis", "")
        basis_txt = _EDGE_BASIS_LABELS.get(basis, _human(basis).capitalize())

        if etype == EdgeType.OWNERSHIP_LINK:
            x1, y1 = sx + BOX_W // 2, sy + BOX_H
            x2, y2 = dx + BOX_W // 2, dy
            cont = e.get("continuity", "NOT_EVALUATED")
            cont_lbl = _CONTINUITY_LABELS.get(cont, _human(cont).capitalize())
            c_cls = _CONTINUITY_CLASS.get(cont, "neutral")
            stroke = "#067647" if c_cls == "ok" else ("#b42318" if c_cls == "risk" else "#b54708")
            marker = "arr-ok" if c_cls == "ok" else ("arr-risk" if c_cls == "risk" else "arr-warn")
            mid_y = (y1 + y2) // 2
            lbl = f"{basis_txt} · {cont_lbl}"
            pill_w = max(116, len(lbl) * 6 + 18)
            edge_svg.append(
                f"<g class='svg-edge' data-edge-type='{_E(etype)}' data-from='{_E(src)}' data-to='{_E(dst)}' data-basis='{_E(basis)}'>"
                f"<path d='M {x1} {y1} L {x2} {y2 - 2}' fill='none' stroke='{stroke}' stroke-width='2.2' marker-end='url(#{marker})'/>"
                f"<rect x='{x1 - pill_w // 2}' y='{mid_y - 11}' width='{pill_w}' height='22' rx='11' fill='#ffffff' stroke='{stroke}' stroke-width='1.1'/>"
                f"<text x='{x1}' y='{mid_y + 4}' text-anchor='middle' font-size='11' font-weight='600' fill='{stroke}'>{_E(lbl)}</text>"
                f"</g>"
            )
        else:
            # ATTACHED_TO or DISCHARGES: src sits to the right of dst; arrow points src -> dst
            x1, y1 = sx, sy + BOX_H // 2
            x2, y2 = dx + BOX_W, dy + BOX_H // 2
            is_dis = (etype == EdgeType.DISCHARGES)
            stroke = "#067647" if is_dis else ("#b54708" if basis == EdgeBasis.DISPLAY_ANCHOR_TARGET else "#475467")
            dash = " stroke-dasharray='5 4'" if (not is_dis and basis != EdgeBasis.CITES_CHAIN_DEED) else ""
            marker = "arr-ok" if is_dis else ("arr-warn" if basis == EdgeBasis.DISPLAY_ANCHOR_TARGET else "arr-neutral")
            trunk_x = x2 + 28
            d_path = f"M {x1} {y1} L {trunk_x} {y1} L {trunk_x} {y2} L {x2 + 2} {y2}"
            pill_w = max(92, len(basis_txt) * 6 + 16)
            span_mid = (trunk_x + x1) // 2
            pill_x = max(trunk_x + 8, min(x1 - pill_w - 8, span_mid - pill_w // 2))
            pill_y = y1 - 10
            edge_svg.append(
                f"<g class='svg-edge' data-edge-type='{_E(etype)}' data-from='{_E(src)}' data-to='{_E(dst)}' data-basis='{_E(basis)}'>"
                f"<path d='{d_path}' fill='none' stroke='{stroke}' stroke-width='1.8'{dash} marker-end='url(#{marker})'/>"
                f"<rect x='{pill_x}' y='{pill_y}' width='{pill_w}' height='20' rx='10' fill='#ffffff' stroke='{stroke}' stroke-width='1'/>"
                f"<text x='{pill_x + pill_w // 2}' y='{pill_y + 14}' text-anchor='middle' font-size='10.5' font-weight='600' fill='{stroke}'>{_E(basis_txt)}</text>"
                f"</g>"
            )

    node_svg: List[str] = []
    for n in nodes_list:
        did = n["document_id"]
        x, y = coords[did]
        cls = _ROLE_CLASS.get(n["role"], "neutral")
        fill, border, accent = _SVG_COLORS.get(cls, _SVG_COLORS["neutral"])
        dash = " stroke-dasharray='5 4'" if cls == "missing" else ""
        role_txt = _trunc(_ROLE_LABEL.get(n["role"], n["role"]), 24)
        nat_txt = _trunc(n.get("nature") or ("Not in evidence" if cls == "missing" else "Deed"), 34)
        date_txt = n["registration_date_raw"] if n["date_status"] != DATE_NOT_ON_RECORD else "Date not on record"
        if n["role"] == NodeRole.ENCUMBRANCE or n.get("nature_category") == "MORTGAGE":
            amt = _mortgage_amount_text(n.get("financials"), short=True) or "Amount not stated"
            line3 = _trunc(f"{date_txt} · {amt}", 36)
        elif cls == "missing":
            line3 = "Cited parent — absent from record"
        else:
            fin = n.get("financials") or {}
            con = fin.get("consideration_value_raw")
            sub_bits = [date_txt]
            if con:
                sub_bits.append(con)
            elif n.get("survey_number"):
                sub_bits.append(f"SF {n['survey_number']}")
            line3 = _trunc(" · ".join(sub_bits), 36)

        anchor = _doc_anchor_id(did)
        node_svg.append(
            f"<g class='svg-node' data-doc-id='{_E(did)}' data-role='{_E(n['role'])}'>"
            f"<a href='#{_E(anchor)}'>"
            f"<rect x='{x}' y='{y}' width='{BOX_W}' height='{BOX_H}' rx='8' fill='{fill}' stroke='{border}' stroke-width='1.5'{dash}/>"
            f"<rect x='{x}' y='{y}' width='6' height='{BOX_H}' rx='3' fill='{accent}'/>"
            f"<text x='{x + 15}' y='{y + 23}' font-size='13.5' font-weight='700' fill='#1d2433'>Doc {_E(did)}</text>"
            f"<text x='{x + BOX_W - 10}' y='{y + 22}' text-anchor='end' font-size='10' font-weight='600' fill='{accent}'>{_E(role_txt)}</text>"
            f"<text x='{x + 15}' y='{y + 46}' font-size='12' fill='#344054'>{_E(nat_txt)}</text>"
            f"<text x='{x + 15}' y='{y + 68}' font-size='11' fill='#667085'>{_E(line3)}</text>"
            f"</a></g>"
        )

    defs = (
        "<defs>"
        "<marker id='arr-ok' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        "<path d='M 0 1 L 10 5 L 0 9 z' fill='#067647'/></marker>"
        "<marker id='arr-warn' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        "<path d='M 0 1 L 10 5 L 0 9 z' fill='#b54708'/></marker>"
        "<marker id='arr-risk' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        "<path d='M 0 1 L 10 5 L 0 9 z' fill='#b42318'/></marker>"
        "<marker id='arr-neutral' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
        "<path d='M 0 1 L 10 5 L 0 9 z' fill='#475467'/></marker>"
        "</defs>"
    )
    svg = (
        f"<svg viewBox='0 0 {svg_w} {svg_h}' width='{svg_w}' height='{svg_h}' role='img' "
        f"aria-label='Title chain flow chart for document {_E(tree['target_document_id'])}'>"
        f"{defs}{''.join(edge_svg)}{''.join(node_svg)}</svg>"
    )
    legend = (
        "<div class='flow-legend'>"
        "<span><i class='swatch' style='background:#ffffff;border-color:#344054'></i>Chain deed</span>"
        "<span><i class='swatch' style='background:#eff8ff;border-color:#175cd3'></i>Target deed</span>"
        "<span><i class='swatch' style='background:#fef3f2;border-color:#b42318'></i>Encumbrance / alteration</span>"
        "<span><i class='swatch' style='background:#ecfdf3;border-color:#067647'></i>Discharge / release</span>"
        "<span><i class='swatch' style='background:#fffaeb;border-color:#b54708'></i>Post-target / outside chain</span>"
        "<span><i class='swatch' style='background:#f2f4f7;border-style:dashed;border-color:#98a2b3'></i>Cited, not on record</span>"
        "</div>"
    )
    return (
        "<div class='flow-panel'>"
        "<h2>Title chain flow chart</h2>"
        "<p class='flow-sub'>Generated directly from the verified graph in 07_title_tree.json. "
        "Ownership flows top to bottom on the left; attached encumbrances, discharges and other records branch to the right with their recorded link basis. "
        "Click any box to jump to its full card below.</p>"
        f"{legend}<div class='flow-wrap'>{svg}</div></div>"
    )


def _render_boundaries_box(boundaries: Optional[Dict[str, Optional[str]]]) -> str:
    b = boundaries or {}
    rows = []
    for key, label in (("north", "North"), ("south", "South"), ("east", "East"), ("west", "West")):
        val = b.get(key)
        if val:
            rows.append(f"<dt>{label}</dt><dd>{_E(str(val))}</dd>")
        else:
            rows.append(f"<dt>{label}</dt><dd><span class='muted'>{_E(_NOT_STATED)}</span></dd>")
    return (
        "<div class='bounds-box'>"
        "<div class='bounds-title'>Four boundaries (as stated in deed / EC)</div>"
        f"<dl class='bounds-grid'>{''.join(rows)}</dl>"
        "</div>"
    )


def _render_node(n: Dict[str, Any]) -> str:
    cls = _ROLE_CLASS.get(n["role"], "neutral")
    anchor = _doc_anchor_id(n["document_id"])
    date_txt = n["registration_date_raw"] if n["date_status"] != DATE_NOT_ON_RECORD else "Date not on record"
    head_title = f"<h3>Doc {_E(n['document_id'])}"
    if n.get("nature"):
        head_title += f" &middot; {_E(n['nature'])}"
    head_title += "</h3>"

    is_placeholder = n.get("evidence_status") == EVIDENCE_CITED_NOT_ON_RECORD
    is_encumbrance = n["role"] == NodeRole.ENCUMBRANCE or n.get("nature_category") == "MORTGAGE"

    # Prominent amount badge on encumbrance cards
    amt_pill = ""
    if not is_placeholder and is_encumbrance:
        m_amt = _mortgage_amount_text(n.get("financials"), short=True)
        if m_amt:
            amt_pill = f"<span class='badge risk'>Amount: {_E(m_amt)}</span>"
        else:
            amt_pill = f"<span class='badge neutral'>Amount: {_E(_NOT_STATED)}</span>"

    head = f"<div class='card-head'>{head_title}{amt_pill}</div>"
    meta = f"<div class='meta'><span class='badge {cls}'>{_E(_ROLE_LABEL.get(n['role'], n['role']))}</span><span>{_E(str(date_txt))}</span></div>"

    if is_placeholder:
        rows = _kv("Unfollowed citations", n["unfollowed_citations"])
        body_html = (
            "<p class='muted' style='margin:6px 0 0;font-size:13.5px'>"
            "This document is cited by its successor, but is not present in the deeds or EC records examined. "
            "No date, parties, boundaries, amount or property details are shown.</p>"
            + (f"<dl class='kv'>{rows}</dl>" if rows else "")
        )
        details_html = ""
        bounds_html = ""
    else:
        fin = n.get("financials") or {}
        loc = n.get("location") or {}
        reg = n.get("registration") or {}

        # Survey number row — never hide a rejected label
        if n.get("survey_number_status") == T.SURVEY_LABEL_REJECTED or "SURVEY_LABEL_REJECTED" in (n.get("flags") or []):
            survey_row = (
                "<dt>Survey no.</dt>"
                "<dd><span class='badge warn'>Not on record — source captured a field label instead of a survey code (confirm manually)</span></dd>"
            )
        else:
            survey_row = _kv_or_missing("Survey no.", n.get("survey_number"))

        # Amount row
        if is_encumbrance:
            amount_row = _kv_or_missing("Mortgage / loan amount", _mortgage_amount_text(fin))
        else:
            amount_row = _kv_or_missing("Consideration value", fin.get("consideration_value_raw"))

        sro_disp = official_sro_full(reg.get("sro_name")) if reg.get("sro_name") else None
        loc_disp = dict(loc)
        if loc_disp.get("district"):
            loc_disp["district"] = official_district_name(loc_disp["district"])

        rows = "".join([
            _kv_parties("From (executant)", n["executants"]),
            _kv_parties("To (claimant)", n["claimants"]),
            amount_row,
            _kv_or_missing("SRO", sro_disp),
            _kv("Registration particulars", _reg_summary(reg)),
            _kv("Location", _location_summary(loc_disp)),
            _kv_or_missing("Plot", n.get("plot")),
            survey_row,
            _kv_or_missing("Extent (sq.ft)", f"{n['extent_sqft']:,.2f}" if n.get("extent_sqft") else None),
            _kv("Cites", n["pr_cited"]),
            _kv("Other citations not followed", n["unfollowed_citations"]),
            _kv("Source", _prov_text(n["provenance"]) or None),
            _kv("Review items", n["handoff_candidate_ids"]),
        ])
        body_html = f"<dl class='kv'>{rows}</dl>"
        bounds_html = _render_boundaries_box(n.get("boundaries"))

        # Collapsible full details section (zero JS, native HTML5 <details>)
        unit_bits = [
            f"{lbl}: {loc[k]}"
            for k, lbl in (("ward", "Ward"), ("block", "Block"), ("door", "Door"), ("flat", "Flat"), ("floor", "Floor"))
            if loc.get(k)
        ]
        detail_rows = "".join([
            _kv_or_missing("SRO name", sro_disp),
            _kv_or_missing("Book no.", reg.get("book_no")),
            _kv_or_missing("Volume no.", reg.get("volume_no")),
            _kv_or_missing("Page no.", reg.get("page_no")),
            _kv_or_missing("Execution date", reg.get("execution_date")),
            _kv_or_missing("Presentation date", reg.get("presentation_date")),
            _kv_or_missing("Registration date", reg.get("registration_date") or n.get("registration_date_raw")),
            _kv_or_missing("Village", loc.get("village")),
            _kv_or_missing("Street", loc.get("street")),
            _kv_or_missing("Taluk", loc.get("taluk")),
            _kv_or_missing("District", loc_disp.get("district")),
            _kv_or_missing("Property type", loc.get("property_type")),
            _kv("Unit / address details", " · ".join(unit_bits)) if unit_bits else "",
            _kv_or_missing("Consideration value", fin.get("consideration_value_raw")),
            _kv_or_missing("Market value", fin.get("market_value_raw")),
            _kv_parties("All executants", n["executants"]),
            _kv_parties("All claimants", n["claimants"]),
            _kv_or_missing("Schedule remarks", n.get("schedule_remarks")),
            _kv_or_missing("Source provenance", _prov_text(n["provenance"]) or None, missing_text="Not on record"),
        ])
        details_html = (
            "<details class='more'>"
            "<summary>Full registration &amp; property details</summary>"
            f"<dl class='kv'>{detail_rows}</dl>"
            "</details>"
        )

    finds = []
    for f in n["findings"]:
        is_high = (
            f.get("severity") in ("HIGH_RISK_DEFECT", "HIGH")
            or (f.get("kind") == "ENCUMBRANCE_STATUS" and "NO_DISCHARGE" in str(f.get("status") or ""))
        )
        finds.append(f"<span class='badge {'risk' if is_high else 'warn'}'>{_E(_finding_sentence(f))}</span>")
    flags = "".join(f"<span class='badge neutral'>{_E(_FLAG_LABELS.get(fl, fl.replace('_', ' ').capitalize()))}</span>"
                    for fl in n["flags"])
    extras = f"<div class='flags'>{''.join(finds)}{flags}</div>" if (finds or flags) else ""
    return f"<div id='{_E(anchor)}' class='card {cls}'>{head}{meta}{body_html}{bounds_html}{extras}{details_html}</div>"


def render_title_tree_html(tree: Dict[str, Any]) -> str:
    nodes = {n["document_id"]: n for n in tree["nodes"]}
    chain: List[str] = tree["chain"]
    summary = tree.get("summary") or {}
    ver = tree.get("verification") or {}
    top = tree["chain_top"]

    children: Dict[str, List[str]] = {}
    for e in tree["edges"]:
        if e["edge_type"] in (EdgeType.ATTACHED_TO, EdgeType.DISCHARGES):
            children.setdefault(e["to"], []).append(e["from"])

    def _attached(doc_id: str, depth: int = 0) -> str:
        kids = [k for k in children.get(doc_id, []) if k in nodes and depth < 4]
        if not kids:
            return ""
        out = []
        for k in kids:
            basis = next((e["basis"] for e in tree["edges"]
                          if e["from"] == k and e["to"] == doc_id and e["edge_type"] != EdgeType.OWNERSHIP_LINK), "")
            basis_lbl = _EDGE_BASIS_LABELS.get(basis, basis.replace("_", " ").lower())
            out.append(_render_node(nodes[k])
                       + f"<div class='meta' style='margin:-4px 0 0 4px'>Attached because: {_E(basis_lbl)}</div>"
                       + _attached(k, depth + 1))
        return f"<div class='attached'>{''.join(out)}</div>"

    link_by_pair = {(e["from"], e["to"]): e for e in tree["edges"] if e["edge_type"] == EdgeType.OWNERSHIP_LINK}
    parts: List[str] = []
    for i, d in enumerate(chain):
        if i > 0:
            e = link_by_pair.get((chain[i - 1], d), {})
            cont = e.get("continuity", "NOT_EVALUATED")
            extra = ""
            if e.get("unaccounted_predecessor_owners"):
                extra = f" &middot; unaccounted owner(s): {_E(', '.join(e['unaccounted_predecessor_owners']))}"
            if str(e.get("date_order", "")).startswith("ANOMALY"):
                extra += " &middot; <b>date order anomaly</b>"
            cont_lbl = _CONTINUITY_LABELS.get(cont, cont.replace("_", " "))
            parts.append(f"<div class='link'>&darr; <span class='badge {_CONTINUITY_CLASS.get(cont, 'neutral')}'>"
                         f"{_E(cont_lbl)}</span> <span>{_E(str(e.get('legal_bridge', '')).replace('_', ' ').lower())}{extra}</span></div>")
        parts.append(_render_node(nodes[d]) + _attached(d))

    top_cls = "ok" if top["top_status"] == ChainTopStatus.NO_PARENT_CITED else "warn"
    top_note = (f"<div class='notice {top_cls}'><b>Top of the tree: {_E(top['document_id'])}</b> "
                f"({_E(top['top_status'].replace('_', ' ').lower())}). {_E(top['note'])}</div>")
    ver_ok = bool(ver.get("passed"))
    ver_html = (f"<span class='badge {'ok' if ver_ok else 'risk'}'>Tree verification: "
                f"{'passed' if ver_ok else 'FAILED'} ({sum(1 for c in ver.get('checks', []) if c['passed'])}/{len(ver.get('checks', []))} checks)</span>")
    ver_warn = ""
    if not ver_ok:
        bad = "; ".join(f"{c['check_id']}: {c['detail']}" for c in ver.get("violations", []))
        ver_warn = f"<div class='notice risk'><b>This tree failed self-verification and must not be relied on.</b> {_E(bad)}</div>"

    ext = tree.get("extent_context")
    ext_html = ""
    if ext:
        rows = "".join(f"<tr><th>{_E(_EXTENT_LABELS.get(k, k.replace('_', ' ').capitalize()))}</th><td>{_E(_extent_value(v))}</td></tr>"
                       for k, v in ext.items() if v not in (None, "", []))
        ext_html = f"<div class='panel'><h2>Land area check against the oldest parent deed</h2><table>{rows}</table></div>"

    risk = summary.get("overall_title_risk")
    if risk == "CLEAR":
        risk_cls = "ok"
    elif risk in ("CONDITIONAL_CLEAR", "INCOMPLETE_EC_COVERAGE", "INCONCLUSIVE_EC_MISSING"):
        risk_cls = "warn"
    else:
        risk_cls = "risk"
    anchor_docs = summary.get("display_anchor_documents") or []
    anchor_warn = ""
    if anchor_docs:
        anchor_warn = (
            f"<div class='notice warn'><b>{len(anchor_docs)} record(s) are shown without a determined chain basis</b> "
            f"({_E(', '.join(map(str, anchor_docs)))}). They are listed against the target deed for display only; "
            "the engine could not establish how they relate to the ownership chain.</div>")
    badges = "".join([
        f"<span class='badge {risk_cls}'>Preliminary risk: {_E(str(risk))}</span>",
        f"<span class='badge neutral'>Ownership chain: {_E(str(summary.get('chain_continuity_status')))}</span>",
        f"<span class='badge neutral'>EC coverage: {_E(str(summary.get('ec_coverage_verdict')))}</span>",
        f"<span class='badge neutral'>{_E(str(summary.get('node_count')))} record(s), {_E(str(summary.get('edge_count')))} link(s)</span>",
        ver_html,
    ])
    flowchart_html = _render_flowchart_svg(tree)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Technical Audit Trail &amp; Title Tree - {_E(tree['target_document_id'])}</title><style>{_CSS}</style></head><body><div class='wrap'>"
        "<div class='notice neutral' style='background:#f1f5f9;border-color:#94a3b8;color:#1e293b;margin-top:0'>"
        "<b>Internal Technical Audit Trail — For Advocate / QA Review Only.</b> "
        "This file contains extraction provenance, matching basis, and automated verification checks. "
        "For the client-facing deliverable, open <b>Scrutiny_Report.html</b>."
        "</div>"
        f"<h1>Technical Audit Trail &amp; Title Tree: Doc {_E(tree['target_document_id'])}</h1>"
        f"<div class='sub'>Ownership history reconstructed from the registered documents on record ({_E(tree.get('run_label') or 'run')}). "
        "Oldest document first.</div>"
        f"<div class='badges'>{badges}</div>{ver_warn}{anchor_warn}{top_note}"
        f"{flowchart_html}"
        "<h2 class='section-title'>Document-by-document details</h2>"
        f"{''.join(parts)}{ext_html}"
        f"<div class='disc'>{_E(str(tree.get('scrutiny_disclaimer') or ''))}</div>"
        "</div></body></html>"
    )


# ----------------------------------------------------------------------------------------
# persistence
# ----------------------------------------------------------------------------------------
def write_title_tree(run_dir: str, tree: Dict[str, Any]) -> Dict[str, str]:
    """Write 07_title_tree.json plus the FINAL_OUTPUT copies. Returns the written paths."""
    payload = json.dumps(tree, indent=2, ensure_ascii=False, default=str) + "\n"
    final_dir = os.path.join(run_dir, FINAL_OUTPUT_DIRNAME)
    os.makedirs(final_dir, exist_ok=True)
    paths = {
        "run_json": os.path.join(run_dir, TREE_JSON_NAME),
        "final_json": os.path.join(final_dir, FINAL_TREE_JSON_NAME),
        "final_html": os.path.join(final_dir, FINAL_TREE_HTML_NAME),
    }
    for key in ("run_json", "final_json"):
        with open(paths[key], "w", encoding="utf-8", newline="\n") as fp:
            fp.write(payload)
    with open(paths["final_html"], "w", encoding="utf-8", newline="\n") as fp:
        fp.write(render_title_tree_html(tree))
    return paths
