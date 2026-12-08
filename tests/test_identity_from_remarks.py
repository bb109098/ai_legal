"""Remarks identity harvest and party-name repair (Engine A/B extractors + merger)."""
import os
import re
from pathlib import Path

import pytest

from identity_utils import (
    apply_remarks_to_schedule,
    parse_remarks_identity,
    repair_party_list,
)
from pdf_deterministic_extractor import PDFDeterministicExtractor as X
from ec_master_merger import ECMasterMerger

# Real 8396/2022 Trichy Joint 1 schedule remarks (Tamil as in the deed / Engine A extract).
REMARKS_8396 = (
    "திருச்சிராப்பள்ளி மாவட்டம், திருச்சிராப்பள்ளி மாநகராட்சி, பிரட்டியூர் கிழக்கு வில்லேஜ், "
    "பழைய சர்வே எண் 173, புதிய சர்வே எண் 173/2H மற்றும் டி.எஸ்.நெ.19, புதிய வார்டு ஏஜே, பிளாக் 2, "
    "ப்ளாட் எண் சி-1319, சி.பிளாக், 13வது தளத்தில், 1250 சதுர அடி பரப்பளவு கொண்ட "
    "எஸ்.ஐ.எஸ் அக்ரோபோல் என்ற அடுக்குமாடி குடியிருப்பு, உரிமையற்ற பங்கு 384 சதுர அடி."
)

REMARKS_1579 = "வார்டு ஏஜி, பிளாக் 0014, டி எஸ் எல் ஆர் சர்வே எண் 13, பிளாட் எண் 26"


def test_8396_remarks_unit_is_c1319_not_plot_26():
    ident = parse_remarks_identity(REMARKS_8396)
    assert ident.get("flat") == "C-1319" or ident.get("unit") == "C-1319" or ident.get("plot") == "C-1319"
    assert ident.get("ward") == "AJ"
    assert ident.get("block") == "2"
    assert ident.get("town_survey") == "19"
    assert ident.get("building_block") == "C"
    assert ident.get("floor") == "13"
    assert "அக்ரோபோல்" in (ident.get("apartment_name") or "")
    assert ident.get("uds_sqft") == "384"
    assert ident.get("built_up_sqft") == "1250"
    # Must not invent or misread the old 1579 plot / ward artefacts
    assert ident.get("plot") != "26"
    assert ident.get("ward") != "esa"
    assert ident.get("ward") != "ESA"


def test_apply_remarks_prefers_c1319_over_empty_or_labelled_plot():
    sched = {"plot_no": "", "schedule_remarks_full": REMARKS_8396}
    apply_remarks_to_schedule(sched)
    assert sched.get("flat_no") == "C-1319"
    assert sched.get("plot_no") == "C-1319"
    assert sched.get("ward_no") == "AJ"
    assert sched.get("block_no") == "2"
    assert sched.get("town_survey_no") == "19"
    assert sched.get("floor_no") == "13"

    labelled = {"plot_no": "Plot No 26", "schedule_remarks_full": REMARKS_1579}
    # Extractor strips the label, then remarks fill structured ids.
    X._finalize_schedule(labelled)
    assert labelled.get("plot_no") == "26"
    assert labelled.get("ward_no") == "AG"
    assert labelled.get("block_no") == "14"
    assert labelled.get("town_survey_no") == "13"


def test_1579_short_remarks_ward_ag_block_14_ts_13_plot_26():
    ident = parse_remarks_identity(REMARKS_1579)
    assert ident.get("ward") == "AG"
    assert ident.get("block") == "14"
    assert ident.get("town_survey") == "13"
    assert ident.get("plot") == "26" or ident.get("unit") == "26"


def test_finalize_schedule_strips_plot_no_label():
    sched = X._finalize_schedule({
        "plot_no": "Plot No 26",
        "schedule_remarks_full": "",
    })
    assert sched["plot_no"] == "26"


def test_party_repair_8396_keeps_full_names_and_role_tags():
    # The unnumbered wrap + (முத.)/(முக.) artefact from the 8396 extract
    broken = [
        {"name": "SOUTH INDIA SHELTERS (P)"},
        {"name": "LTD(முத.)"},
        {"name": "முகம்மது பைசில் அகமது,"},
        {"name": "கான்(முக.)"},
        {"name": "அந்தோணி நவன்ீ"},
        {"name": "பிலிஷா"},
        {"name": "வேறொருவர்"},
    ]
    fixed = repair_party_list(broken)
    names = [p.get("name") or p.get("raw") for p in fixed]
    joined = " | ".join(names)
    assert "SOUTH INDIA SHELTERS (P) LTD" in joined
    assert "முகம்மது பைசில் அகமது" in joined and "கான்" in joined
    assert joined.count("முகம்மது பைசில் அகமது") == 1
    assert "LTD" not in [n.strip() for n in names]
    assert "கான்(முக.)" not in names
    # Claimants stay separate
    assert any("அந்தோணி" in (n or "") for n in names)
    assert any("பிலிஷா" in (n or "") for n in names)
    roles = { (p.get("name") or ""): p.get("role") or p.get("party_role") or p.get("tag") for p in fixed }
    # role tags may be on the merged executant records
    role_blob = " ".join(str(v) for v in roles.values()) + " " + " ".join(str(p) for p in fixed)
    assert "AUTHORIZED_SIGNATORY" in role_blob or "முத" in role_blob
    assert "POWER_AGENT" in role_blob or "முக" in role_blob


def test_split_party_cell_stitches_unnumbered_company_and_surname_comma():
    got = X._split_party_cell("SOUTH INDIA SHELTERS (P)\nLTD(முத.)")
    assert len(got) == 1
    assert "LTD" in got[0]
    got = X._split_party_cell("முகம்மது பைசில் அகமது,\nகான்(முக.)")
    assert len(got) == 1
    assert "கான்" in got[0]
    # Numbered lists still split, wraps still join the previous number
    assert X._split_party_cell("1. ராமன்\n2. கிருஷ்ணன்") == ["ராமன்", "கிருஷ்ணன்"]
    assert X._split_party_cell("1. ... கூட்டுறவு சங்கம்\nலிமிெடட்") == ["... கூட்டுறவு சங்கம் லிமிெடட்"]


def test_merger_never_defaults_target_plot_to_26():
    src = Path(__file__).resolve().parents[1].joinpath("engines", "engine_b", "ec_master_merger.py").read_text(encoding="utf-8")
    assert re.search(r'target_plot\s*=\s*"26"', src) is None
    assert 'get("target_plot", "26")' not in src
    deeds = [{"schedules": [{"plot_no": "", "schedule_remarks_full": REMARKS_8396}]}]
    assert ECMasterMerger._harvest_target_unit(deeds) == "C-1319"
    assert ECMasterMerger._harvest_target_unit([]) == ""
    assert ECMasterMerger._harvest_target_unit([{"schedules": [{}]}]) == ""


def test_remarks_boundary_details_do_not_steal_neighbour_plot_as_target():
    """Doc 208/2005: structured Plot 19 must win; Boundary Details Plot 20 must not."""
    remarks = (
        "Plot No./மனை எண் : 19 Boundary Details: கிருஷ்ணாபுரம் தெற்கில் பிளாட் நம்பர் 18,, "
        "கிழக்கில் பிளாட் நம்பர் 20,, மேற்கில் 30அடி லேஅவுட் ரோடு,, வடக்கில் 30அடி லேஅவுட் ரோடு,"
    )
    ident = parse_remarks_identity(remarks)
    assert ident.get("plot") == "19"
    # Structured field always preferred over remarks
    deeds = [{"schedules": [{"plot_no": "19", "schedule_remarks_full": remarks}]}]
    assert ECMasterMerger._harvest_target_unit(deeds) == "19"
    # Even remarks-only harvest must ignore neighbour Plot 20 inside Boundary Details
    deeds2 = [{"schedules": [{"plot_no": "", "schedule_remarks_full": remarks}]}]
    assert ECMasterMerger._harvest_target_unit(deeds2) == "19"


REMARKS_SINTHU = (
    "In which Kirubarasa Sivasakthi and 5 others property "
    "in North block Sinthu Bairavi in which Flat No.4 at Ground Floor with 1/6th share in Electric Connection, "
    "Meter, Meter Deposit, Latrine, Bath Room Two, Bore well, Electric Motor, Pump set is situated within the "
    "following four boundaries: East, West and North of : Common pathway, South of : Sinthu Bairavi Flats and steps "
    "and Pathway, Base Floor 1140 – in Ground Floor, First Floor, SECOND FLOOR – 4 – 380 Sq Ft., "
    "(EQUIVALENT TO 35.30 SQ MT., ) UDS with all easement and pathway rights. The property in Alexandria Road, "
    "Door No.6A/10, Property Tax Assessment No.44000077."
)


def test_english_schedule_remarks_flat_floor_door_building():
    ident = parse_remarks_identity(REMARKS_SINTHU)
    assert ident.get("flat") == "4"
    assert ident.get("floor") == "G"
    assert ident.get("door") == "6A/10"
    assert "Sinthu Bairavi" in (ident.get("apartment_name") or "")
    assert ident.get("is_flat") == "true"

    sched = {
        "property_type": "Flats",
        "flat_no": "",
        "floor_no": "",
        "door_no": "",
        "new_door_no": "",
        "apartment_name": "",
        "schedule_remarks_full": REMARKS_SINTHU,
    }
    apply_remarks_to_schedule(sched)
    assert sched.get("flat_no") == "4"
    assert sched.get("floor_no") == "G"
    assert sched.get("door_no") == "6A/10"
    assert sched.get("new_door_no") == "6A/10"
    assert "Sinthu Bairavi" in (sched.get("apartment_name") or "")
