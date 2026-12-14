"""Bank-grade advocate_opinion_v2: schedule, dossiers, validator, renderer."""
from __future__ import annotations

import json
from pathlib import Path

from engines.engine_d.build_advocate_opinion_pack import (
    build_advocate_opinion_input,
    build_advocate_opinion_pack,
)
from engines.engine_d.render_advocate_opinion import render_advocate_opinion_html
from engines.engine_d.validate_advocate_opinion import validate_advocate_opinion


def _mini_run(tmp_path: Path) -> Path:
    run = tmp_path / "run_demo_v2"
    final = run / "FINAL_OUTPUT"
    deeds = run / "deeds" / "01_Root_Doc_300_2020"
    deeds.mkdir(parents=True)
    final.mkdir(parents=True)
    extraction = {
        "entries": [{
            "registration_particulars": {
                "document_id": "300/2020",
                "document_number": "300",
                "registration_year": "2020",
                "sro_name": "Trichy Joint 1",
                "nature": "Sale deed",
                "dates": {"registration_date": "01-Jan-2020"},
            },
            "parties": {
                "executants": [{"name": "Vendor A"}],
                "claimants": [{"name": "Purchaser B"}],
            },
            "schedules": [{
                "property_type": "Flats",
                "survey_number": {"raw": "6/1A"},
                "extent": {"raw": "529 sqft", "sqft": 529.0},
                "flat_no": "406",
                "floor_no": "4",
                "block_no": "C",
                "apartment_name": "No.26",
                "village": "Ward K",
                "street": "Old Raquet Court Lane",
                "boundaries": {
                    "north": "Road", "south": "College", "east": "VOC", "west": "Hall",
                    "raw": "N-Road S-College E-VOC W-Hall",
                },
                "raw_table_properties": {
                    "Property Type": "Flats",
                    "Flat No.": "406",
                },
                "schedule_remarks_full": (
                    "SCHEDULE A parent land Survey 6/1A. SCHEDULE B Flat No.406 undivided share "
                    "529 sqft super built up 1323 sqft covered car parking stilt."
                ),
                "flat_details": {
                    "is_flat": True,
                    "flat_no": "406",
                    "floor_no": "4",
                    "block_no": "C",
                    "apartment_name": "No.26",
                    "undivided_share_land_sqft": 529.0,
                    "super_built_up_area_sqft": 0.0,
                },
                "remarks_facets": {
                    "identity": {
                        "flat": {"value": "406"},
                        "floor": {"value": "4"},
                        "building_block": {"value": "C"},
                        "apartment_name": {"value": "No.26"},
                        "street": {"value": "Old Raquet Court Lane"},
                    },
                    "tenure_extent": {
                        "super_built_up_sqft": {"value": "1323"},
                    },
                    "amenities": {
                        "car_parking": {
                            "value": {"allotted": True, "slot": "stilt"},
                            "evidence": "covered car parking stilt",
                        }
                    },
                },
            }],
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
                "survey_number": "6/1A",
                "extent_sqft": 529.0,
                "extent_kind": "UDS",
                "property_class": "FLAT_APARTMENT",
                "identity_fingerprint": {"plot": "406", "flat": "406"},
            },
            "active_encumbrances": [],
            "discharged_encumbrances": [],
            "parent_parcel_encumbrances": [],
            "coverage_assessment": {"status": "INCOMPLETE"},
            "chain_continuity_status": "UNVERIFIED_LINK",
        }
    }
    (final / "Scrutiny_Report.json").write_text(json.dumps(report), encoding="utf-8")
    (final / "Scrutiny_Report.html").write_text("<html>staff</html>", encoding="utf-8")
    (final / "Title_Tree.json").write_text(json.dumps({
        "chain": ["100/2000", "300/2020"],
        "nodes": [
            {"document_id": "100/2000", "role": "CITED_PARENT_NOT_ON_RECORD", "nature": "Sale"},
            {"document_id": "300/2020", "role": "TARGET", "nature": "Sale deed"},
        ],
    }), encoding="utf-8")
    (final / "Final_EC_Ledger.json").write_text(json.dumps({
        "target_property_ledger_tier1": [{
            "document_id": "100/2000",
            "document_number": "100",
            "registration_year": "2000",
            "nature": "Sale",
            "registration_date": "01-Jun-2000",
            "executant": "Ancestor",
            "claimant": "Mid owner",
        }]
    }), encoding="utf-8")
    return run


def _valid_v2(pack_input: dict) -> dict:
    return {
        "schema_version": "advocate_opinion_v2",
        "prompt_version": "advocate-opinion-v2",
        "opinion_heading": "Preliminary Title Opinion — Document 300 of 2020",
        "bottom_line": "PROCEED_WITH_CONDITIONS",
        "bottom_line_label": "Fit to proceed subject to certified copy of the cited root",
        "property_schedule": {
            "flat_no": "406",
            "floor": "4",
            "block": "C",
            "apartment_name": "No.26",
            "uds_sqft": 529.0,
            "super_built_up_sqft": "1323",
            "built_up_sqft": None,
            "carpet_sqft": None,
            "car_parking": "Covered stilt parking allotted",
            "survey_number": "6/1A",
            "street": "Old Raquet Court Lane",
            "village": "Ward K",
            "boundaries": "N Road; S College; E VOC; W Hall",
            "sro_name": "Trichy Joint 1",
            "schedule_prose": (
                "Apartment Flat No. 406 on the fourth floor of Block C in building No.26, "
                "with undivided share of about 529 square feet and covered stilt car parking, "
                "super built-up about 1,323 square feet, in Survey No. 6/1A at Trichy Joint I."
            ),
        },
        "opinion_paragraphs": [
            (
                "I have considered the title to Apartment Flat No. 406 with undivided share of about "
                "529 square feet and covered stilt parking. The immediate title is Sale Deed Document "
                "300 of 2020, resting on a cited prior Document 100 of 2000."
            ),
            (
                "Subject to obtaining the certified copy of Document 100 of 2000 and confirming the "
                "schedule identity on that instrument, the title is fit to proceed for preliminary purposes."
            ),
        ],
        "title_flow": {
            "nodes": [
                {"id": "100/2000", "label": "100/2000 prior"},
                {"id": "300/2020", "label": "300/2020 sale"},
            ],
            "edges": [{"from": "100/2000", "to": "300/2020", "label": "prior title"}],
        },
        "deed_chapters": [
            {
                "document_id": "100/2000",
                "heading": "Document 100 of 2000 — cited prior deed",
                "nature": "Sale",
                "date": "01-Jun-2000",
                "parties_line": "From Ancestor to Mid owner",
                "narrative": (
                    "Document 100 of 2000 appears on the encumbrance register as a sale from Ancestor "
                    "to Mid owner dated 01 June 2000. The certified copy is not yet on the file; the "
                    "particulars above are from the register and should be confirmed on the original."
                ),
            },
            {
                "document_id": "300/2020",
                "heading": "Document 300 of 2020 — target sale of Flat No. 406",
                "nature": "Sale deed",
                "date": "01-Jan-2020",
                "parties_line": "From Vendor A to Purchaser B",
                "narrative": (
                    "By Sale Deed Document 300 of 2020, Vendor A conveyed to Purchaser B Apartment Flat "
                    "No. 406 with undivided share of about 529 square feet and covered stilt parking in "
                    "Survey No. 6/1A. This is the target instrument for the present opinion."
                ),
            },
        ],
        "subsequent_dealings_narrative": (
            "No separate modification after Document 300 of 2020 is shown for this unit on the materials reviewed."
        ),
        "encumbrances_narrative": (
            "No material undischarged charge is confirmed as binding Flat No. 406 on the unit-focused review."
        ),
        "cautions": [
            (
                "The certified copy of Document 100 of 2000 is not yet on the file; particulars are from "
                "the encumbrance register and should be confirmed on the original."
            ),
        ],
        "requisitions": [
            "Obtain the certified copy of Document 100 of 2000 and place it with the title papers.",
        ],
        "fetch_commands": [{
            "schema_version": "llm_missing_deed_fetch_command_v1",
            "command": "FETCH_MISSING_DEED",
            "reason": "Cited prior deed; certified copy needed for schedule match",
            "document_id": "100/2000",
            "document_number": "100",
            "registration_year": "2000",
            "sro_name_hint": "Trichy Joint 1",
            "sro_id_hint": None,
            "book_hint": "1",
            "cited_by": ["300/2020"],
            "priority": "required",
            "idempotency_key": "run_demo_v2:100/2000",
            "approval": "human_required",
        }],
        "internal_notes": ["Dropped layout noise in test."],
        "citations_used": ["100/2000", "300/2020"],
    }


def test_pack_schedule_parking_and_ec_dossier(tmp_path: Path):
    run = _mini_run(tmp_path)
    inp = build_advocate_opinion_input(run)
    assert inp["pack_version"] == "2.0"
    sched = inp["subject_property_schedule"]
    assert sched.get("flat_no") == "406"
    assert float(sched.get("uds_sqft")) == 529.0
    assert str(sched.get("super_built_up_sqft")) == "1323"
    assert (sched.get("car_parking") or {}).get("allotted") is True
    assert sched.get("property_type") == "Flats"
    assert "SCHEDULE B Flat No.406" in str(sched.get("schedule_remarks_full") or "")
    dossiers = {d["document_id"]: d for d in inp["deed_dossiers"]}
    assert dossiers["300/2020"]["source"] == "PDF"
    assert dossiers["300/2020"].get("property_type") == "Flats"
    full = dossiers["300/2020"].get("full_table_record") or {}
    assert full.get("property_type") == "Flats"
    assert "SCHEDULE A" in str(full.get("schedule_remarks_full") or "")
    assert (inp.get("target") or {}).get("full_table_record")
    assert inp.get("main_deed_full_table_record", {}).get("schedule_remarks_full")
    assert dossiers["100/2000"]["source"] in ("EC_REGISTER", "CITED_ONLY")
    assert dossiers["100/2000"].get("ec_snapshot")
    assert dossiers["100/2000"].get("full_table_record")
    assert "apartment_formation" in inp
    assert "unit_matched_charges" in inp
    assert inp.get("evidence_rules", {}).get("no_hallucination") is True
    assert inp.get("evidence_rules", {}).get("must_use_full_table_record_and_schedule_remarks") is True
    pack = build_advocate_opinion_pack(run)
    assert (pack / "02_OUTPUT_SCHEMA.json").is_file()
    schema = json.loads((pack / "02_OUTPUT_SCHEMA.json").read_text(encoding="utf-8"))
    assert schema["$id"] == "advocate_opinion_v2"


def test_v2_validate_render_and_reject_process(tmp_path: Path):
    run = _mini_run(tmp_path)
    pack_input = build_advocate_opinion_input(run)
    opinion = _valid_v2(pack_input)
    obj, errs = validate_advocate_opinion(opinion, pack_input=pack_input)
    assert errs == [], errs
    html = render_advocate_opinion_html(obj, ref_no="PTSR/300-2020", doc_line="Document 300 of 2020")
    assert "Flat / unit" in html
    assert "406" in html
    assert "Flow of title" in html or "title" in html.lower()
    assert "Narration of title documents" in html
    assert "Times New Roman" in html
    assert "run_demo" not in html
    assert "Python" not in html
    assert "portal" not in html.lower()
    assert "disbursement" not in html.lower()
    assert "Dropped layout noise" not in html

    bad = dict(opinion)
    bad["opinion_paragraphs"] = [
        "Unable to trace Document 100 of 2000 because portal budget exhausted and Python pack failed.",
        "Second paragraph still long enough to pass the length check but should fail on process tokens here for disbursement.",
    ]
    _, bad_errs = validate_advocate_opinion(bad, pack_input=pack_input)
    assert bad_errs, "expected process-token / unable-to-trace rejection"

    leak = dict(opinion)
    leak["opinion_paragraphs"] = [
        "On reading the extracts in this brief, title appears to pass under Document 100 of 2000 into Document 300 of 2020 as shown on the register.",
        "The python-marked handoff candidates and elimination funnel show Engine C tier 1 disposition for this pack.",
    ]
    _, leak_errs = validate_advocate_opinion(leak, pack_input=pack_input)
    assert any("process/engine" in e for e in leak_errs), leak_errs


def test_composed_prompt_is_advocate_trace_voice():
    from engines.engine_d.compose_system_prompt import compose_advocate_system_prompt

    text = compose_advocate_system_prompt(property_shape="apartment_uds")
    assert "Narrator, not finder" in text or "narrator, not finder" in text.lower()
    assert "Never** mention internal systems" in text or "Never mention internal systems" in text
    assert "chain-narration.md" in text or "advocate-trace" in text.lower() or "On a reading of Document" in text
    assert "schedule_remarks_full" in text or "schedule remarks" in text.lower()
    # Prompt may name internal fields for the model, but customer voice section must ban exposing them
    assert "Python" in text  # banned-word instruction to the model
    assert "preliminary title check" in text.lower()
