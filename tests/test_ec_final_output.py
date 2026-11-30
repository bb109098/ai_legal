"""FINAL_OUTPUT pack: user-facing files only, no fake Master EC, traces untouched."""
import json
import os
from pathlib import Path

from ec_final_output import write_final_output, FINAL_DIRNAME


def _min_pdf(path: Path, text: str = "Certificate of Encumbrance on Property", pad: int = 1200) -> Path:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET\n".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = [0]
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    startxref = len(out)
    out += f"xref\n0 {len(objects)+1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{startxref}\n%%EOF\n".encode()
    out += b"\n%" + b"X" * pad
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _8396_like_run(tmp_path: Path, with_certified_ec: bool = False) -> Path:
    run = tmp_path / "run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst"
    run.mkdir()
    downloads = run / "ec_engine_full_trace" / "downloaded_ec_pdfs"
    downloads.mkdir(parents=True)
    # Marker in the trace folder — must still be there afterwards.
    (run / "ec_engine_full_trace" / "KEEP_ME.txt").write_text("trace stays", encoding="utf-8")

    _min_pdf(run / "01_Root_Doc_8396_2022.pdf", "Target deed 8396/2022", pad=200)
    _min_pdf(run / "02_PR_Doc_3086_2007.pdf", "Parent deed 3086/2007", pad=200)
    _write_json(run / "01_portal_summary.json", {
        "success": True, "doc_no": "8396", "year": "2022", "sro_name": "Trichy Joint 1",
    })
    plan = {
        "settings": {"threshold": 200},
        "queries": {
            "ward_aj": {
                "query_id": "UQ_01",
                "sro_name": "Trichy Joint 1",
                "villages": ["WARD -AJ (Piratiyur East)"],
                "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
                "date_start": "01-Jan-1975",
                "date_end": "30-Nov-2026",
                "status": "INCOMPLETE",
                "windows": [
                    {
                        "date_start": "01-Jan-1975",
                        "date_end": "29-Dec-2017",
                        "status": "NIL_VERIFIED",
                        "search_count": 0,
                        "reason": "countNoRecords=0",
                        "villages": ["WARD -AJ (Piratiyur East)"],
                        "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
                    },
                    {
                        "date_start": "30-Dec-2017",
                        "date_end": "30-Nov-2026",
                        "status": "BUDGET_EXHAUSTED",
                        "search_count": None,
                        "reason": "search budget exhausted; not searched",
                        "villages": ["WARD -AJ (Piratiyur East)"],
                        "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
                    },
                ],
            },
            "added_villages": {
                "query_id": "UQ_ADDED",
                "sro_name": "Trichy Joint 1",
                "villages": ["Piratiyur", "Piratiyur(East)"],
                "surveys": [["71", "2"], ["94", "1"], ["95", "1"]],
                "date_start": "01-Jan-1975",
                "date_end": "30-Nov-2026",
                "status": "PENDING",
                "windows": [],
            },
        },
    }
    _write_json(run / "ec_query_plan.json", plan)

    if with_certified_ec:
        pdf = downloads / "EC_UQ_01_01-Jan-2010_to_31-Dec-2010.pdf"
        _min_pdf(pdf, "Certificate of Encumbrance on Property Document No 1")
        # point the first window at it and mark certified so MATCHED can be computed
        plan["queries"]["ward_aj"]["windows"][0] = {
            "date_start": "01-Jan-2010",
            "date_end": "31-Dec-2010",
            "status": "CERTIFIED",
            "search_count": 0,  # empty extract in this unit test
            "pdf_record_count": 0,
            "pdf_saved": str(pdf),
            "reason": "OK",
            "villages": ["WARD -AJ (Piratiyur East)"],
            "surveys": [["71", "2"]],
        }
        _write_json(run / "ec_query_plan.json", plan)

    return run


def test_final_output_incomplete_without_fake_master(tmp_path):
    run = _8396_like_run(tmp_path, with_certified_ec=False)
    result = write_final_output(str(run), log_callback=lambda m: None)
    out = Path(result["output_dir"])
    assert out.name == FINAL_DIRNAME
    assert result["coverage"] == "INCOMPLETE"
    assert "COVERAGE: INCOMPLETE" in result["headline"]
    assert (out / "Final_EC_Ledger.json").is_file()
    assert (out / "EC_Coverage_Reconciliation.json").is_file()
    assert (out / "EC_Coverage_Reconciliation.txt").is_file()
    assert (out / "README.txt").is_file()
    assert (out / "Target_Deed_8396_2022.pdf").is_file()
    assert (out / "Parent_Deed_3086_2007.pdf").is_file()
    # No fake master
    assert not list(out.glob("Master_Property_EC_*.pdf"))
    assert result.get("master_ec") in (None, "", False)
    # Trace untouched
    assert (run / "ec_engine_full_trace" / "KEEP_ME.txt").read_text(encoding="utf-8") == "trace stays"
    rec = json.loads((out / "EC_Coverage_Reconciliation.json").read_text(encoding="utf-8"))
    statuses = {w["query_id"]: {row["status"] for row in rec["windows"] if row["query_id"] == w["query_id"]} for w in rec["windows"]}
    by_q = {}
    for w in rec["windows"]:
        by_q.setdefault(w["query_id"], set()).add(w["status"])
    assert "NIL_VERIFIED" in by_q["UQ_01"]
    assert "BUDGET_EXHAUSTED" in by_q["UQ_01"]
    assert "PENDING" in by_q["UQ_ADDED"]
    assert rec["totals"]["json_unique_entries"] == 0
    assert rec["totals"]["certified_pdfs_merged"] == 0
    readme = (out / "README.txt").read_text(encoding="utf-8")
    assert readme.startswith("FINAL OUTPUT —")
    assert "COVERAGE: INCOMPLETE" in readme
    assert "What remains" in readme or "Coverage is INCOMPLETE" in readme
    assert "no certified survey EC PDFs" in readme.lower() or "no fake file" in readme.lower() or "Master EC PDF written: no" in readme


def test_final_output_writes_master_only_from_certified_ecs(tmp_path):
    run = _8396_like_run(tmp_path, with_certified_ec=True)
    # A deed-copy misnamed as Master in the downloads folder must not be used
    _min_pdf(run / "ec_engine_full_trace" / "downloaded_ec_pdfs" / "Deed_Document_Copy_NOT_an_EC.pdf",
             "This is a registered deed, not an encumbrance certificate")
    result = write_final_output(str(run), log_callback=lambda m: None)
    out = Path(result["output_dir"])
    masters = list(out.glob("Master_Property_EC_*.pdf"))
    assert len(masters) == 1
    assert "01-Jan-2010" in masters[0].name and "31-Dec-2010" in masters[0].name
    # Deed copy was not published as the master
    assert (out / "Deed_Document_Copy_NOT_an_EC.pdf").exists() is False
    assert (run / "ec_engine_full_trace" / "KEEP_ME.txt").is_file()


def test_final_output_ledger_includes_docless_counts(tmp_path, monkeypatch):
    """When a ledger is passed in, its doc-less totals appear in the reconciliation."""
    run = _8396_like_run(tmp_path, with_certified_ec=False)
    ledger = {
        "transactions": [
            {"document_id": "NO_DOC:x:1", "ledger_flags": ["NO_DOC_NUMBER_KEPT_FOR_REVIEW"],
             "registration_particulars": {}, "source_pdfs": []},
            {"document_id": "100/1980", "ledger_flags": [], "registration_particulars": {}, "source_pdfs": []},
        ],
        "total_unique_transactions": 2,
        "duplicates_removed": 3,
        "doc_less_entries_kept": 1,
    }
    result = write_final_output(str(run), ledger=ledger, log_callback=lambda m: None)
    rec = json.loads((Path(result["output_dir"]) / "EC_Coverage_Reconciliation.json").read_text(encoding="utf-8"))
    assert rec["totals"]["json_unique_entries"] == 2
    assert rec["totals"]["duplicates_removed"] == 3
    assert rec["totals"]["doc_less_entries_kept"] == 1
    packed = json.loads((Path(result["output_dir"]) / "Final_EC_Ledger.json").read_text(encoding="utf-8"))
    assert packed["doc_less_entries_kept"] == 1


def test_root_deed_copy_is_not_labelled_as_parent(tmp_path):
    """A second copy of the target deed (official_encumbrance_certificate.pdf under
    01_Root_Doc_<doc>_<year>/) must not be published as Parent_Deed_<same doc>."""
    run = _8396_like_run(tmp_path, with_certified_ec=False)
    # Remove the real parent so the only other PDF is a root-deed duplicate.
    (run / "02_PR_Doc_3086_2007.pdf").unlink()
    dup = run / "deeds" / "01_Root_Doc_8396_2022" / "official_encumbrance_certificate.pdf"
    _min_pdf(dup, "Target deed duplicate, not a parent", pad=200)
    result = write_final_output(str(run), ledger={
        "transactions": [], "total_unique_transactions": 0,
        "duplicates_removed": 0, "doc_less_entries_kept": 0,
    }, log_callback=lambda m: None)
    out = Path(result["output_dir"])
    assert (out / "Target_Deed_8396_2022.pdf").is_file()
    assert not (out / "Parent_Deed_8396_2022.pdf").exists()
    assert not list(out.glob("Parent_Deed_*.pdf"))
