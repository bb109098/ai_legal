"""Engine D LLM review pack + validator (post-run; does not call network)."""
from __future__ import annotations

import json
from pathlib import Path

from engines.engine_d.build_llm_review_pack import build_llm_review_pack, build_llm_review_input
from engines.engine_d.render_llm_reasoned_report import render_llm_reasoned_report_html
from engines.engine_d.validate_llm_reasoned_report import validate_llm_reasoned_report


def _mini_run(tmp_path: Path) -> Path:
    run = tmp_path / "run_demo"
    final = run / "FINAL_OUTPUT"
    final.mkdir(parents=True)
    report = {
        "title_scrutiny_audit": {
            "overall_title_risk": "INCOMPLETE_EC_COVERAGE",
            "legal_opinion_summary": "Python summary for demo.",
            "opinion_qualifications": ["demo"],
            "requisitions": ["Produce discharge for 80/2024"],
            "chain_continuity_status": "UNVERIFIED_LINK",
            "chain_continuity_steps": [
                {"predecessor": "100/2000", "successor": "200/2010", "continuity": "UNVERIFIED_LINK"},
            ],
            "target_property": {
                "document_id": "300/2020",
                "sro_name": "Trichy Joint 1",
                "property_class": "FLAT_APARTMENT",
                "canonical_plot": "406",
                "survey_number": "6/1A",
                "extent_sqft": 529.2,
                "extent_kind": "UDS",
                "identity_fingerprint": {"plot": "406", "flat": "406", "surveys": [["6", "1A"]]},
            },
            "active_encumbrances": [
                {
                    "mortgage_document_id": "80/2024",
                    "status": "ACTIVE",
                    "lender": "Bank",
                    "mandatory_requisitions": ["NOC"],
                }
            ],
            "discharged_encumbrances": [],
            "parent_parcel_encumbrances": [],
            "coverage_assessment": {"status": "INCOMPLETE", "blockers": [{"type": "DEMO"}]},
            "llm_handoff_candidates": [
                {
                    "candidate_id": "HND-001",
                    "reason_code": "HANDOFF_PARKED_FUNNEL_ROW",
                    "document_id": "80/2024",
                    "summary_facts": {"funnel_bucket": "PARKED"},
                }
            ],
        },
        "tier1_target_property_ledger": [
            {
                "document_id": "300/2020",
                "nature_category": "SALE",
                "disposition": "CONFIRMED_CHAIN_OF_TITLE",
                "registration_particulars": {
                    "document_id": "300/2020",
                    "sro_name": "Trichy Joint 1",
                    "nature_of_deed": "Sale",
                    "dates": {"registration_date": "01-Jan-2020"},
                },
                "parties": {
                    "executants": [{"name": "A"}],
                    "claimants": [{"name": "B"}],
                },
                "schedules": [
                    {
                        "schedule_id": "Schedule 1",
                        "survey_number": {"raw": "6/1A"},
                        "extent": {"raw": "529.20 sq.ft", "sqft": 529.2},
                        "plot_number": "406",
                    }
                ],
            },
            {
                "document_id": "80/2024",
                "nature_category": "MORTGAGE",
                "disposition": "SAME_PARCEL",
                "registration_particulars": {
                    "document_id": "80/2024",
                    "sro_name": "Trichy Joint 1",
                    "dates": {"registration_date": "01-Jan-2024"},
                },
                "parties": {"executants": [{"name": "B"}], "claimants": [{"name": "Bank"}]},
                "schedules": [],
            },
        ],
        "tier2_layout_neighbor_context": [
            {
                "document_id": "999/2018",
                "disposition": "NEIGHBOR",
                "nature_category": "SALE",
                "entry_plot": "407",
                "tier_label": "TIER2",
            }
        ],
        "identity_trace": [
            {"document_id": "300/2020", "disposition": "SAME_PARCEL", "nature_category": "SALE"},
            {"document_id": "999/2018", "disposition": "NEIGHBOR", "nature_category": "SALE"},
            {"document_id": "1/1990", "disposition": "UNRELATED_PARCEL", "nature_category": "SALE"},
        ],
        "unresolved_identity_records": [],
    }
    (final / "Scrutiny_Report.json").write_text(json.dumps(report), encoding="utf-8")
    (final / "Scrutiny_Report.html").write_text("<html><body>python report</body></html>", encoding="utf-8")
    tree = {
        "chain": ["100/2000", "200/2010", "300/2020"],
        "nodes": [
            {"document_id": "100/2000", "role": "ROOT", "nature_category": "SALE", "executants": [], "claimants": []},
            {"document_id": "200/2010", "role": "PRIOR", "nature_category": "SALE", "executants": [], "claimants": []},
            {"document_id": "300/2020", "role": "TARGET", "nature_category": "SALE", "executants": [], "claimants": []},
        ],
    }
    (final / "Title_Tree.json").write_text(json.dumps(tree), encoding="utf-8")
    return run


def test_build_llm_review_pack_writes_expected_files(tmp_path: Path):
    run = _mini_run(tmp_path)
    pack = build_llm_review_pack(run)
    assert pack.is_dir()
    for name in (
        "00_SYSTEM_PROMPT.md",
        "01_INPUT.json",
        "02_OUTPUT_SCHEMA.json",
        "03_PYTHON_REPORT.html",
        "04_SOURCE_POINTERS.json",
        "README.txt",
    ):
        assert (pack / name).is_file(), name
    inp = json.loads((pack / "01_INPUT.json").read_text(encoding="utf-8"))
    assert inp["prompt_version"] == "reasoned-report-v1"
    assert inp["target"]["document_id"] == "300/2020"
    assert len(inp["tier1_records"]) == 2
    assert any(d["document_id"] == "999/2018" for d in inp["docs_python_marked_related"])
    # Must not rewrite the Python report
    assert "python report" in (run / "FINAL_OUTPUT" / "Scrutiny_Report.html").read_text(encoding="utf-8")


def test_validator_and_renderer_roundtrip(tmp_path: Path):
    run = _mini_run(tmp_path)
    inp = build_llm_review_input(run)
    good = {
        "schema_version": "llm_reasoned_report_v1",
        "prompt_version": "reasoned-report-v1",
        "overall_title_risk": "CONDITIONAL_CLEAR",
        "executive_opinion": "Title appears continuous for the target flat subject to active mortgage clearance.",
        "title_chain": [
            {"document_id": "100/2000", "role": "ROOT", "note": "root"},
            {"document_id": "300/2020", "role": "TARGET", "note": "target"},
        ],
        "related_documents_kept": [
            {"document_id": "300/2020", "why_related": "target sale"},
            {"document_id": "80/2024", "why_related": "active mortgage on target"},
        ],
        "documents_removed_as_unrelated": [
            {"document_id": "999/2018", "python_hint": "NEIGHBOR", "why_removed": "other plot in layout"}
        ],
        "material_encumbrances": [
            {"document_id": "80/2024", "status": "ACTIVE", "summary": "Bank mortgage pending discharge"}
        ],
        "observations": ["Neighbor sales were dropped."],
        "requisitions": ["Obtain bank NOC and registered receipt for 80/2024."],
        "disagreements_with_python": ["Dropped 999/2018 as unrelated to flat 406."],
        "cannot_determine": [],
        "citations_used": ["300/2020", "80/2024"],
    }
    obj, errors = validate_llm_reasoned_report(good, pack_input=inp)
    assert errors == []
    html = render_llm_reasoned_report_html(obj, run_label=run.name, target_doc="300/2020")
    assert "Executive opinion" in html
    assert "80/2024" in html

    bad = dict(good)
    bad["overall_title_risk"] = "CLEAR"
    _, errs = validate_llm_reasoned_report(bad, pack_input=inp)
    assert any("CLEAR" in e for e in errs)
