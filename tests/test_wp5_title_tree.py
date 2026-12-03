"""WP-5 Offline Unit Tests: deterministic Title Tree (07_title_tree.json + FINAL_OUTPUT/Title_Tree.html).

Covers (0 network/portal calls):
  1. Basic two-deed chain: nodes, ownership link, files written, self-verification passed.
  2. NO INVENTED ROOT: oldest document with no PR cited is never declared a root; a parent that is
     cited but absent is a bare CITED_NOT_ON_RECORD placeholder carrying no facts.
  3. NO GUESSED DATES: blank / unparseable dates stay null with an explicit status, anomalies are
     flagged not corrected.
  4. Every non-chain record is attached through an edge that states its basis (citation / identity
     trace / post-target sweep / verified discharge).
  5. Determinism: reversed ledger input gives a byte-identical tree.
  6. Verifier actually bites: tampering with a finished tree makes specific checks fail.
  7. HTML is self-contained (no scripts / network) and escapes hostile text.
  8. Local helpers stay pinned to the engine's own provenance helper.
"""

import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.engine_c import title_tree_builder as TB
from engines.engine_c.title_scrutiny_engine import TitleScrutinyEngine

from test_scrutiny_rules_v1 import _base_chain, _make_entry, _write_run


def _scrutinize(run: str):
    report = TitleScrutinyEngine.scrutinize_run(run, target_plot="26", log_callback=lambda *_: None)
    tree = json.loads((Path(run) / "07_title_tree.json").read_text(encoding="utf-8"))
    return report, tree


def _node(tree, doc_id):
    return next(n for n in tree["nodes"] if n["document_id"] == doc_id)


def _edges(tree, **match):
    return [e for e in tree["edges"] if all(e.get(k) == v for k, v in match.items())]


def _failed(ver):
    return {c["check_id"] for c in ver["checks"] if not c["passed"]}


def _rich_scenario():
    parent, target = _base_chain()
    mort_active = _make_entry(
        "2010/2021", "MODTD", ["B. Murugan"], ["Axis Bank"], date="01-Jun-2021",
        survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=3, source_page=3)
    mort_paid = _make_entry(
        "2011/2021", "MODTD", ["B. Murugan"], ["State Bank of India"], date="10-Jul-2021",
        survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=4, source_page=4)
    receipt = _make_entry(
        "2012/2022", "Receipt", ["State Bank of India"], ["B. Murugan"], date="10-Feb-2022",
        survey="173/2H", plot="26", pr_docs=["2011/2021"], ec_serial=5, source_page=5)
    cancel = _make_entry(
        "901/2023", "Cancellation Deed", ["Venkatraman"], ["B. Murugan"], date="10-Jun-2023",
        survey="173/2H", plot="12", pr_docs=["1579/2021"], ec_serial=6, source_page=6)
    owner_sale = _make_entry(
        "2020/2022", "Sale", ["B. Murugan"], ["Subsequent Buyer"], date="10-Nov-2022",
        survey="173/2H", plot="26", pr_docs=["1579/2021"], ec_serial=7, source_page=7)
    return parent, target, [parent, target, mort_active, mort_paid, receipt, cancel, owner_sale]


def test_basic_chain_tree_is_written_verified_and_has_no_declared_root(tmp_path):
    parent, target = _base_chain()
    run = _write_run(tmp_path, [target, parent], [parent, target])
    report, tree = _scrutinize(run)

    assert tree["schema_version"] == TB.TREE_SCHEMA_VERSION
    assert tree["target_document_id"] == "1579/2021"
    assert tree["chain"] == ["2776/1983", "1579/2021"]
    assert [n["document_id"] for n in tree["nodes"]][:2] == ["2776/1983", "1579/2021"]
    assert _node(tree, "1579/2021")["role"] == TB.NodeRole.TARGET_DEED
    assert _node(tree, "2776/1983")["role"] == TB.NodeRole.CHAIN_DEED
    assert _node(tree, "2776/1983")["chain_position"] == 0

    link = _edges(tree, edge_type=TB.EdgeType.OWNERSHIP_LINK)
    assert len(link) == 1
    assert (link[0]["from"], link[0]["to"], link[0]["basis"]) == ("2776/1983", "1579/2021", TB.EdgeBasis.PR_CITATION)
    assert link[0]["continuity"] == "INTACT"
    assert link[0]["date_order"] == "CONSISTENT"

    top = tree["chain_top"]
    assert top["document_id"] == "2776/1983"
    assert top["top_status"] == TB.ChainTopStatus.NO_PARENT_CITED
    assert top["root_declared"] is False

    assert tree["verification"]["passed"] is True
    assert all(c["passed"] for c in tree["verification"]["checks"])

    final = Path(run) / "FINAL_OUTPUT"
    assert (final / "Title_Tree.html").is_file()
    assert (final / "Title_Tree.json").read_bytes() == (Path(run) / "07_title_tree.json").read_bytes()

    pointer = report["title_scrutiny_audit"]["title_tree"]
    assert pointer["status"] == "WRITTEN" and pointer["verification_passed"] is True
    assert pointer["json_file"] == "07_title_tree.json"
    reread = json.loads((Path(run) / "06_title_scrutiny_report.json").read_text(encoding="utf-8"))
    assert reread["title_scrutiny_audit"]["title_tree"] == pointer

    t = _node(tree, "1579/2021")
    assert t["plot"] == "26" and t["extent_sqft"] == 1200.0
    assert t["executants"] == ["Venkatraman"] and t["claimants"] == ["B. Murugan"]
    assert t["provenance"]["source_pdf"] == "Master_EC_173_2H.pdf" and t["provenance"]["source_page"] == 2


def test_cited_parent_not_on_record_is_a_bare_placeholder_never_a_root(tmp_path):
    _, target = _base_chain()
    run = _write_run(tmp_path, [target], [target])
    _, tree = _scrutinize(run)

    assert tree["chain"] == ["2776/1983", "1579/2021"]
    ghost = _node(tree, "2776/1983")
    assert ghost["role"] == TB.NodeRole.CITED_PARENT_NOT_ON_RECORD
    assert ghost["evidence_status"] == TB.EVIDENCE_CITED_NOT_ON_RECORD
    for empty in ("nature", "nature_category", "registration_date_raw", "date_iso", "plot",
                  "survey_number", "extent_sqft"):
        assert ghost[empty] is None, empty
    assert ghost["executants"] == [] and ghost["claimants"] == []
    assert all(v is None for v in ghost["provenance"].values())
    assert ghost["flags"] == ["CITED_NOT_ON_RECORD"]

    assert tree["chain_top"]["top_status"] == TB.ChainTopStatus.CITED_NOT_ON_RECORD
    assert tree["chain_top"]["root_declared"] is False
    assert not any("ROOT" in n["role"] for n in tree["nodes"])
    assert tree["summary"]["cited_not_on_record_count"] == 1
    assert tree["verification"]["passed"] is True
    assert _edges(tree, edge_type=TB.EdgeType.OWNERSHIP_LINK)[0]["continuity"] == "UNVERIFIED_LINK"


def test_target_without_parent_citation_is_chain_of_one_with_no_parent_cited(tmp_path):
    _, target = _base_chain()
    target = copy.deepcopy(target)
    target["pr_lineage"] = {"pr_documents": [], "pr_raw": ""}
    run = _write_run(tmp_path, [target], [target])
    _, tree = _scrutinize(run)

    assert tree["chain"] == ["1579/2021"]
    assert tree["chain_top"]["top_status"] == TB.ChainTopStatus.NO_PARENT_CITED
    assert tree["chain_top"]["document_id"] == "1579/2021"
    assert tree["chain_top"]["root_declared"] is False
    assert _edges(tree, edge_type=TB.EdgeType.OWNERSHIP_LINK) == []
    assert tree["verification"]["passed"] is True


def test_dates_are_never_guessed_and_order_anomalies_are_flagged_not_fixed(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    parent["registration_particulars"]["dates"] = {"registration_date": "", "execution_date": ""}
    run = _write_run(tmp_path / "blank", [target, parent], [parent, target])
    _, tree = _scrutinize(run)
    p = _node(tree, "2776/1983")
    assert p["date_iso"] is None and p["registration_date_raw"] is None
    assert p["date_status"] == TB.DATE_NOT_ON_RECORD
    assert "DATE_NOT_ON_RECORD" in p["flags"]
    assert _edges(tree, edge_type=TB.EdgeType.OWNERSHIP_LINK)[0]["date_order"] == "NOT_VERIFIABLE_DATE_NOT_ON_RECORD"
    assert tree["verification"]["passed"] is True

    parent2, target2 = _base_chain()
    parent2 = copy.deepcopy(parent2)
    parent2["registration_particulars"]["dates"] = {"registration_date": "31st Marchish 83", "execution_date": ""}
    run2 = _write_run(tmp_path / "garbled", [target2, parent2], [parent2, target2])
    _, tree2 = _scrutinize(run2)
    p2 = _node(tree2, "2776/1983")
    assert p2["date_status"] == TB.DATE_UNPARSEABLE
    assert p2["registration_date_raw"] == "31st Marchish 83" and p2["date_iso"] is None
    assert tree2["verification"]["passed"] is True

    parent3, target3 = _base_chain()
    parent3 = copy.deepcopy(parent3)
    parent3["registration_particulars"]["dates"] = {"registration_date": "10-Mar-2030", "execution_date": ""}
    run3 = _write_run(tmp_path / "anomaly", [target3, parent3], [parent3, target3])
    _, tree3 = _scrutinize(run3)
    assert _node(tree3, "2776/1983")["date_iso"] == "2030-03-10"
    assert _edges(tree3, edge_type=TB.EdgeType.OWNERSHIP_LINK)[0]["date_order"] == \
        "ANOMALY_SUCCESSOR_DATED_BEFORE_PREDECESSOR"
    assert "DATE_BEFORE_PREDECESSOR" in _node(tree3, "1579/2021")["flags"]


def test_non_chain_records_are_attached_with_explicit_basis(tmp_path):
    parent, target, ledger = _rich_scenario()
    run = _write_run(tmp_path, [target, parent], ledger)
    report, tree = _scrutinize(run)
    audit = report["title_scrutiny_audit"]
    assert tree["verification"]["passed"] is True, tree["verification"]["violations"]

    active = _node(tree, "2010/2021")
    assert active["role"] == TB.NodeRole.ENCUMBRANCE
    assert any(f["kind"] == "ENCUMBRANCE_STATUS" and str(f["status"]).startswith("NO_DISCHARGE_ON_RECORD") for f in active["findings"])
    assert _edges(tree, edge_type=TB.EdgeType.ATTACHED_TO, **{"from": "2010/2021"})[0]["to"] == "1579/2021"
    assert _edges(tree, edge_type=TB.EdgeType.ATTACHED_TO, **{"from": "2010/2021"})[0]["basis"] == TB.EdgeBasis.CITES_CHAIN_DEED

    paid = _node(tree, "2011/2021")
    assert paid["role"] == TB.NodeRole.ENCUMBRANCE
    assert any(f["kind"] == "ENCUMBRANCE_STATUS" and f["discharge_document_id"] == "2012/2022" for f in paid["findings"])
    assert _node(tree, "2012/2022")["role"] == TB.NodeRole.DISCHARGE_RECORD
    dis = _edges(tree, edge_type=TB.EdgeType.DISCHARGES)
    assert [(e["from"], e["to"], e["basis"]) for e in dis] == [("2012/2022", "2011/2021", TB.EdgeBasis.VERIFIED_DISCHARGE_MATCH)]
    assert _edges(tree, edge_type=TB.EdgeType.ATTACHED_TO, **{"from": "2012/2022"}) == []

    cancel = _node(tree, "901/2023")
    assert cancel["role"] == TB.NodeRole.ALTERATION_RECORD
    assert any(f["kind"] == "CANCELLATION" and f["chain_documents"] == ["1579/2021"] for f in cancel["findings"])
    assert cancel["timing_vs_target"] == TB.TIMING_AFTER

    sale = _node(tree, "2020/2022")
    assert sale["role"] in (TB.NodeRole.CONVEYANCE_OUTSIDE_CHAIN, TB.NodeRole.POST_TARGET_EVENT)
    assert sale["timing_vs_target"] == TB.TIMING_AFTER
    assert any(f["kind"] == "POST_TARGET_EVENT" for f in sale["findings"])

    for e in tree["edges"]:
        assert e["basis"] in TB.ALL_EDGE_BASES
    non_chain = [n["document_id"] for n in tree["nodes"] if n["chain_position"] is None]
    attached = {e["from"] for e in tree["edges"] if e["edge_type"] in (TB.EdgeType.ATTACHED_TO, TB.EdgeType.DISCHARGES)}
    assert set(non_chain) <= attached

    assert tree["summary"]["handoff_candidate_count"] == len(audit["llm_handoff_candidates"])
    linked = {c for n in tree["nodes"] for c in n["handoff_candidate_ids"]}
    assert linked <= {c["candidate_id"] for c in audit["llm_handoff_candidates"]}
    assert tree["extent_context"]["parent_deed"] == "2776/1983"


def test_tree_is_deterministic_and_input_order_independent(tmp_path):
    parent, target, ledger = _rich_scenario()
    run_a = _write_run(tmp_path / "a", [target, parent], ledger)
    run_b = _write_run(tmp_path / "b", [target, parent], list(reversed(ledger)))
    _scrutinize(run_a)
    _scrutinize(run_b)
    ja = (Path(run_a) / "07_title_tree.json").read_text(encoding="utf-8")
    jb = (Path(run_b) / "07_title_tree.json").read_text(encoding="utf-8")
    assert ja == jb
    ha = (Path(run_a) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")
    hb = (Path(run_b) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")
    assert ha == hb
    assert "audit_timestamp" not in ja and "generated_at" not in ja


def test_verifier_detects_tampering_with_a_finished_tree(tmp_path):
    parent, target = _base_chain()
    run = _write_run(tmp_path, [target], [target])
    _, tree = _scrutinize(run)
    assert TB.verify_title_tree(tree)["passed"] is True

    t = copy.deepcopy(tree)
    t["chain_top"]["root_declared"] = True
    assert "NO_INVENTED_ROOT" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    ghost = next(n for n in t["nodes"] if n["evidence_status"] == TB.EVIDENCE_CITED_NOT_ON_RECORD)
    ghost["date_iso"] = "1983-03-10"
    ghost["date_status"] = TB.DATE_ON_RECORD
    failed = _failed(TB.verify_title_tree(t))
    assert "PLACEHOLDER_HAS_NO_FACTS" in failed and "NO_GUESSED_DATES" in failed

    t = copy.deepcopy(tree)
    t["nodes"][1]["date_iso"] = "2001-01-01"
    assert "NO_GUESSED_DATES" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["edges"][0]["to"] = "9999/2099"
    assert "EDGE_ENDPOINTS_EXIST" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["edges"][0]["basis"] = "LOOKS_RIGHT"
    assert "EDGES_STATE_VALID_BASIS" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["nodes"].append(copy.deepcopy(t["nodes"][0]))
    assert "UNIQUE_NODE_IDS" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["nodes"][0]["role"] = TB.NodeRole.TARGET_DEED
    assert "SINGLE_TARGET_NODE" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["nodes"].reverse()
    assert "CANONICAL_ORDER" in _failed(TB.verify_title_tree(t))

    t = copy.deepcopy(tree)
    t["nodes"].append({**copy.deepcopy(t["nodes"][-1]), "document_id": "77/2024", "chain_position": None,
                       "role": TB.NodeRole.OTHER_TARGET_PARCEL_RECORD})
    assert "NO_ORPHAN_NODES" in _failed(TB.verify_title_tree(t))


def test_html_is_offline_self_contained_and_escapes_hostile_text(tmp_path):
    parent, target = _base_chain()
    parent = copy.deepcopy(parent)
    parent["parties"]["claimants"] = [{"name": "<script>alert(1)</script> Venkatraman"}]
    run = _write_run(tmp_path, [target, parent], [parent, target])
    _, tree = _scrutinize(run)
    html_text = (Path(run) / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")

    assert "<script" not in html_text.lower()
    assert "&lt;script&gt;" in html_text
    assert not re.search(r"(?:src|href)\s*=\s*['\"]https?://", html_text, re.I)
    assert "http://" not in html_text and "https://" not in html_text
    assert "1579/2021" in html_text and "2776/1983" in html_text
    assert "Tree verification: passed" in html_text
    assert "not declared a root deed" in html_text

    bad = copy.deepcopy(tree)
    bad["chain_top"]["root_declared"] = True
    bad["verification"] = TB.verify_title_tree(bad)
    warn_html = TB.render_title_tree_html(bad)
    assert "failed self-verification" in warn_html and "Tree verification: FAILED" in warn_html


def test_local_provenance_helper_matches_engine_helper():
    _, target = _base_chain()
    assert TB._provenance(target) == {
        **TitleScrutinyEngine._tx_provenance(target),
        "source_pdf": TitleScrutinyEngine._tx_provenance(target)["source_pdf"] or None,
    }
    sparse = {"registration_particulars": {"serial_no": 9}, "source_metadata": {"source_pdf": "x.pdf", "source_page": 4}}
    assert TB._provenance(sparse) == TitleScrutinyEngine._tx_provenance(sparse)
    assert TB._provenance({})["source_pdf"] is None
