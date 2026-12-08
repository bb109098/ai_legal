"""Golden fixtures for bilingual Schedule Remarks → remarks_facets (scrutiny evidence layer)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "engines"))
sys.path.insert(0, str(HERE.parent / "engines" / "engine_a"))

from remarks_intelligence import RemarksIntelligence  # noqa: E402
from identity_utils import apply_remarks_to_schedule  # noqa: E402
from pdf_deterministic_extractor import PDFDeterministicExtractor as X  # noqa: E402


# Minimal Tamil clerk note (survey + share only)
REMARKS_MINIMAL_TA = (
    "டி எஸ் எண்.7/2 ல் கட்டுப்பட்ட பேர்ட்ஸ் ரோட்டில் 2730 சதுரடி மனையில் "
    "அடுக்குமாடி குடியிருப்பு கட்டியுள்ளதில் பொதுவில் பிரிபடாத 1/6 பங்கு."
)

# English flat + municipal (APP Sinthu Bairavi style)
REMARKS_SINTHU_EN = (
    "In which Kirubarasa Sivasakthi and 5 others property "
    "in North block Sinthu Bairavi in which Flat No.4 at Ground Floor with 1/6th share in Electric Connection, "
    "Meter, Meter Deposit, Latrine, Bath Room Two, Bore well, Electric Motor, Pump set is situated within the "
    "following four boundaries: East, West and North of : Common pathway, South of : Sinthu Bairavi Flats and steps "
    "and Pathway, Base Floor 1140 – in Ground Floor, First Floor, SECOND FLOOR – 4 – 380 Sq Ft., "
    "(EQUIVALENT TO 35.30 SQ MT., ) UDS with all easement and pathway rights. The property in Alexandria Road, "
    "Door No.6A/10, Property Tax Assessment No.44000077, New Assessment No.086/044/01776, Water "
    "Tap Connection No.24312, New Water Tap Connection No.086/044/01669, E.B.Sc.No.06-212-110-245. The property lies in "
    "Tiruchirappalli City Corporation Old Ward K, (New Ward AB), Block No.17, T.S.No.7/3."
)

# UDS + share + car parking
REMARKS_UDS_PARK = (
    "Undivided 1/12 share measuring 618.66 sq.ft UDS in the land together with Flat No.B-2 "
    "on the Third Floor with covered car parking slot C-12 and super built-up 1000 sq.ft."
)

# Boundaries embedded in remarks (conflict-only channel)
REMARKS_BOUNDS = (
    "House site within the following four boundaries: "
    "North of : 30 feet road, South of : Plot No.18, East of : Plot No.20, West of : Plot No.16. "
    "Door No.27."
)

# Layout / DTCP Tamil+English mix
REMARKS_LAYOUT = (
    "DTCP No. 45/2018 approved layout. Road gift deed No. 112/2018. "
    "Old S.F.No. 173/2, புதிய புல எண் 173/2H, Plot No. 26."
)


def _val(facets, group, key):
    cell = ((facets or {}).get(group) or {}).get(key)
    if isinstance(cell, dict):
        return cell.get("value")
    return None


def test_door_keys_in_identity_and_facets():
    intel = RemarksIntelligence.extract_from_text(REMARKS_SINTHU_EN)
    ident = intel["identity"]
    assert ident.get("new_door") == "6A/10" or ident.get("door") == "6A/10"
    assert ident.get("door_new") == "6A/10"  # alias for older consumers
    assert _val(intel["facets"], "identity", "door") == "6A/10" or _val(
        intel["facets"], "identity", "new_door"
    ) == "6A/10"


def test_sinthu_municipal_and_apartment_facets():
    facets = RemarksIntelligence.extract_from_text(REMARKS_SINTHU_EN)["facets"]
    assert "Sinthu Bairavi" in str(_val(facets, "identity", "apartment_name") or "")
    assert _val(facets, "identity", "flat") == "4"
    assert _val(facets, "identity", "floor") == "G"
    assert _val(facets, "municipal", "property_tax_or_assessment") == "44000077"
    assert _val(facets, "municipal", "assessment_new") == "086/044/01776"
    assert _val(facets, "municipal", "water_tap") == "24312"
    assert _val(facets, "municipal", "water_tap_new") == "086/044/01669"
    assert "06-212-110-245" in str(_val(facets, "municipal", "eb_service_no") or "")
    assert _val(facets, "amenities", "easement_or_pathway_rights") is True
    assert facets["meta"]["language"] in ("english", "mixed")


def test_minimal_tamil_share_fraction():
    facets = RemarksIntelligence.extract_from_text(REMARKS_MINIMAL_TA)["facets"]
    assert _val(facets, "tenure_extent", "share_fraction") == "1/6"
    assert facets["meta"]["language"] in ("tamil", "mixed")


def test_uds_car_park_super_built():
    facets = RemarksIntelligence.extract_from_text(REMARKS_UDS_PARK)["facets"]
    assert _val(facets, "identity", "flat") in ("B-2", "B2") or str(
        _val(facets, "identity", "flat") or ""
    ).upper().startswith("B")
    assert _val(facets, "tenure_extent", "share_fraction") == "1/12"
    assert _val(facets, "tenure_extent", "uds_sqft") in ("618.66", "618")
    park = _val(facets, "amenities", "car_parking")
    assert isinstance(park, dict) and park.get("allotted") is True
    assert park.get("slot") in ("C-12", "C12", "12")


def test_boundaries_in_remarks_do_not_steal_neighbour_plot_as_identity():
    intel = RemarksIntelligence.extract_from_text(REMARKS_BOUNDS)
    # Subject door harvested; neighbour Plot 18/20 must not become plot identity
    assert intel["identity"].get("door") == "27" or intel["identity"].get("new_door") == "27"
    assert intel["identity"].get("plot") not in ("18", "20", "16")
    facets = intel["facets"]
    sides = _val(facets, "boundaries_in_remarks", "sides")
    # Best-effort: if sides parsed, they stay under boundaries_in_remarks only
    if sides:
        assert isinstance(sides, dict)


def test_layout_remarks_surveys_and_plot():
    intel = RemarksIntelligence.extract_from_text(REMARKS_LAYOUT)
    raws = [s["raw"] for s in intel["surveys"]]
    assert "173/2" in raws
    assert intel["identity"].get("plot") == "26"
    assert any("DTCP" in a.upper() for a in intel["layout_approvals"])


def test_attach_schedule_facets_on_finalize():
    sched = {
        "property_type": "Flats",
        "flat_no": "",
        "schedule_remarks_full": REMARKS_SINTHU_EN,
    }
    X._finalize_schedule(sched)
    assert sched.get("flat_no") == "4"
    assert sched.get("new_door_no") == "6A/10" or sched.get("door_no") == "6A/10"
    facets = sched.get("remarks_facets") or {}
    assert _val(facets, "municipal", "eb_service_no")
    assert _val(facets, "identity", "apartment_name")


def test_fingerprint_fill_gap_from_facets():
    from ec_property_tracer import fingerprint

    tx = {
        "schedules": [
            {
                "property_type": "Flats",
                "flat_no": "",
                "door_no": "",
                "survey_number": {"raw": "7/3"},
                "extent": {"sqft": 380},
                "boundaries": {},
                "schedule_remarks_full": REMARKS_SINTHU_EN,
                "remarks_facets": RemarksIntelligence.extract_from_text(REMARKS_SINTHU_EN)["facets"],
            }
        ],
        "document_remarks": "",
    }
    fp = fingerprint(tx, 0)
    assert fp.get("flat") == "4"
    assert "6A/10" in (fp.get("doors") or [])
    assert fp.get("extent_kind") == "UDS" or fp.get("uds_sqft")


def test_apply_remarks_still_fills_schedule_without_facets_consumer():
    sched = {"flat_no": "", "schedule_remarks_full": REMARKS_SINTHU_EN}
    apply_remarks_to_schedule(sched)
    assert sched.get("flat_no") == "4"
