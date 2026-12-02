"""Villages and SROs on an EC search must appear on the PR or parent deeds."""
from ec_matrix_planner import ECMatrixPlanner


def _deed(doc_id, sro, village, survey, *, remarks="", raw_text="", meta_sro="", meta_prov="", table_village=None):
    no, yr = doc_id.split("/")
    return {
        "registration_particulars": {
            "document_id": doc_id, "document_number": no,
            "registration_year": yr, "sro_name": sro,
        },
        "document_metadata": {
            "sro_name": meta_sro or sro,
            "sro_name_provenance": meta_prov,
        } if (meta_sro or meta_prov) else {},
        "raw_text_by_page": [{"text": raw_text}] if raw_text else [],
        "schedules": [{
            "village": village,
            "survey_number": {"raw": survey},
            "schedule_remarks_full": remarks,
            "raw_table_properties": {
                "Village & Street/கிராமம் மற்றும் ெதரு": table_village or village,
                "Survey No./புல எண்": survey,
            },
            "ward_no": "", "block_no": "", "plot_no": "", "flat_no": "", "boundaries": {},
        }],
    }


def test_1579_villages_are_deed_backed_and_cli_sro_is_unsourced():
    """Mirrors the 1 Dec 2026 extracts: blank deed S.R.O line, CLI fallback Trichy Joint 1."""
    d1579 = _deed(
        "1579/2021", "", "Ward -AG (K.Abishekapuram)", "173/2H",
        remarks="கே.அபிஷேகபுரம் கிராமம், வார்டு ஏஜி, சர்வே எண் 173/2-க்கு உட்பிரிவின்படி",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026\nVillage & Street/கிராமம் மற்றும் தெரு: Ward -AG (K.Abishekapuram),",
        meta_sro="Trichy Joint 1", meta_prov="cli_fallback",
        table_village="Ward -AG (K.Abishekapuram),",
    )
    d2776 = _deed(
        "2776/1983", "", "K-Abishekapuram", "173/2",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026\nVillage & Street/கிராமம் மற்றும் தெரு: K-Abishekapuram,",
        meta_sro="Trichy Joint 1", meta_prov="cli_fallback",
        table_village="K-Abishekapuram,",
    )
    plan = ECMatrixPlanner.plan_from_deeds([d1579, d2776])
    env = plan["harvested_envelope"]
    villages = set(env["villages"])
    assert villages == {"Ward -AG (K.Abishekapuram)", "K-Abishekapuram", "K.Abishekapuram"}
    by = {m["village"]: m for m in env["village_meta"]}
    assert by["Ward -AG (K.Abishekapuram)"]["provenance"] == "from_deed"
    assert any(s["document_id"] == "1579/2021" and "Ward -AG (K.Abishekapuram)" in (s.get("snippet") or "")
               for s in by["Ward -AG (K.Abishekapuram)"]["sources"])
    assert by["K-Abishekapuram"]["provenance"] == "from_deed"
    assert any(s["document_id"] == "2776/1983" for s in by["K-Abishekapuram"]["sources"])
    assert by["K.Abishekapuram"]["provenance"] == "portal_spelling_of_deed_village"
    deed_names = {s.get("deed_name") for s in by["K.Abishekapuram"]["sources"]}
    assert "K-Abishekapuram" in deed_names or "Ward -AG (K.Abishekapuram)" in deed_names
    assert env["sros_by_era"] == []
    uns = env["unsourced_sros"]
    assert uns and all(u["flag"] == "UNSOURCED_SRO" and u["name"] == "Trichy Joint 1" for u in uns)
    assert {u["document_id"] for u in uns} >= {"1579/2021", "2776/1983"}
    uqs = plan["union_queries"]
    assert not uqs or uqs[0]["sro_name"] == ""
    assert any(b.get("type") == "UNKNOWN_SEARCH_SRO" for b in (plan.get("audit_blockers") or []))


def test_sro_on_parent_deed_is_kept_and_not_inherited_onto_a_blank_deed():
    parent = _deed("2776/1983", "Woraiyur", "K-Abishekapuram", "173/2")
    root = _deed(
        "1579/2021", "", "Ward -AG (K.Abishekapuram)", "173/2H",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026 Village: Ward -AG (K.Abishekapuram)",
        meta_sro="Trichy Joint 1", meta_prov="cli_fallback",
    )
    plan = ECMatrixPlanner.plan_from_deeds([root, parent])
    sros = [s["sro_name"] for s in plan["harvested_envelope"]["sros_by_era"]]
    assert sros == ["Woraiyur"]
    assert "Trichy Joint 1" not in sros
    uns = {u["name"] for u in plan["harvested_envelope"]["unsourced_sros"]}
    assert "Trichy Joint 1" in uns


def test_1579_portal_confirmed_pr_fetch_becomes_search_sro(tmp_path):
    """Blank deed S.R.O header is resolved when Engine A actually downloaded the PR from that office."""
    run = tmp_path / "run_1579"
    root_dir = run / "deeds" / "01_Root_Doc_1579_2021"
    parent_dir = run / "deeds" / "02_PR_Doc_2776_1983"
    root_dir.mkdir(parents=True)
    parent_dir.mkdir(parents=True)
    d1579 = _deed(
        "1579/2021", "", "Ward -AG (K.Abishekapuram)", "173/2H",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026 Village: Ward -AG (K.Abishekapuram)",
        meta_sro="Trichy Joint 1", meta_prov="cli_fallback",
    )
    d2776 = _deed(
        "2776/1983", "", "K-Abishekapuram", "173/2",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026 Village: K-Abishekapuram",
        meta_sro="Trichy Joint 1", meta_prov="cli_fallback",
    )
    import json
    (root_dir / "02_pdf_detailed_extraction.json").write_text(json.dumps({"success": True, "document_metadata": d1579.get("document_metadata"), "entries": [d1579]}), encoding="utf-8")
    (parent_dir / "02_pdf_detailed_extraction.json").write_text(json.dumps({"success": True, "document_metadata": d2776.get("document_metadata"), "entries": [d2776]}), encoding="utf-8")
    (root_dir / "01_portal_summary.json").write_text(json.dumps({
        "success": True,
        "doc_no": "1579", "year": "2021", "document_id": "1579/2021",
        "sro_name": "Trichy Joint 1", "sro_id": "20445:1",
        "total_records_found": 1,
        "official_pdf_saved": str(root_dir / "Deed_1579_2021.pdf"),
        "schedules": [],
    }), encoding="utf-8")
    (root_dir / "Deed_1579_2021.pdf").write_bytes(b"%PDF-1.4\n")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    env = plan["harvested_envelope"]
    assert env["sro_search_policy"] == "current_latest_only"
    assert plan["union_queries"][0]["sro_name"] == "Trichy Joint 1"
    meta = [m for m in env["sro_meta"] if m.get("sro") == "Trichy Joint 1"]
    assert meta and meta[0]["provenance"] == "portal_confirmed_pr_fetch"
    # CLI fallback on the parent is still noted, but the search office is confirmed.
    assert env["search_sro"]["sro_name"] == "Trichy Joint 1"


def test_plan_passes_through_engine_a_missing_documents(tmp_path):
    run = tmp_path / "run_miss"
    root = run / "deeds" / "01_Root_Doc_12_2025"
    root.mkdir(parents=True)
    import json
    entry = _deed("12/2025", "Thillai Nagar", "Pandamangalam", "15/1")
    (root / "02_pdf_detailed_extraction.json").write_text(
        json.dumps({"success": True, "entries": [entry], "document_metadata": entry["document_metadata"]}),
        encoding="utf-8")
    payload = {"documents": [{
        "doc_no": "1858", "year": "2015", "document_id": "1858/2015",
        "tried_sros": [{"sro_name": "Thillai Nagar", "sro_id": "22594:1", "result": "NO_RECORDS"}],
        "referenced_by": {"document_id": "1856/2023", "snippet": "PR Number: 1858/2015", "source_field": "pr_lineage.pr_raw"},
        "reason": "NOT_GENERATED_INTERNALLY",
        "remarks": "Cited PR 1858/2015 was not generated at Thillai Nagar.",
        "hint": "possible SRO split; check in full EC",
    }]}
    (run / "engine_a_missing_documents.json").write_text(json.dumps(payload), encoding="utf-8")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    assert plan["missing_documents"][0]["document_id"] == "1858/2015"
    assert plan["missing_documents"][0]["hint"] == "possible SRO split; check in full EC"
    assert plan["union_queries"][0]["missing_documents"][0]["reason"] == "NOT_GENERATED_INTERNALLY"


def test_12_2025_cli_fallback_pr_fetch_becomes_thillai_nagar_search_sro(tmp_path):
    """Live 12/2025 run shape: blank deed header, CLI fallback, PR PDF saved at Thillai Nagar."""
    import json
    run = tmp_path / "run_12_2025"
    root = run / "deeds" / "01_Root_Doc_12_2025"
    root.mkdir(parents=True)
    entry = _deed(
        "12/2025", "", "WARD D (NEW WARD M )", "136/1",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026",
        meta_sro="Thillai Nagar", meta_prov="cli_fallback",
    )
    (root / "02_pdf_detailed_extraction.json").write_text(
        json.dumps({"success": True, "entries": [entry], "document_metadata": {
            "sro_name": "Thillai Nagar", "sro_name_provenance": "cli_fallback",
        }}), encoding="utf-8")
    (root / "01_portal_summary.json").write_text(json.dumps({
        "success": True, "doc_no": "12", "year": "2025",
        "sro_name": "Thillai Nagar", "sro_id": "22594:1",
        "official_pdf_saved": str(root / "Deed_12_2025.pdf"),
        "total_records_found": 1,
    }), encoding="utf-8")
    (root / "Deed_12_2025.pdf").write_bytes(b"%PDF-1.4\n")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    env = plan["harvested_envelope"]
    assert env["search_sro"]["sro_name"] == "Thillai Nagar"
    assert env["sro_search_policy"] == "current_latest_only"
    assert plan["union_queries"] and plan["union_queries"][0]["sro_name"] == "Thillai Nagar"
    assert plan["search_jobs"]
    assert all(j.get("sro_name") == "Thillai Nagar" for j in plan["search_jobs"])
    assert not any(b.get("type") in ("UNKNOWN_SEARCH_SRO", "UNRESOLVED_SRO") and b.get("deed_sro") == ""
                   for b in (plan.get("audit_blockers") or []))


def test_unsourced_cli_sro_flags_unknown_search_sro():
    """Without a portal-confirmed PR fetch, flag the search office as unknown (do not treat CLI fallback as sourced)."""
    d = _deed(
        "12/2025", "", "WARD D (NEW WARD M )", "136",
        raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026",
        meta_sro="Thillai Nagar", meta_prov="cli_fallback",
    )
    plan = ECMatrixPlanner.plan_from_deeds([d])
    blockers = plan.get("audit_blockers") or []
    assert any(b.get("type") == "UNKNOWN_SEARCH_SRO" for b in blockers)
    assert (plan.get("harvested_envelope") or {}).get("search_sro", {}).get("sro_name") in ("", None)
    # Jobs may be planned, but every SRO on them is blank and must not be resolved.
    assert all(not (j.get("sro_name") or "").strip() for j in plan["search_jobs"])



def test_cascade_fallback_sro_is_never_verbatim_confirmed_or_searched():
    """A deed found only via the mother-SRO fallback cascade: its office is UNSOURCED, never a search SRO."""
    parent = _deed("1644/2007", "", "Kambarasampettai", "131/1C",
                   raw_text="S.R.O /சா.ப.அ: Date / நாள்: 01-Dec-2026 Village: Kambarasampettai",
                   meta_sro="Trichy Joint 1", meta_prov="cascade_fallback")
    root = _deed("3086/2007", "Srirangam", "Kambarasampettai", "131/1B")
    plan = ECMatrixPlanner.plan_from_deeds([root, parent])
    env = plan["harvested_envelope"]
    uns = [u for u in env["unsourced_sros"] if u["document_id"] == "1644/2007"]
    assert uns and uns[0]["flag"] == "UNSOURCED_SRO" and uns[0]["name"] == "Trichy Joint 1"
    assert "Trichy Joint 1" not in [s["sro_name"] for s in env["sros_by_era"]]
    assert env["search_sro"]["sro_name"] != "Trichy Joint 1"


def test_plan_passes_through_fallback_resolved(tmp_path):
    import json
    run = tmp_path / "run_fb"
    root = run / "deeds" / "01_Root_Doc_3086_2007"
    root.mkdir(parents=True)
    entry = _deed("3086/2007", "Srirangam", "Kambarasampettai", "131/1B")
    (root / "02_pdf_detailed_extraction.json").write_text(
        json.dumps({"success": True, "entries": [entry], "document_metadata": entry["document_metadata"]}), encoding="utf-8")
    fb = {"document_id": "1644/2007", "source": "cascade_fallback", "found_in_sro": {"sro_name": "Trichy Joint 1", "sro_id": "20445:1"},
          "remarks": "found via fallback SRO cascade in Trichy Joint 1; not named in remarks; verify in full EC",
          "hint": "possible SRO split; check in full EC"}
    (run / "engine_a_missing_documents.json").write_text(
        json.dumps({"documents": [], "fallback_resolved": [fb]}), encoding="utf-8")
    plan = ECMatrixPlanner.plan_from_engine_a_run(str(run))
    assert plan["fallback_resolved"][0]["document_id"] == "1644/2007"
    assert plan["harvested_envelope"]["fallback_resolved"][0]["source"] == "cascade_fallback"
    assert plan["union_queries"][0]["fallback_resolved"][0]["found_in_sro"]["sro_name"] == "Trichy Joint 1"
