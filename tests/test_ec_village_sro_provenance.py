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
    assert plan["union_queries"][0]["sro_name"] == ""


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
