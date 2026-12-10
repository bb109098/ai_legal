"""Advocate opinion pack + EC start-date floor + fetch-command dry-run."""
from __future__ import annotations

import json
import os
from pathlib import Path

from engines.engine_b.ec_constants import ec_coverage_disclosure, ec_system_start_date
from engines.engine_b.ec_date_splitter import ECDateSplitter
from engines.engine_d.build_advocate_opinion_pack import build_advocate_opinion_pack, build_advocate_opinion_input
from engines.engine_d.fetch_missing_deed import dry_run_fetch_command, write_fetch_commands_file
from engines.engine_d.render_advocate_opinion import render_advocate_opinion_html
from engines.engine_d.run_layout import organize_final_output
from engines.engine_d.validate_advocate_opinion import validate_advocate_opinion


def _mini_run(tmp_path: Path) -> Path:
    run = tmp_path / "run_demo"
    final = run / "FINAL_OUTPUT"
    deeds = run / "deeds" / "01_Root_Doc_300_2020"
    deeds.mkdir(parents=True)
    final.mkdir(parents=True)
    extraction = {
        "entries": [{
            "registration_particulars": {
                "document_id": "300/2020", "document_number": "300", "registration_year": "2020",
                "sro_name": "Trichy Joint 1",
                "dates": {"registration_date": "01-Jan-2020"},
            },
            "parties": {"executants": [{"name": "A"}], "claimants": [{"name": "B"}]},
            "schedules": [{"survey_number": {"raw": "6/1A"}, "extent": {"raw": "529 sqft", "sqft": 529}}],
            "pr_lineage": [{"document_id": "100/2000"}],
        }]
    }
    (deeds / "02_pdf_detailed_extraction.json").write_text(json.dumps(extraction), encoding="utf-8")
    report = {
        "title_scrutiny_audit": {
            "overall_title_risk": "INCOMPLETE_EC_COVERAGE",
            "legal_opinion_summary": "demo",
            "requisitions": ["Obtain 100/2000"],
            "target_property": {
                "document_id": "300/2020",
                "sro_name": "Trichy Joint 1",
                "canonical_plot": "406",
                "survey_number": "6/1A",
                "extent_sqft": 529.2,
                "extent_kind": "UDS",
                "property_class": "FLAT_APARTMENT",
                "identity_fingerprint": {"plot": "406", "flat": "406"},
            },
            "active_encumbrances": [],
            "discharged_encumbrances": [],
            "parent_parcel_encumbrances": [],
            "coverage_assessment": {"status": "INCOMPLETE"},
            "chain_continuity_status": "UNVERIFIED_LINK",
        },
        "tier1_target_property_ledger": [],
        "tier2_layout_neighbor_context": [],
        "identity_trace": [],
    }
    (final / "Scrutiny_Report.json").write_text(json.dumps(report), encoding="utf-8")
    (final / "Scrutiny_Report.html").write_text("<html>staff</html>", encoding="utf-8")
    (final / "Title_Tree.json").write_text(json.dumps({
        "chain": ["100/2000", "300/2020"],
        "nodes": [
            {"document_id": "100/2000", "role": "ROOT"},
            {"document_id": "300/2020", "role": "TARGET"},
        ],
    }), encoding="utf-8")
    return run


def test_ec_system_start_date_default_and_override(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    assert ec_system_start_date() == "01-Jan-1990"
    monkeypatch.setenv("AI_LEGAL_EC_START_DATE", "01-Jan-2000")
    assert ec_system_start_date() == "01-Jan-2000"
    monkeypatch.setenv("AI_LEGAL_EC_START_DATE", "1990")
    assert ec_system_start_date() == "01-Jan-1990"
    # Archival min still reachable via env (emergency / legacy compare)
    monkeypatch.setenv("AI_LEGAL_EC_START_DATE", "01-Jan-1975")
    assert ec_system_start_date() == "01-Jan-1975"
    disc = ec_coverage_disclosure("01-Jan-1990")
    assert "1990" in disc and "PR" in disc


def test_date_splitter_uses_product_floor(monkeypatch):
    monkeypatch.delenv("AI_LEGAL_EC_START_DATE", raising=False)
    start, end, note = ECDateSplitter.clamp_search_period("01-Jan-1975", "31-Dec-2000")
    assert start == "01-Jan-1990"
    assert "1990" in note


def test_advocate_pack_and_letter(tmp_path: Path):
    run = _mini_run(tmp_path)
    pack = build_advocate_opinion_pack(run)
    assert (pack / "01_INPUT.json").is_file()
    assert (pack / "02b_FETCH_COMMAND_SCHEMA.json").is_file()
    inp = build_advocate_opinion_input(run)
    assert inp["deed_records"] and inp["deed_records"][0]["document_id"] == "300/2020"
    assert any(m["document_id"] == "100/2000" for m in inp["missing_cited_documents"])
    assert inp.get("subject_property_schedule") is not None or inp.get("pack_version") == "2.0"
    assert "internal_hints" in inp or "python_hints" in inp

    opinion = {
        "schema_version": "advocate_opinion_v1",
        "prompt_version": "advocate-opinion-v1",
        "opinion_heading": "Preliminary Title Opinion — Document 300 of 2020",
        "bottom_line": "PROVISIONAL_INCOMPLETE_SEARCH",
        "property_description": "Flat / apartment unit with UDS in Survey No. 6/1A at Trichy Joint I.",
        "opinion_narrative": (
            "A working chain is visible toward Document 300 of 2020, but the certified copy of "
            "the cited parent 100 of 2000 is not yet on the file, so the opinion remains provisional."
        ),
        "chain_narrative": [
            {"document_id": "100/2000", "prose": "Cited parent — certified copy not yet on file."},
            {"document_id": "300/2020", "prose": "Target sale on record."},
        ],
        "encumbrances_narrative": "No material charge on the subject unit is confirmed on the materials reviewed.",
        "gaps_and_cautions": ["Certified copy of cited parent 100 of 2000 should be obtained."],
        "requisitions": ["Obtain certified copy of Document 100 of 2000."],
        "fetch_commands": [{
            "schema_version": "llm_missing_deed_fetch_command_v1",
            "command": "FETCH_MISSING_DEED",
            "reason": "Cited in chain; needed for schedule match",
            "document_id": "100/2000",
            "document_number": "100",
            "registration_year": "2000",
            "sro_name_hint": "Trichy Joint 1",
            "sro_id_hint": None,
            "book_hint": "1",
            "cited_by": ["300/2020"],
            "priority": "required",
            "idempotency_key": "run_demo:100/2000",
            "approval": "human_required",
        }],
        "internal_notes": ["Dropped layout noise in demo."],
        "citations_used": ["100/2000", "300/2020"],
    }
    obj, errs = validate_advocate_opinion(opinion, pack_input=inp)
    assert errs == [], errs
    html = render_advocate_opinion_html(obj, run_label=run.name, ref_no="PTSR/300-2020")
    assert "Preliminary Title Opinion" in html
    assert "documents_removed" not in html.lower()
    assert "Dropped layout noise" not in html  # internal_notes stripped
    write_fetch_commands_file(run, obj["fetch_commands"])
    assert (run / "FINAL_OUTPUT" / "pending_fetch_commands.json").is_file()
    preview = dry_run_fetch_command(obj["fetch_commands"][0])
    assert preview["ok"] and preview["executed"] is False

    # layout
    (run / "FINAL_OUTPUT" / "Advocate_Opinion.html").write_text(html, encoding="utf-8")
    (run / "FINAL_OUTPUT" / "Advocate_Opinion.json").write_text(json.dumps(obj), encoding="utf-8")
    org = organize_final_output(run)
    assert org["ok"]
    assert (run / "FINAL_OUTPUT" / "customer" / "Advocate_Opinion.html").is_file()
    assert (run / "FINAL_OUTPUT" / "staff" / "Scrutiny_Report.html").is_file()
