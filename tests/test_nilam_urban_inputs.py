"""Deed profile to Nilam request mapping. Offline: the portal lists are fake, no owner data."""
from __future__ import annotations

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("", "engines", os.path.join("engines", "engine_r")):
    path = os.path.join(ROOT, sub) if sub else ROOT
    if path not in sys.path:
        sys.path.insert(0, path)

from nilam_urban_inputs import (  # noqa: E402
    MISSING_DETAILS, NEEDS_CHOICE, NOT_FOUND, NOT_URBAN, READY,
    answer_is_plausible, load_ward_table, plan_urban_request, remember_ward_code, urban_inputs_from_profile,
)
from revenue_identity_resolver import RevenueIdentityResolver  # noqa: E402

from test_nilam_tslr import COMBO, _loader, _xml  # noqa: E402

TABLE = [{"district": "Tiruchirappalli", "taluk": "Tiruchirappalli West", "ward_letters": "AG",
          "village": "K.Abishekapuram", "codes": {"district": "15", "taluk": "01", "town": "002", "ward": "017"}}]


def _profile(**over):
    prof = {
        "tenure_regime": "URBAN_TSLR",
        "location": {"revenue_district": "Tiruchirappalli", "taluk": "Tiruchirappalli West",
                     "revenue_village_or_town": "K.Abishekapuram"},
        "urban_tslr": {"ward": "AG", "block": "14", "ts_no": "13", "ts_subdivision": "0"},
    }
    for key, value in over.items():
        prof[key] = value
    return prof


def test_not_urban_and_missing_details_are_reported_not_guessed():
    assert urban_inputs_from_profile({"tenure_regime": "RURAL_RYOTWARI"})["status"] == NOT_URBAN
    prof = _profile()
    prof["urban_tslr"] = {"ward": "AG", "block": "", "ts_no": "13"}
    out = urban_inputs_from_profile(prof, table=[])
    assert out["status"] == MISSING_DETAILS and out["missing"] == ["block"]


def test_confirmed_ward_table_supplies_town_and_ward_codes():
    out = urban_inputs_from_profile(_profile(), table=TABLE)
    assert out["status"] == READY and out["source"] == "confirmed ward table"
    assert out["inputs"]["town_code"] == "002" and out["inputs"]["ward_code"] == "017"
    assert out["inputs"]["ward"] == "AG K.Abishekapuram"


def test_plan_is_ready_with_the_table_and_makes_no_ward_list_call():
    log = []
    plan = plan_urban_request(_profile(), load_combo=_loader(log), table=TABLE)
    assert plan["status"] == READY
    assert plan["codes"] == {"district": "15", "taluk": "01", "town": "002", "ward": "017", "block": "0014",
                             "surveyno": "13", "subdivno": "0"}
    assert "getWard" not in [p for p, _ in log]


def test_without_the_table_the_town_must_be_chosen_from_the_portal_list():
    plan = plan_urban_request(_profile(), load_combo=_loader(), table=[])
    assert plan["status"] == NEEDS_CHOICE and plan["field"] == "town" and plan["answer_key"] == "town_code"
    assert plan["candidates"] == [{"code": "002", "name": "Tiruchirappalli City Corp. -Ponmalai Zone"}]
    assert plan["label"] == "town or corporation zone"


def test_a_chosen_town_then_asks_for_the_ward_because_the_portal_list_lacks_it():
    plan = plan_urban_request(_profile(), load_combo=_loader(), choices={"town_code": "002"}, table=[])
    assert plan["status"] == NEEDS_CHOICE and plan["field"] == "ward" and plan["free_text_allowed"] is True
    assert {"code": "006", "name": "A.M Ward Piratiyur West"} in plan["candidates"]
    done = plan_urban_request(_profile(), load_combo=_loader(), choices={"town_code": "002", "ward_code": "17"}, table=[])
    assert done["status"] == READY and done["codes"]["ward"] == "017" and done["source"] == "your choice"


def test_missing_deed_subdivision_uses_the_portals_only_entry_otherwise_asks():
    prof = _profile()
    prof["urban_tslr"] = {"ward": "AG", "block": "14", "ts_no": "13", "ts_subdivision": ""}
    ask = plan_urban_request(prof, load_combo=_loader(), table=TABLE)
    assert ask["status"] == NEEDS_CHOICE and ask["field"] == "subdivno"
    assert [c["code"] for c in ask["candidates"]] == ["0", "1"]

    single = dict(COMBO, getSubDivNo=_xml("SubDiv", [("0", "0", "")]))
    plan = plan_urban_request(prof, load_combo=lambda path, body: single[path], table=TABLE)
    assert plan["status"] == READY and plan["codes"]["subdivno"] == "0"
    assert any("only 0" in w for w in plan["warnings"])

    picked = plan_urban_request(prof, load_combo=_loader(), choices={"subdivno": "1"}, table=TABLE)
    assert picked["status"] == READY and picked["codes"]["subdivno"] == "1"


def test_values_the_portal_does_not_list_are_not_found():
    prof = _profile()
    prof["urban_tslr"] = {"ward": "AG", "block": "14", "ts_no": "99", "ts_subdivision": "0"}
    plan = plan_urban_request(prof, load_combo=_loader(), table=TABLE)
    assert plan["status"] == NOT_FOUND and plan["field"] == "surveyno"


def test_answer_plausibility():
    assert answer_is_plausible("ward", "017") and not answer_is_plausible("ward", "AG")
    assert answer_is_plausible("subdivno", "2A") and not answer_is_plausible("subdivno", "2A/9")
    assert not answer_is_plausible("block", "14")


def test_remember_ward_code_adds_once(tmp_path):
    path = str(tmp_path / "t.json")
    codes = {"district": "15", "taluk": "01", "town": "002", "ward": "017"}
    kw = dict(district="Tiruchirappalli", taluk="Tiruchirappalli West", ward_letters="AG", village="K.Abishekapuram")
    assert remember_ward_code(codes=codes, path=path, **kw) is True
    assert remember_ward_code(codes=codes, path=path, **kw) is False
    assert remember_ward_code(codes={"district": "15"}, path=path, **dict(kw, ward_letters="X")) is False
    assert len(load_ward_table(path)) == 1


def test_shipped_table_has_the_proven_ward_only():
    entries = load_ward_table()
    assert any(e["codes"]["ward"] == "017" and e["ward_letters"] == "AG" for e in entries)
    assert all(set(e["codes"]) == {"district", "taluk", "town", "ward"} for e in entries)


def test_profile_from_the_real_resolver_maps_to_the_table_entry():
    root = {"registration_particulars": {"sro_name": "Tiruchirappalli Joint 1"}, "schedules": [{
        "district": "Trichy", "taluk": "Tiruchirappalli West", "village": "Ward -AG (K.Abishekapuram)",
        "raw_text": "Ward AG, Block 14, T.S.No 13, Old S.F.No 173/2H, Plot No. 26"}]}
    prof = RevenueIdentityResolver.resolve(target_property={}, root_entry=root)
    out = urban_inputs_from_profile(prof)
    assert out["status"] == READY, out
    assert out["source"] == "confirmed ward table"
    assert out["inputs"]["block"] == "14" and out["inputs"]["surveyno"] == "13"
