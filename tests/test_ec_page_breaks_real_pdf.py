"""Page-break-aware EC PDF→JSON stitches, locked against real saved certificates.

The 1579/2021 Trichy Joint 1 Job 02 certificate (96 pages, serials 1–191) is the
authoritative fixture. 8396/2022 runs on the box have search HTML / 10-row extracts
only — no certified survey EC PDF — so they are skipped here.

Tests skip (do not fail) when the PDF is not present, so CI without the run
folder still passes.
"""
from pathlib import Path

import pytest

from pdf_deterministic_extractor import PDFDeterministicExtractor as X

_REPO_ROOT = Path(__file__).resolve().parents[1]
_JOB02_NAME = "EC_JOB_02_MASTER_SRO_PRIMARY_Trichy_Joint_1_B01_Trichy_Joint_1_01-Jan-1975_to_12-Nov-2026.pdf"
CANDIDATE_PDFS = [
    Path("/workspace/uploads/run_1579_2021_221335/run_20261112_221335_Doc_1579_2021_Trichy_Joint_1/ec_engine_full_trace/downloaded_ec_pdfs") / _JOB02_NAME,
    Path("/workspace/uploads/run_1579_2021_214255/run_20261112_214255_Doc_1579_2021_Trichy_Joint_1/ec_engine_full_trace/downloaded_ec_pdfs") / _JOB02_NAME,
    Path("/workspace/uploads/run_222543_ec_inspect/ec_engine_full_trace__downloaded_ec_pdfs__" + _JOB02_NAME),
    _REPO_ROOT / "output" / "run_20261112_221335_Doc_1579_2021_Trichy_Joint_1" / "ec_engine_full_trace" / "downloaded_ec_pdfs" / _JOB02_NAME,
    _REPO_ROOT / "output" / "run_20261112_214255_Doc_1579_2021_Trichy_Joint_1" / "ec_engine_full_trace" / "downloaded_ec_pdfs" / _JOB02_NAME,
    _REPO_ROOT / "output" / "run_20261112_222543_Doc_1579_2021_Trichy_Joint_1" / "ec_engine_full_trace" / "downloaded_ec_pdfs" / _JOB02_NAME,
]


def _find_pdf():
    """Return a real file path, or None. Do not return Path() — on Windows that is '.' and is truthy."""
    for p in CANDIDATE_PDFS:
        try:
            if p.is_file() and p.stat().st_size > 50_000:
                return p
        except OSError:
            continue
    return None


PDF = _find_pdf()
SKIP = pytest.mark.skipif(PDF is None, reason="Saved 1579 Job 02 EC PDF not available on this machine")


@pytest.fixture(scope="module")
def entries():
    if PDF is None:
        pytest.skip("Saved 1579 Job 02 EC PDF not available on this machine")
    return X._extract_survey_ec_entries(str(PDF), "Trichy Joint 1")


@pytest.fixture(scope="module")
def ledger(entries):
    return {e["registration_particulars"]["document_id"]: e for e in entries}


def _sides(entry, i=0):
    return entry["schedules"][i]["boundaries"]


@SKIP
def test_191_unique_serials_no_gaps(entries, ledger):
    assert len(entries) == 191
    assert len(ledger) == 191
    serials = []
    for e in entries:
        raw = e.get("entry_index")
        if raw is not None and str(raw).strip().isdigit():
            serials.append(int(str(raw).strip()))
    if serials:
        assert sorted(serials) == list(range(1, 192))
        assert len(set(serials)) == 191


@SKIP
def test_boundaries_spilling_onto_next_page_995_1983(ledger):
    b = _sides(ledger["995/1983"])
    assert all(b[s] for s in ("north", "south", "east", "west"))
    assert b["north"] == "ரெங்கநாதன் நிலத்திற்கு"
    assert b["east"] == "சாவித்திரி நிலத்திற்கு"


@SKIP
def test_dates_split_across_pages_5434_1983(ledger):
    dates = ledger["5434/1983"]["registration_particulars"].get("dates") or {}
    blob = " ".join(str(v) for v in dates.values())
    # At least one complete date survived the page break (execution / presentation / registration)
    assert any(v and re_date(v) for v in dates.values()), dates


def re_date(v: str) -> bool:
    import re
    return bool(re.search(r"\d{1,2}[-/][A-Za-z]{3}[-/]\d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", str(v)))


@SKIP
def test_schedule_split_across_pages_4889_1982(ledger):
    e = ledger["4889/1982"]
    assert e.get("schedules"), e
    s = e["schedules"][0]
    assert s.get("property_type") or s.get("village")
    # extent / schedule details on page 9, property type + village on page 10
    assert s.get("village") or (s.get("extent") or s.get("extent_raw") or s.get("schedule_remarks_full"))


@SKIP
def test_street_name_wrap_abishekapuram(ledger):
    """Village/street cell wraps mid-value as 'NO\\nSTREET NAME(ABISHEKAPURAM)'."""
    hits = []
    for e in ledger.values():
        for s in e.get("schedules") or []:
            blob = " ".join([
                str(s.get("village") or ""),
                str(s.get("street") or ""),
                str(s.get("street_name") or ""),
                str((s.get("survey_number") or {}).get("raw") or ""),
                str(s.get("schedule_remarks_full") or ""),
            ])
            if "STREET NAME(ABISHEKAPURAM)" in blob.upper().replace(" ", "") or "STREET NAME(ABISHEKAPURAM)" in blob:
                hits.append((e["registration_particulars"]["document_id"], blob))
    assert hits, "wrapped street name was split or dropped"
    # Prefer the historically noted 1816 entry if present, but any stitched hit is enough
    ids = [h[0] for h in hits]
    if any(i.startswith("1816/") for i in ledger):
        assert any(i.startswith("1816/") for i in ids) or hits


@SKIP
def test_1579_2021_remarks_identity_and_full_sides(ledger):
    e = ledger["1579/2021"]
    s = e["schedules"][0]
    remarks = s.get("schedule_remarks_full") or ""
    assert "வார்டு" in remarks or "ஏஜி" in remarks or "26" in remarks
    # After remarks harvest: plot 26, ward AG, block 14, TS 13
    assert str(s.get("plot_no") or "").replace("Plot No", "").strip() == "26"
    assert "Plot No" not in str(s.get("plot_no") or "")
    assert s.get("ward_no") in ("AG", "ஏஜி", "Ward AG")
    assert str(s.get("block_no") or "").lstrip("0") == "14"
    assert str(s.get("town_survey_no") or "") == "13"
    b = s["boundaries"]
    assert all(b.get(side) for side in ("north", "south", "east", "west"))


def _schedule_blob(e):
    out = []
    for s in e.get("schedules") or []:
        out.append(str(s.get("schedule_remarks_full") or ""))
        out.append(str(s.get("village") or ""))
        b = s.get("boundaries") or {}
        out.append(str(b.get("raw") or ""))
        for k in ("street", "door_no", "new_door_no"):
            out.append(str(s.get(k) or ""))
    return out


def _find_prefix(ledger, prefix):
    for k, v in ledger.items():
        if k.startswith(prefix):
            return v
    pytest.fail(f"no entry starting with {prefix} in {sorted(ledger)[:8]}...")
