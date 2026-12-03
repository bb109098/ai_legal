"""WP-2: unified REST query model — combined (official-app add/add/search) and per-village shapes.

No network. Fixtures only.
"""
from __future__ import annotations

import json
import os

from ec_rest_query import (
    SHAPE_COMBINED,
    SHAPE_PER_VILLAGE,
    SurveyRef,
    VillageCrosscheckError,
    VillageUnit,
    build_survey_wise_requests,
    crosscheck_villages,
    document_wise_body,
    expand_union,
    iter_beans,
    split_sro_id,
    survey_wise_body,
)

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures", "ec_rest")

SURVEYS = (SurveyRef("173", "2"), SurveyRef("173", "2H"))
WARD_AG = ("Ward -AG (K.Abishekapuram)", "700545855")
K_ABISH = ("K-Abishekapuram", "17908")


def _1579_units():
    return expand_union([WARD_AG, K_ABISH], SURVEYS)


def test_split_sro_id_strips_book_suffix():
    assert split_sro_id("20445:1") == "20445"
    assert split_sro_id("20445") == "20445"
    assert split_sro_id(" 20445:1 ") == "20445"


def test_union_expands_every_survey_in_every_chain_village():
    units = _1579_units()
    assert [u.village_name for u in units] == [WARD_AG[0], K_ABISH[0]]
    beans = iter_beans(units)
    assert [(b["villageName"], b["surveyNo"], b["surveySubDiv"], b["surveyId"]) for b in beans] == [
        (WARD_AG[0], "173", "2", 1),
        (WARD_AG[0], "173", "2H", 2),
        (K_ABISH[0], "173", "2", 3),
        (K_ABISH[0], "173", "2H", 4),
    ]
    assert beans[0]["surVillageId"] == "700545855"
    assert beans[2]["surVillageId"] == "17908"


def test_combined_shape_is_one_json_with_all_beans_like_the_official_app():
    reqs = build_survey_wise_requests(
        sro_id="20445:1",
        reg_sro_name="Trichy Joint 1",
        units=_1579_units(),
        date_start="01-Jan-1975",
        date_end="01-Dec-2026",
        shape=SHAPE_COMBINED,
    )
    assert len(reqs) == 1
    body = reqs[0]["body"]
    assert reqs[0]["shape"] == SHAPE_COMBINED
    assert body["sroId"] == "20445"
    assert body["regSroName"] == "Trichy Joint 1"
    assert body["langId"] == 1
    assert body["ecPeriodStartDate"] == "01-Jan-1975"
    assert body["ecPeriodEndDate"] == "01-Dec-2026"
    assert body["isWardBlockWise"] is False
    assert len(body["frmECSurveyBeans"]) == 4
    villages = {b["villageName"] for b in body["frmECSurveyBeans"]}
    assert villages == {WARD_AG[0], K_ABISH[0]}
    # Unused dropdown wards must not sneak in.
    unused = json.loads(
        open(os.path.join(FX, "loadVillage_ids_trichy_joint_1_excerpt.json"), encoding="utf-8").read()
    )["present_on_dropdown_but_not_in_chain_do_not_search"]
    assert villages.isdisjoint(unused.keys())


def test_combined_body_field_names_match_the_recorded_dry_run():
    recorded = json.loads(
        open(os.path.join(FX, "surveyWise_request_ward_ag_only.json"), encoding="utf-8").read()
    )["request_payload"]
    unit = VillageUnit(village_name=WARD_AG[0], sur_village_id=WARD_AG[1], surveys=SURVEYS)
    built = survey_wise_body(
        sro_id="20445",
        reg_sro_name="Trichy Joint 1",
        beans=iter_beans([unit]),
        date_start="01-Jan-1975",
        date_end="01-Dec-2026",
    )
    assert built == recorded


def test_per_village_shape_is_one_request_per_village_same_bean_fields():
    reqs = build_survey_wise_requests(
        sro_id="20445:1",
        reg_sro_name="Trichy Joint 1",
        units=_1579_units(),
        date_start="01-Jan-1975",
        date_end="01-Dec-2026",
        shape=SHAPE_PER_VILLAGE,
    )
    assert len(reqs) == 2
    assert [r["village_names"] for r in reqs] == [[WARD_AG[0]], [K_ABISH[0]]]
    assert all(r["shape"] == SHAPE_PER_VILLAGE for r in reqs)
    assert [len(r["body"]["frmECSurveyBeans"]) for r in reqs] == [2, 2]
    # surveyId restarts at 1 on each request
    assert [b["surveyId"] for b in reqs[0]["body"]["frmECSurveyBeans"]] == [1, 2]
    assert [b["surveyId"] for b in reqs[1]["body"]["frmECSurveyBeans"]] == [1, 2]
    assert reqs[1]["body"]["sroId"] == "20445"


def test_village_crosscheck_fails_loud_if_a_requested_village_is_silently_dropped():
    crosscheck_villages([WARD_AG[0], K_ABISH[0]], [WARD_AG[0], K_ABISH[0]])
    try:
        crosscheck_villages([WARD_AG[0], K_ABISH[0]], [WARD_AG[0]])
    except VillageCrosscheckError as exc:
        assert K_ABISH[0] in str(exc)
    else:
        raise AssertionError("expected VillageCrosscheckError")


def test_document_wise_body_matches_official_app_form_model():
    body = document_wise_body(sro_id="20445:1", doc_no="1579", reg_year="2021")
    assert body == {
        "sroId": "20445",
        "docNO": "1579",
        "regYear": "2021",
        "docTypeId": "1",
        "langId": 1,
        "isPrDocWise": False,
    }
    assert "docNO" in body and "docNo" not in body


def test_document_wise_body_previous_document_flag():
    body = document_wise_body(
        sro_id="20445", doc_no="2776", reg_year="1983", is_pr_doc_wise=True
    )
    assert body["isPrDocWise"] is True
    assert body["docNO"] == "2776"
    assert body["regYear"] == "1983"


def test_document_wise_body_requires_sro_doc_and_year():
    import pytest

    with pytest.raises(ValueError):
        document_wise_body(sro_id="20445", doc_no="", reg_year="2021")
    with pytest.raises(ValueError):
        document_wise_body(sro_id="20445", doc_no="1579", reg_year="")
    with pytest.raises(ValueError):
        document_wise_body(sro_id="", doc_no="1579", reg_year="2021")
