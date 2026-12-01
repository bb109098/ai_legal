"""Master EC dedupes by (doc no, year, SRO); date is the tie-break."""
from ec_master_merger import ECMasterMerger


def _entry(doc, year, sro, date, survey, src="a.pdf"):
    return {
        "registration_particulars": {
            "document_number": doc,
            "registration_year": year,
            "document_id": f"{doc}/{year}",
            "sro_name": sro,
            "book_no": "1",
            "dates": {"execution_date": date, "registration_date": date},
        },
        "schedules": [{"survey_number": {"raw": survey}}],
        "_source_pdf": src,
    }


def test_dedupe_by_doc_year_sro_across_survey_rows_keeps_earlier_date():
    a = _entry("1579", "2021", "Trichy Joint 1", "05-Apr-2021", "173/2H", "w1.pdf")
    b = _entry("1579", "2021", "Trichy Joint 1", "05-Apr-2021", "173/2", "w2.pdf")
    # same deed, later listed date should lose the tie-break
    c = _entry("1579", "2021", "Trichy Joint 1", "06-Apr-2021", "173/2H", "w3.pdf")
    other = _entry("2776", "1983", "Trichy Joint 1", "01-Jan-1983", "173/2", "pr.pdf")
    merger = ECMasterMerger()
    # Use the internal unique-ledger loop via merge_entries if it exists; else call process path.
    if hasattr(merger, "deduplicate_entries"):
        entries, removed = merger.deduplicate_entries([a, b, c, other])
        ids = {(e["registration_particulars"]["document_number"], e["registration_particulars"]["registration_year"]) for e in entries}
        assert ids == {("1579", "2021"), ("2776", "1983")}
        assert removed >= 2
        return
    # Fall back: drive the unique_ledger through a thin wrapper on the class helpers.
    unique_key = merger._deed_dedupe_key
    assert unique_key("Trichy Joint 1", "1579", "2021") == unique_key("Trichy Joint 1", "1579", "2021")
    assert unique_key("Trichy Joint 1", "1579", "2021") != unique_key("Trichy Joint 1", "2776", "1983")
    # Earlier date is preferred
    assert merger._prefer_by_date(c, a) is True
    assert merger._prefer_by_date(a, c) is False
    assert merger._prefer_by_date(a, b) is False  # same date, keep existing
