"""Survey search rows must be verbatim from deeds; no hierarchy invention."""
from ec_matrix_planner import ECMatrixPlanner


def _deed(doc_id, sro, scheds):
    no, yr = doc_id.split("/")
    return {
        "registration_particulars": {
            "document_id": doc_id, "document_number": no,
            "registration_year": yr, "sro_name": sro,
        },
        "schedules": scheds,
    }


def _sched(village, survey_raw, remarks="", table_survey=None):
    raw_table = {}
    if table_survey:
        raw_table["Survey No./புல எண்"] = table_survey
    return {
        "village": village,
        "survey_number": {"raw": survey_raw},
        "schedule_remarks_full": remarks,
        "raw_table_properties": raw_table,
        "ward_no": "", "block_no": "", "plot_no": "", "flat_no": "",
        "boundaries": {},
    }


def test_1579_style_deeds_keep_verbatim_surveys_only():
    """Mirrors the 1 Dec 2026 1579/2021 + 2776/1983 extracts.

    173/2H is the root schedule survey. 173/2 is the parent deed schedule
    survey (and is also cited in the root remarks). Bare 173 does not appear
    as a standalone survey on either deed and must not be searched.
    """
    remarks = (
        "கே.அபிஷேகபுரம் கிராமம், வார்டு ஏஜி, பிளாக் 0014, "
        "டி எஸ் எல் ஆர் சர்வே எண் 13, அயன் புஞ்சை சர்வே எண் 173/2-க்கு "
        "உட்பிரிவின்படி சர்வே எண் 173/2எச்-ல் கட்டுப்பட்ட பிளாட் எண் 26"
    )
    plan = ECMatrixPlanner.plan_from_deeds([
        _deed("1579/2021", "Trichy Joint 1", [_sched(
            "Ward -AG (K.Abishekapuram)", "173/2H",
            remarks=remarks, table_survey="173/2H",
        )]),
        _deed("2776/1983", "Trichy Joint 1", [_sched(
            "K-Abishekapuram", "173/2", table_survey="173/2",
        )]),
    ])
    uq = plan["union_queries"][0]
    pairs = {tuple(p) for p in uq["surveys"]}
    assert pairs == {("173", "2H"), ("173", "2")}
    assert plan["harvested_envelope"].get("hierarchy_expanded_surveys") in ([], None)
    assert plan["harvested_envelope"].get("bare_surveys") == []

    by = {(m["survey"], m["subdivision"]): m for m in uq["survey_meta"]}
    assert set(by) == pairs
    src_2h = by[("173", "2H")]["sources"]
    assert any(s.get("document_id") == "1579/2021" for s in src_2h)
    assert any("173/2H" in (s.get("snippet") or "") for s in src_2h)
    src_2 = by[("173", "2")]["sources"]
    assert any(s.get("document_id") == "2776/1983" for s in src_2)
    assert any("173/2" in (s.get("snippet") or "") for s in src_2)
    for m in by.values():
        assert m["provenance"] == "from_deed"
        assert m["sources"], m


def test_hierarchy_is_not_invented_from_a_single_child_survey():
    plan = ECMatrixPlanner.plan_from_deeds([
        _deed("1579/2021", "Trichy Joint 1", [_sched("K-Abishekapuram", "173/2H")]),
    ])
    assert {tuple(p) for p in plan["union_queries"][0]["surveys"]} == {("173", "2H")}
