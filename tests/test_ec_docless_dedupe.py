"""Doc-less EC entries must be kept, flagged, sorted, and only carefully collapsed."""
import os
from pathlib import Path

import pytest

from ec_master_merger import ECMasterMerger
from ec_portal_client import ECPortalClient
from pdf_deterministic_extractor import PDFDeterministicExtractor

FLAG = ECMasterMerger.DOCLESS_FLAG


def _entry(source, *, d_no="", yr="", nature="Sale deed", execution="", registration="",
           executants=None, claimants=None, entry_index=1, sro="Trichy Joint 1"):
    return {
        "entry_index": entry_index,
        "registration_particulars": {
            "document_number": d_no,
            "registration_year": yr,
            "document_id": f"{d_no}/{yr}" if d_no and yr else "",
            "nature_of_deed": nature,
            "book_no": "1",
            "sro_name": sro,
            "dates": {
                "execution_date": execution,
                "presentation_date": "",
                "registration_date": registration,
            },
        },
        "parties": {
            "executants": executants or [{"name": "Ram", "raw": "Ram"}],
            "claimants": claimants or [{"name": "Sam", "raw": "Sam"}],
        },
        "schedules": [],
        "_source_pdf": source,
    }


def _compile(tmp_path, monkeypatch, entries_by_pdf, **kw):
    lookup = {}
    paths = []
    for name, ents in entries_by_pdf.items():
        p = tmp_path / name
        p.write_bytes(b"%PDF-1.4\n" + b"X" * 1100)
        lookup[str(p)] = ents
        lookup[name] = ents
        paths.append(str(p))

    monkeypatch.setattr(ECPortalClient, "inspect_ec_pdf", staticmethod(lambda b: {"authentic": True, "reason": "OK"}))

    def extract(path, *a, **k):
        ents = lookup.get(path) or lookup.get(os.path.basename(path)) or []
        return {"success": True, "entries": ents, "document_metadata": {"sro_name": "Trichy Joint 1"}}

    monkeypatch.setattr(PDFDeterministicExtractor, "extract_from_pdf", staticmethod(extract))
    return ECMasterMerger.compile_from_pdf_list(pdf_paths=paths, output_dir=None, **kw)


def test_docless_entry_is_kept_with_flag_and_unique_key(tmp_path, monkeypatch):
    src = "EC_JOB_01-Jan-1975_to_31-Dec-1990.pdf"
    report = _compile(tmp_path, monkeypatch, {
        src: [_entry(src, d_no="", yr="", entry_index=7, execution="12-May-1980", registration="13-May-1980")],
    })
    assert report["total_unique_transactions"] == 1
    assert report["doc_less_entries_kept"] == 1
    tx = report["transactions"][0]
    assert FLAG in tx["ledger_flags"]
    assert tx["document_id"].startswith("NO_DOC:")
    assert "7" in tx["document_id"]
    assert src.split(".")[0] in tx["document_id"] or src in (tx.get("_source_pdf") or "")


def test_numbered_entry_still_present_alongside_docless(tmp_path, monkeypatch):
    src = "EC_JOB_01-Jan-1975_to_31-Dec-1990.pdf"
    report = _compile(tmp_path, monkeypatch, {
        src: [
            _entry(src, d_no="100", yr="1981", entry_index=1, registration="01-Feb-1981"),
            _entry(src, d_no="", yr="", entry_index=2, registration="02-Feb-1981"),
        ],
    })
    assert report["total_unique_transactions"] == 2
    assert report["doc_less_entries_kept"] == 1
    ids = {t["document_id"] for t in report["transactions"]}
    assert "100/1981" in ids


def test_docless_collapsed_only_when_windows_overlap_and_fields_match(tmp_path, monkeypatch):
    a = "EC_A_01-Jan-1975_to_31-Dec-1990.pdf"
    b = "EC_B_01-Jan-1985_to_31-Dec-2000.pdf"  # overlaps
    same = dict(execution="12-May-1980", registration="13-May-1980", nature="Sale deed",
                executants=[{"name": "Ram", "raw": "Ram"}], claimants=[{"name": "Sam", "raw": "Sam"}])
    report = _compile(tmp_path, monkeypatch, {
        a: [_entry(a, entry_index=1, **same)],
        b: [_entry(b, entry_index=9, **same)],
    })
    assert report["total_unique_transactions"] == 1
    assert report["duplicates_removed"] == 1
    assert report["doc_less_entries_kept"] == 1
    notes = " ".join(report["transactions"][0].get("dedup_notes") or [])
    assert "overlapping" in notes.lower()
    sources = report["transactions"][0].get("source_pdfs") or []
    assert a in sources and b in sources


def test_docless_kept_separate_when_windows_do_not_overlap(tmp_path, monkeypatch):
    a = "EC_A_01-Jan-1975_to_31-Dec-1979.pdf"
    b = "EC_B_01-Jan-1990_to_31-Dec-1995.pdf"
    same = dict(execution="01-Jan-1978", registration="02-Jan-1978", nature="Sale deed")
    report = _compile(tmp_path, monkeypatch, {
        a: [_entry(a, entry_index=1, **same)],
        b: [_entry(b, entry_index=1, **same)],
    })
    assert report["total_unique_transactions"] == 2
    assert report["duplicates_removed"] == 0
    assert report["doc_less_entries_kept"] == 2


def test_docless_kept_separate_when_parties_differ(tmp_path, monkeypatch):
    a = "EC_A_01-Jan-1975_to_31-Dec-1990.pdf"
    b = "EC_B_01-Jan-1985_to_31-Dec-2000.pdf"
    common = dict(execution="12-May-1980", registration="13-May-1980", nature="Sale deed")
    report = _compile(tmp_path, monkeypatch, {
        a: [_entry(a, entry_index=1, claimants=[{"name": "Sam", "raw": "Sam"}], **common)],
        b: [_entry(b, entry_index=2, claimants=[{"name": "Other", "raw": "Other"}], **common)],
    })
    assert report["total_unique_transactions"] == 2
    assert report["doc_less_entries_kept"] == 2


def test_docless_without_date_sorts_at_end_of_its_window(tmp_path, monkeypatch):
    src = "EC_JOB_01-Jan-1975_to_31-Dec-1990.pdf"
    report = _compile(tmp_path, monkeypatch, {
        src: [
            _entry(src, d_no="50", yr="1985", entry_index=1, registration="15-Jun-1985"),
            _entry(src, d_no="", yr="", entry_index=2),  # no date → end of window (31-Dec-1990)
            _entry(src, d_no="40", yr="1978", entry_index=3, registration="01-Mar-1978"),
        ],
    })
    ids = [t["document_id"] for t in report["transactions"]]
    assert ids[0] == "40/1978"
    assert ids[1] == "50/1985"
    assert ids[2].startswith("NO_DOC:")


def test_numbered_duplicates_still_count_as_removed(tmp_path, monkeypatch):
    a = "EC_A_01-Jan-1975_to_31-Dec-1990.pdf"
    b = "EC_B_01-Jan-1980_to_31-Dec-2000.pdf"
    report = _compile(tmp_path, monkeypatch, {
        a: [_entry(a, d_no="200", yr="1982", entry_index=1, registration="01-Apr-1982")],
        b: [_entry(b, d_no="200", yr="1982", entry_index=1, registration="01-Apr-1982")],
    })
    assert report["total_unique_transactions"] == 1
    assert report["duplicates_removed"] == 1
    assert report["doc_less_entries_kept"] == 0
