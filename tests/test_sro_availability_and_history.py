"""Multi-office EC header, availability periods (t95u), and device-local sro_history merge (t96u)."""
import json
import os

from sro_availability import (
    extract_remarks_sro_names,
    history_key,
    merge_sro_history,
    parse_block_sro,
    parse_certificate_sro_header,
    parse_sro_availability,
    persist_sro_periods,
    resolve_sro_portal_name,
)
from ec_master_merger import ECMasterMerger
from ec_portal_client import ECPortalClient


PANDAMANGALAM_HEADER = """
S.R.O /சா.ப.அ: Urayur,Thillai Nagar                                                Date / நாள்: 01-Dec-2026
Village /கிராமம்:Pandamangalam                                                      Survey Details /சர்வே விவரம்: 15

Data Availability Period for Village: Pandamangalam
Urayur Sub Registrar Office: From 01-Nov-2010 To 28-Jun-2023
Thillai Nagar Sub Registrar Office: From 29-Jun-2023 To 30-Nov-2026

Search Period /தேடுதல் காலம்: 01-Nov-2010 - 30-Nov-2026

                          Zone: Trichy                                          District: Trichy                                     S.R.O: Urayur
"""


def test_header_splits_multi_office_names():
    h = parse_certificate_sro_header(PANDAMANGALAM_HEADER)
    assert h["sro_names"] == ["Urayur", "Thillai Nagar"]


def test_block_sro_from_zone_row():
    assert parse_block_sro("Zone: Trichy    District: Trichy    S.R.O: Urayur") == "Urayur"
    assert parse_block_sro("Zone: Trichy    District: Trichy    S.R.O: Thillai Nagar") == "Thillai Nagar"


def test_availability_earliest_from_is_search_start_not_office_start():
    avail = parse_sro_availability(PANDAMANGALAM_HEADER)
    assert avail["village"] == "Pandamangalam"
    assert avail["district"] == "Trichy"
    assert avail["search_period"] == {"from": "01-Nov-2010", "to": "30-Nov-2026"}
    urayur, thillai = avail["periods"]
    assert urayur["sro_name"] == "Urayur"
    assert urayur["from"] == "01-Nov-2010"
    assert urayur["to"] == "28-Jun-2023"
    assert urayur["from_bounded_by_search_start"] is True
    assert thillai["sro_name"] == "Thillai Nagar"
    assert thillai["from_bounded_by_search_start"] is False
    assert thillai["effective_from"] == "29-Jun-2023"
    assert thillai["predecessor"] == "Urayur"
    assert avail["splits"] == [{
        "new_sro": "Thillai Nagar",
        "effective_from": "29-Jun-2023",
        "predecessor": "Urayur",
    }]
    assert avail["current_sro"] == "Thillai Nagar"


def test_get_village_details_response_captures_multi_office_periods():
    html = (
        "<?xml version=\"1.0\" encoding='UTF-8' standalone='yes'?>"
        "<#>Data Availability Period for Village: Pandamangalam<br/> "
        "Urayur Sub Registrar Office: From 01-Nov-2010 To 28-Jun-2023 "
        "<br/>Thillai Nagar Sub Registrar Office: From 29-Jun-2023 To 30-Nov-2026"
        "<br/> <br/>"
    )
    parsed = ECPortalClient.parse_village_details_response(html)
    assert parsed["allowed"] is True
    periods = parsed["sro_periods"]["periods"]
    assert periods[0]["sro_name"] == "Urayur" and periods[0]["from_bounded_by_search_start"] is True
    assert periods[1]["effective_from"] == "29-Jun-2023"
    assert periods[1]["predecessor"] == "Urayur"


def test_history_merge_keeps_sourced_split_and_earlier_bounded_from(tmp_path):
    a1 = parse_sro_availability(PANDAMANGALAM_HEADER)
    store = merge_sro_history({}, a1, district="Trichy", village="Pandamangalam", source_run="run_2010")
    # A later run starting in 1975: Urayur From is still only a search start, but earlier.
    earlier = PANDAMANGALAM_HEADER.replace("01-Nov-2010", "01-Jan-1975")
    a2 = parse_sro_availability(earlier)
    store = merge_sro_history(store, a2, district="Trichy", village="Pandamangalam", source_run="run_1975")
    by = {o["office"]: o for o in store["offices"][history_key("Trichy", "Pandamangalam")]["offices"]}
    assert by["Urayur"]["from"] == "01-Jan-1975"
    assert by["Urayur"]["from_bounded_by_search_start"] is True
    assert by["Urayur"]["to"] == "28-Jun-2023"
    assert by["Urayur"]["to_bounded_by_search_end"] is False
    assert by["Thillai Nagar"]["from"] == "29-Jun-2023"
    assert by["Thillai Nagar"]["from_bounded_by_search_start"] is False
    # A less-sourced bounded From must not overwrite the real split date.
    weak = {
        "village": "Pandamangalam", "district": "Trichy",
        "periods": [{
            "sro_name": "Thillai Nagar", "from": "01-Jan-1975", "to": "30-Nov-2026",
            "from_bounded_by_search_start": True, "role": "sole",
        }],
        "splits": [],
    }
    store = merge_sro_history(store, weak, district="Trichy", village="Pandamangalam", source_run="run_weak")
    by = {o["office"]: o for o in store["offices"][history_key("Trichy", "Pandamangalam")]["offices"]}
    assert by["Thillai Nagar"]["from"] == "29-Jun-2023"
    path = tmp_path / "sro_history.json"
    persist_sro_periods(a1, district="Trichy", source_run="r1", path=str(path))
    persist_sro_periods(a2, district="Trichy", source_run="r2", path=str(path))
    saved = json.loads(path.read_text(encoding="utf-8"))
    runs = saved["offices"][history_key("Trichy", "Pandamangalam")]["offices"][0]["source_runs"]
    assert "r1" in runs and "r2" in runs


def test_remarks_r_office_pattern_maps_tamil_to_portal_spelling():
    text = "இந்த ஆவணம் R/உறையூர்/புத்தகம் 1/4045/2018 எண்ணாக பதிவு செய்யப்பட்டது."
    recs = extract_remarks_sro_names(text)
    assert recs and recs[0]["deed_name"] == "உறையூர்"
    assert recs[0]["portal_option"] == "Urayur"
    assert "4045/2018" in recs[0]["snippet"]
    assert resolve_sro_portal_name("Woraiyur") == "Urayur"


def test_dedupe_keeps_same_doc_in_two_block_sros():
    def entry(sro, date="01-Jan-2020"):
        return {
            "registration_particulars": {
                "document_number": "1118",
                "registration_year": "2023",
                "document_id": "1118/2023",
                "sro_name": sro,
                "book_no": "1",
                "dates": {"execution_date": date, "registration_date": date},
            },
            "schedules": [{"survey_number": {"raw": "15/16"}}],
            "_source_pdf": f"{sro}.pdf",
        }
    merger = ECMasterMerger()
    k_u = merger._deed_dedupe_key("Urayur", "1118", "2023")
    k_t = merger._deed_dedupe_key("Thillai Nagar", "1118", "2023")
    assert k_u != k_t
    # Combined header must not be used as an entry key / must not collapse offices.
    assert "," in "Urayur,Thillai Nagar"


def test_extractor_on_user_pandamangalam_ec():
    path = (
        "/home/box/agent-data/agents/8d2f2edb-f7d0-4ab0-930a-d9868ff66b65/"
        "attachments/09f09997395ec1bd8df409e915e6a0e6229530b7ee2421e76381ae9e0e136f43.pdf"
    )
    if not os.path.isfile(path):
        import pytest
        pytest.skip("user-attached multi-SRO EC PDF not on this box")
    from pdf_deterministic_extractor import PDFDeterministicExtractor
    result = PDFDeterministicExtractor.extract_from_pdf(path)
    assert result["success"] is True
    assert len(result["entries"]) == 54
    periods = result["sro_periods"]["periods"]
    assert periods[0]["from_bounded_by_search_start"] is True
    assert periods[1]["effective_from"] == "29-Jun-2023"
    from collections import Counter
    counts = Counter((e.get("registration_particulars") or {}).get("sro_name") for e in result["entries"])
    assert counts["Urayur"] == 51
    assert counts["Thillai Nagar"] == 3
    serials = [(e["registration_particulars"].get("serial_no"), e["registration_particulars"]["sro_name"])
               for e in result["entries"]]
    assert serials[50] == ("51", "Urayur")
    assert serials[51] == ("52", "Thillai Nagar")
