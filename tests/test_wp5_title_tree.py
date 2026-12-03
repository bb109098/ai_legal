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
import inspect
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.engine_c import title_scrutiny_engine as ENGINE
from engines.engine_c import title_tree_builder as TB
from engines.engine_c.title_scrutiny_engine import TitleRiskStatus, TitleScrutinyEngine

from test_scrutiny_rules_v1 import BOUNDS_26, _base_chain, _make_entry, _write_run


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


def test_shared_helpers_have_a_single_implementation():
    import ec_property_tracer as T

    for mod in (TB, ENGINE):
        src = inspect.getsource(mod)
        assert "strptime" not in src, f"{mod.__name__} must not carry its own date parser"
    assert TB._parse_date is T.parse_registration_date
    assert "re.sub" not in inspect.getsource(TB)

    _, target = _base_chain()
    sparse = {"registration_particulars": {"serial_no": 9},
              "source_metadata": {"source_pdf": "x.pdf", "source_page": 4}}
    for tx in (target, sparse, {}, None):
        assert TitleScrutinyEngine._tx_provenance(tx) == T.tx_provenance(tx)
    assert TB._provenance(sparse) == T.tx_provenance(sparse)
    assert TB._provenance({})["source_pdf"] is None
    assert TitleScrutinyEngine._parse_date("05-Apr-2021") == T.parse_registration_date("05-Apr-2021")
    assert TitleScrutinyEngine._parse_date("") is None and T.parse_registration_date("not a date") is None
    assert TitleScrutinyEngine._display_party("1. B. Murugan 2") == T.display_party("1. B. Murugan 2") == "B. Murugan"


# ---------------------------------------------------------------------------------------------
# DISPLAY_ANCHOR_TARGET escape hatch: proven to fire, to be counted, and to reach the report
# ---------------------------------------------------------------------------------------------
def _orphan_alteration_inputs():
    parent, target = _base_chain()
    orphan = _make_entry(
        "901/2023", "Cancellation Deed", ["Venkatraman"], ["B. Murugan"], date="10-Jun-2023",
        survey="173/2H", plot="12", pr_docs=[], ec_serial=6, source_page=6)
    tx_lookup = {"2776/1983": parent, "1579/2021": target, "901/2023": orphan}
    report = {"title_scrutiny_audit": {
        "target_property": {"document_id": "1579/2021"},
        "overall_title_risk": "CLEAR",
        "alterations": [{"type": "CANCELLATION", "document": "901/2023", "severity": "HIGH", "cancels": []}],
    }}
    kwargs = dict(
        tx_lookup=tx_lookup,
        full_title_chain=["2776/1983", "1579/2021"],
        pr_citations_map={"1579/2021": ["2776/1983"], "2776/1983": []},
        cited_ids_map={"1579/2021": ["2776/1983"], "2776/1983": [], "901/2023": []},
        cat_of={},
    )
    return report, kwargs


def test_display_anchor_hatch_fires_and_is_flagged_counted_and_rendered():
    report, kwargs = _orphan_alteration_inputs()
    tree = TB.build_title_tree(report, **kwargs)

    edge = _edges(tree, edge_type=TB.EdgeType.ATTACHED_TO, **{"from": "901/2023"})
    assert len(edge) == 1
    assert (edge[0]["to"], edge[0]["basis"]) == ("1579/2021", TB.EdgeBasis.DISPLAY_ANCHOR_TARGET)
    assert TB.FLAG_NO_DETERMINED_CHAIN_BASIS in _node(tree, "901/2023")["flags"]
    assert tree["summary"]["display_anchor_count"] == 1
    assert tree["summary"]["display_anchor_documents"] == ["901/2023"]
    assert tree["verification"]["passed"] is True, tree["verification"]["violations"]

    html_text = TB.render_title_tree_html(tree)
    assert "1 record(s) are shown without a determined chain basis" in html_text and "901/2023" in html_text

    t = copy.deepcopy(tree)
    t["summary"]["display_anchor_count"] = 0
    assert "DISPLAY_ANCHOR_ACCOUNTING" in _failed(TB.verify_title_tree(t))
    t = copy.deepcopy(tree)
    _node(t, "901/2023")["flags"].remove(TB.FLAG_NO_DETERMINED_CHAIN_BASIS)
    assert "DISPLAY_ANCHOR_ACCOUNTING" in _failed(TB.verify_title_tree(t))

    clean = TB.build_title_tree(
        {"title_scrutiny_audit": {**report["title_scrutiny_audit"], "alterations": []}},
        **{**kwargs, "tx_lookup": {k: v for k, v in kwargs["tx_lookup"].items() if k != "901/2023"}})
    assert clean["summary"]["display_anchor_count"] == 0 and clean["summary"]["display_anchor_documents"] == []
    assert "shown without a determined chain basis" not in TB.render_title_tree_html(clean)


# ---------------------------------------------------------------------------------------------
# Integrity gate: the report verdict can never sit above a tree that failed its own checks
# ---------------------------------------------------------------------------------------------
def _clear_run(tmp_path):
    p = _make_entry("10/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2H", plot="26", extent_raw="1 Ground")
    t = _make_entry("20/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                    sqft=2430.0, pr_docs=["10/1990"], bounds=BOUNDS_26)
    return _write_run(tmp_path, [t, p], [p, t])


def _conditional_run(tmp_path):
    p = _make_entry("12/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="", sqft=3000.0)
    t = _make_entry("22/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                    sqft=1200.0, pr_docs=["12/1990"], bounds=BOUNDS_26)
    sib = _make_entry("23/2023", "Sale", ["B"], ["D"], date="10-Jul-2023", survey="173/2H", plot="27",
                      sqft=2200.0, pr_docs=["12/1990"])
    return _write_run(tmp_path, [t, p], [p, t, sib])


def _high_risk_run(tmp_path):
    p = _make_entry("13/1990", "Sale", ["A"], ["B"], date="01-Jan-1990", survey="173/2", plot="",
                    extent_raw="1 Ground 600 Sq.ft")
    sib = _make_entry("14/2019", "Sale", ["B"], ["X"], date="01-Jan-2019", survey="173/2H", plot="25",
                      sqft=2000.0, pr_docs=["13/1990"])
    t = _make_entry("24/2021", "Sale", ["B"], ["C"], date="05-Apr-2021", survey="173/2H", plot="26",
                    sqft=1200.0, pr_docs=["13/1990"], bounds=BOUNDS_26)
    return _write_run(tmp_path, [t, p], [p, sib, t])


def _break_tree_verification(monkeypatch):
    original = ENGINE.build_title_tree

    def wrapper(report_data, **kw):
        tree = original(report_data, **kw)
        tree["chain_top"]["root_declared"] = True
        tree["verification"] = TB.verify_title_tree(tree)
        return tree

    monkeypatch.setattr(ENGINE, "build_title_tree", wrapper)


def _reread(run):
    return json.loads((Path(run) / "06_title_scrutiny_report.json").read_text(encoding="utf-8"))["title_scrutiny_audit"]


def test_healthy_run_has_no_gate_and_records_a_visible_zero_anchor_count(tmp_path):
    run = _clear_run(tmp_path)
    report, tree = _scrutinize(run)
    audit = report["title_scrutiny_audit"]
    assert audit["overall_title_risk"] == TitleRiskStatus.CLEAR
    assert "title_tree_gate" not in audit
    assert audit["elimination_audit"]["records_displayed_without_chain_basis"] == {"count": 0, "documents": []}
    assert audit["title_tree"]["display_anchor_count"] == 0
    assert tree["summary"]["overall_title_risk"] == TitleRiskStatus.CLEAR


@pytest.mark.parametrize("maker, before", [(_clear_run, "CLEAR"), (_conditional_run, "CONDITIONAL_CLEAR")])
def test_failed_tree_verification_blocks_clear_verdicts(tmp_path, monkeypatch, maker, before):
    run = maker(tmp_path)
    assert _scrutinize(run)[0]["title_scrutiny_audit"]["overall_title_risk"] == before

    _break_tree_verification(monkeypatch)
    report, tree = _scrutinize(maker(tmp_path / "gated"))
    audit = report["title_scrutiny_audit"]
    assert audit["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    assert audit["title_tree_gate"]["risk_before_gate"] == before
    assert audit["title_tree_gate"]["risk_after_gate"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    assert "NO_INVENTED_ROOT" in audit["title_tree_gate"]["reasons"][0]
    assert audit["legal_opinion_summary"].startswith("INTEGRITY CHECK FAILED")
    assert audit["opinion_qualifications"][0].startswith("INTEGRITY CHECK FAILED")
    assert "passes verification" in audit["requisitions"][0]
    assert audit["title_tree"]["verification_passed"] is False

    assert tree["summary"]["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    gated_run = Path(tmp_path / "gated" / "run_wp4")
    assert _reread(gated_run)["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    assert _reread(gated_run)["title_tree_gate"] == audit["title_tree_gate"]
    final_html = (gated_run / "FINAL_OUTPUT" / "Title_Tree.html").read_text(encoding="utf-8")
    assert "failed self-verification" in final_html
    assert "INCONCLUSIVE_TREE_VERIFICATION_FAILED" in final_html


def test_failed_tree_verification_never_softens_a_worse_verdict(tmp_path, monkeypatch):
    _break_tree_verification(monkeypatch)
    report, _ = _scrutinize(_high_risk_run(tmp_path))
    audit = report["title_scrutiny_audit"]
    assert audit["overall_title_risk"] == TitleRiskStatus.HIGH_RISK_DEFECT
    assert audit["title_tree_gate"]["risk_before_gate"] == audit["title_tree_gate"]["risk_after_gate"] == "HIGH_RISK_DEFECT"
    assert audit["legal_opinion_summary"].startswith("INTEGRITY CHECK FAILED")


def test_tree_build_or_write_failure_also_blocks_clear(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("simulated builder crash")

    monkeypatch.setattr(ENGINE, "build_title_tree", boom)
    run_a = _clear_run(tmp_path / "build")
    report = TitleScrutinyEngine.scrutinize_run(run_a, target_plot="26", log_callback=lambda *_: None)
    audit = report["title_scrutiny_audit"]
    assert audit["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    assert audit["title_tree"]["status"] == "FAILED" and "simulated builder crash" in audit["title_tree"]["error"]
    assert not (Path(run_a) / "07_title_tree.json").exists()
    assert _reread(run_a)["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    monkeypatch.undo()

    def disk_full(*_a, **_k):
        raise OSError("simulated disk full")

    monkeypatch.setattr(ENGINE, "write_title_tree", disk_full)
    run_b = _clear_run(tmp_path / "write")
    report = TitleScrutinyEngine.scrutinize_run(run_b, target_plot="26", log_callback=lambda *_: None)
    audit = report["title_scrutiny_audit"]
    assert audit["overall_title_risk"] == TitleRiskStatus.INCONCLUSIVE_TREE_VERIFICATION_FAILED
    assert audit["title_tree"]["status"] == "FAILED" and "simulated disk full" in audit["title_tree"]["error"]


def test_display_anchor_in_a_real_run_is_surfaced_and_blocks_clear(tmp_path, monkeypatch):
    original = ENGINE.build_title_tree

    def wrapper(report_data, **kw):
        report, extra = copy.deepcopy(report_data), None
        orphan = _make_entry("901/2023", "Cancellation Deed", ["A"], ["C"], date="10-Jun-2023",
                             survey="173/2H", plot="12", pr_docs=[], ec_serial=9, source_page=9)
        extra = {**kw, "tx_lookup": {**kw["tx_lookup"], "901/2023": orphan},
                 "cited_ids_map": {**kw["cited_ids_map"], "901/2023": []}}
        report["title_scrutiny_audit"]["alterations"] = list(report["title_scrutiny_audit"].get("alterations") or []) + [
            {"type": "CANCELLATION", "document": "901/2023", "severity": "HIGH", "cancels": []}]
        return original(report, **extra)

    monkeypatch.setattr(ENGINE, "build_title_tree", wrapper)
    run = _clear_run(tmp_path)
    report, tree = _scrutinize(run)
    audit = report["title_scrutiny_audit"]

    assert tree["summary"]["display_anchor_documents"] == ["901/2023"]
    assert tree["verification"]["passed"] is True
    assert audit["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR
    assert audit["elimination_audit"]["records_displayed_without_chain_basis"] == {"count": 1, "documents": ["901/2023"]}
    assert audit["title_tree"]["display_anchor_count"] == 1
    assert any("without a determined chain basis" in c for c in audit["opinion_basis"]["conditions"])
    assert any("901/2023" in q for q in audit["opinion_qualifications"])
    assert "NO ADVERSE RECORD FOUND" not in audit["legal_opinion_summary"]
    assert "901/2023" in audit["legal_opinion_summary"]
    assert "title_tree_gate" not in audit
    assert _reread(run)["elimination_audit"]["records_displayed_without_chain_basis"]["count"] == 1
    assert tree["summary"]["overall_title_risk"] == TitleRiskStatus.CONDITIONAL_CLEAR
