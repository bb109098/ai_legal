"""Issue 1 (traversal side): an officially cited PR deed must be traversed - and its own PR
citations queued - even when its village / survey differ from the child deed because of an
administrative boundary shift (rural revenue village -> urban ward / TSLR, layout consolidation,
SRO bifurcation). Fixture: 8396/2022 -> 3086/2007 -> {1572/2007, 1644/2007, 1904/2007}."""
import glob
import json
import os

import pytest

import recursive_pr_engine as rpe
from recursive_pr_engine import RecursivePREngine
from pdf_deterministic_extractor import PDFDeterministicExtractor as X

TJ3 = {"sro_id": "SRO_TJ3", "sro_name": "Trichy Joint 3"}      # root SRO (created after 2007)
TJ1 = {"sro_id": "SRO_TJ1", "sro_name": "Trichy Joint 1"}      # mother SRO
MAN = {"sro_id": "SRO_MAN", "sro_name": "Manachanallur"}       # sister SRO (homonym holder)
SRG = {"sro_id": "SRO_SRG", "sro_name": "Srirangam"}           # sister SRO (true rural parent)
DISTRICT = [TJ1, TJ3, MAN, SRG]


def _extraction(doc_id, executants, claimants, pr_lines, village, survey, remarks=""):
    """Builds an extraction exactly as the extractor would, using the real PR harvesting path."""
    pr_raw = X._extract_pr_raw_from_lines(pr_lines) if pr_lines else ""
    d_no, yr = doc_id.split("/")
    return {
        "success": True,
        "document_metadata": {"search_query_doc": d_no, "search_query_year": yr},
        "entries": [{
            "registration_particulars": {"document_number": d_no, "registration_year": yr, "document_id": doc_id},
            "parties": {"executants": [X._format_party_entry(n) for n in executants],
                        "claimants": [X._format_party_entry(n) for n in claimants]},
            "pr_lineage": {"pr_raw": pr_raw, "pr_documents": X._parse_pr_string(pr_raw, exclude_doc_id=doc_id)},
            "financials": {},
            "schedules": [{"village": village, "survey_number": {"raw": survey}, "schedule_remarks_full": remarks,
                           "boundaries": {}, "flat_details": {}}],
        }],
    }


ROOT_8396 = dict(villages=["WARD -AJ (Piratiyur East)"], surveys=["19,71/2,94/1,95/1"],
                 ext=_extraction("8396/2022", ["Lakshmi Constructions"], ["Bala Murugan"],
                                 ["PR Number/முந்தைய ஆவண எண்:", "3086/2007"], "WARD -AJ (Piratiyur East)",
                                 "19,71/2,94/1,95/1", "புதிய வார்டு ஏஜே, புதிய பிளாக் 2, புதிய டி.எஸ்.நெ.19 ஆகும்"))

PR_3086_LINES = ["PR Number/முந்தைய ஆவண எண்: 1572/ 2007, 1644/", "2007, 1904/ 2007"]


def _install_fakes(monkeypatch, registry):
    """registry: {(sro_id, doc_id): {"villages":[], "surveys":[], "ext": extraction}}"""
    marker_to_ext = {}

    def fake_fetch(sro_id, sro_name, doc_no, year, book_no="1", run_folder="", log_callback=None):
        key = (sro_id, f"{doc_no}/{year}")
        rec = registry.get(key)
        base = {"success": False, "doc_no": doc_no, "year": year, "sro_id": sro_id, "sro_name": sro_name,
                "total_records_found": 0, "schedules": [], "survey_numbers": [], "villages": [], "error": "NO_RECORDS_FOUND"}
        if not rec:
            return base
        marker = f"{sro_id}|{doc_no}/{year}"
        marker_to_ext[marker] = rec["ext"]
        res = dict(base, success=True, total_records_found=1, error=None,
                   survey_numbers=rec["surveys"], villages=rec["villages"])
        if run_folder:
            os.makedirs(run_folder, exist_ok=True)
            pdf = os.path.join(run_folder, "official_encumbrance_certificate.pdf")
            with open(pdf, "wb") as fh:
                fh.write(b"%PDF-1.7\n" + marker.encode() + b"\n" + b"0" * 2048)
            res["official_pdf_saved"] = pdf
        return res

    def fake_extract(pdf_path, doc_no="", year="", sro=""):
        with open(pdf_path, "rb") as fh:
            marker = fh.read().split(b"\n")[1].decode()
        return json.loads(json.dumps(marker_to_ext[marker]))

    monkeypatch.setattr(rpe.EngineACore, "fetch_portal_document", staticmethod(fake_fetch))
    monkeypatch.setattr(rpe.PDFDeterministicExtractor, "extract_from_pdf", staticmethod(fake_extract))
    monkeypatch.setattr(rpe.time, "sleep", lambda s: None)
    monkeypatch.setattr(RecursivePREngine, "find_district_sros",
                        classmethod(lambda cls, sid, sname, did="": ("Trichy", DISTRICT, TJ1)))


def _run(tmp_path, root=TJ3, doc="8396", year="2022"):
    return RecursivePREngine.execute_lineage_discovery(doc, year, root["sro_id"], root["sro_name"],
                                                       run_folder=str(tmp_path), log_callback=None)


def _base_registry(genuine_3086_claimants):
    return {
        (TJ3["sro_id"], "8396/2022"): ROOT_8396,
        # Homonym 3086/2007 at a sister SRO earlier in the cascade (different deed entirely)
        (MAN["sro_id"], "3086/2007"): dict(villages=["Samayapuram"], surveys=["22/3"],
                                           ext=_extraction("3086/2007", ["Unrelated Seller"], ["Unrelated Buyer"],
                                                           ["PR Number/முந்தைய ஆவண எண்:", "77/1990"], "Samayapuram", "22/3")),
        # Genuine rural parent: Kambarasampettai SF 131/1B, cites three parents
        (SRG["sro_id"], "3086/2007"): dict(villages=["Kambarasampettai"], surveys=["131/1B"],
                                           ext=_extraction("3086/2007", ["Kannan", "Selvi", "Ramasamy"], genuine_3086_claimants,
                                                           PR_3086_LINES, "Kambarasampettai", "131/1B")),
        (SRG["sro_id"], "1572/2007"): dict(villages=["Kambarasampettai"], surveys=["131/1B"],
                                           ext=_extraction("1572/2007", ["Muthu"], ["Kannan"],
                                                           ["PR Number/முந்தைய ஆவண எண்:", "500/1998"], "Kambarasampettai", "131/1B")),
        (TJ1["sro_id"], "1644/2007"): dict(villages=["Kambarasampettai"], surveys=["131/1C"],
                                           ext=_extraction("1644/2007", ["Velu"], ["Selvi"], ["PR Number/முந்தைய ஆவண எண்:", "-"],
                                                           "Kambarasampettai", "131/1C")),
        # 1904/2007 is not indexed online anywhere -> offline citation edge (never silently dropped)
        (SRG["sro_id"], "500/1998"): dict(villages=["Kambarasampettai"], surveys=["131/1"],
                                          ext=_extraction("500/1998", ["Periyasamy"], ["Muthu"], ["PR Number/முந்தைய ஆவண எண்:", "-"],
                                                          "Kambarasampettai", "131/1")),
    }


def _edge(lineage, child, parent):
    return next((e for e in lineage["lineage_edges"] if e["from_child"] == child and e["to_parent"] == parent), None)


def test_8396_parent_not_at_child_sro_is_missing_not_district_swept(tmp_path, monkeypatch):
    """3086/2007 lives at Srirangam, not at the child's Trichy Joint 3. Do not guess sister offices."""
    _install_fakes(monkeypatch, _base_registry(["Lakshmi Constructions"]))
    lin = _run(tmp_path)
    assert lin["master_deeds"]["8396/2022"]["verification_status"] == "ROOT_TARGET"
    miss = lin["missing_documents"]
    assert any(d["document_id"] == "3086/2007" for d in miss)
    rec = next(d for d in miss if d["document_id"] == "3086/2007")
    assert rec["reason"] == "NOT_GENERATED_INTERNALLY"
    assert rec["hint"] == "possible SRO split; check in full EC"
    assert rec["referenced_by"]["document_id"] == "8396/2022"
    # Child SRO first, then the district mother SRO as the last-resort FALLBACK; sister offices
    # (Srirangam, Manachanallur) are never queried, so the genuine Srirangam copy is not auto-fetched.
    assert [t["sro_name"] for t in rec["tried_sros"]] == ["Trichy Joint 3", "Trichy Joint 1"]
    assert [t["source"] for t in rec["tried_sros"]] == ["child_sro", "cascade_fallback"]
    assert lin["master_deeds"]["3086/2007"]["verification_status"] == "NOT_GENERATED_INTERNALLY"
    assert "1572/2007" not in lin["master_deeds"]
    assert (tmp_path / "engine_a_missing_documents.json").is_file()
    payload = json.loads((tmp_path / "engine_a_missing_documents.json").read_text(encoding="utf-8"))
    assert payload["documents"][0]["document_id"] == "3086/2007"


def test_remarks_cited_sro_is_tried_and_can_resolve_the_parent(tmp_path, monkeypatch):
    """A remarks R/<office>/Book cite is an allowed try; no other offices are guessed."""
    ext = _extraction("8396/2022", ["Lakshmi Constructions"], ["Bala Murugan"],
                      ["PR Number/முந்தைய ஆவண எண்:", "3086/2007"], "WARD -AJ (Piratiyur East)",
                      "19,71/2,94/1,95/1",
                      "கம்பரசம்பேட்டை கிராமம் அயன் புஞ்சை சர்வே எண் 131/1B. இந்த ஆவணம் R/Srirangam/Book 1/3086/2007 எண்ணாக பதிவு")
    reg = _base_registry(["Lakshmi Constructions"])
    reg[(TJ3["sro_id"], "8396/2022")] = dict(
        villages=["WARD -AJ (Piratiyur East)"], surveys=["19,71/2,94/1,95/1"], ext=ext)
    from sro_availability import official_sro_id
    official = official_sro_id("Srirangam") or SRG["sro_id"]
    if official != SRG["sro_id"]:
        for (sid, doc), rec in list(reg.items()):
            if sid == SRG["sro_id"]:
                reg[(official, doc)] = rec
    _install_fakes(monkeypatch, reg)
    lin = _run(tmp_path)
    d = lin["master_deeds"]["3086/2007"]
    assert d["sro_name"] == "Srirangam"
    assert d["verification_status"] == "CONCORDANCE_CONFIRMED"
    assert "3086/2007" not in {m["document_id"] for m in lin["missing_documents"]}
    assert d["sro_source"] == "remarks_named" and d["verbatim_sro_confirmed"] is True
    # 1572 is at the same SRO as the resolved parent. 1644 lives at Trichy Joint 1: it is NOT guessed
    # at a sister office, but the last-resort mother-SRO fallback finds it, clearly marked.
    assert "1572/2007" in lin["master_deeds"]
    d1644 = lin["master_deeds"]["1644/2007"]
    assert d1644["sro_source"] == "cascade_fallback" and d1644["verbatim_sro_confirmed"] is False
    assert "found via fallback SRO cascade in Trichy Joint 1; not named in remarks; verify in full EC" in d1644["fallback_note"]
    assert "1644/2007" not in {m["document_id"] for m in lin["missing_documents"]}
    fb = {r["document_id"]: r for r in lin["fallback_resolved"]}
    assert fb["1644/2007"]["found_in_sro"]["sro_name"] == "Trichy Joint 1"
    assert fb["1644/2007"]["source"] == "cascade_fallback"
    assert fb["1644/2007"]["hint"] == "possible SRO split; check in full EC"
    assert fb["1644/2007"]["referenced_by"]["document_id"] == "3086/2007"
    assert any(m["document_id"] == "1904/2007" for m in lin["missing_documents"])
    payload = json.loads((tmp_path / "engine_a_missing_documents.json").read_text(encoding="utf-8"))
    assert [r["document_id"] for r in payload["fallback_resolved"]] == ["1644/2007"]
    edge = _edge(lin, "3086/2007", "1644/2007")
    assert edge["sro_source"] == "cascade_fallback" and edge["verbatim_sro_confirmed"] is False
    folder = d1644["folder"]
    res = json.loads(open(os.path.join(folder, "03_lineage_resolution.json"), encoding="utf-8").read())
    assert res["sro_source"] == "cascade_fallback" and res["verbatim_sro_confirmed"] is False
    ext = json.loads(open(os.path.join(folder, "02_pdf_detailed_extraction.json"), encoding="utf-8").read())
    assert ext["document_metadata"]["sro_name_provenance"] == "cascade_fallback"


def test_mismatch_at_child_sro_is_flagged_and_not_kept(tmp_path, monkeypatch):
    """A homonym that downloads at the child's SRO but does not match survey/village is not kept."""
    reg = {
        (TJ3["sro_id"], "8396/2022"): ROOT_8396,
        (TJ3["sro_id"], "3086/2007"): dict(villages=["Samayapuram"], surveys=["22/3"],
                                           ext=_extraction("3086/2007", ["Unrelated Seller"], ["Unrelated Buyer"],
                                                           ["PR Number/முந்தைய ஆவண எண்:", "77/1990"], "Samayapuram", "22/3")),
    }
    _install_fakes(monkeypatch, reg)
    lin = _run(tmp_path)
    rec = next(d for d in lin["missing_documents"] if d["document_id"] == "3086/2007")
    assert rec["reason"] == "MISMATCH_SURVEY_VILLAGE"
    assert rec["hint"] == "possible SRO split; check in full EC"
    assert lin["master_deeds"]["3086/2007"]["verification_status"] == "NOT_GENERATED_INTERNALLY"


def test_same_sro_benchmark_behaviour_unchanged(tmp_path, monkeypatch):
    """1579/2021 -> 2776/1983 style chain at the same SRO: accepted at Tier 1 exactly as before."""
    S = TJ1
    reg = {
        (S["sro_id"], "1579/2021"): dict(villages=["Ward -AG (K.Abishekapuram)"], surveys=["173/2H"],
                                        ext=_extraction("1579/2021", ["Venkatraman"], ["Balamurugan"],
                                                        ["PR Number/முந்தைய ஆவண எண்:", "2776/1983"], "Ward -AG (K.Abishekapuram)", "173/2H")),
        (S["sro_id"], "2776/1983"): dict(villages=["K-Abishekapuram"], surveys=["173/2"],
                                        ext=_extraction("2776/1983", ["X"], ["Venkatraman"], ["PR Number/முந்தைய ஆவண எண்:", "-"],
                                                        "K-Abishekapuram", "173/2")),
    }
    _install_fakes(monkeypatch, reg)
    lin = _run(tmp_path, root=S, doc="1579", year="2021")
    d = lin["master_deeds"]["2776/1983"]
    assert d["sro_name"] == S["sro_name"]
    assert d["relationship"] == "PARENT_REFERENCE" and d["verification_status"] == "CONCORDANCE_CONFIRMED"
    assert _edge(lin, "1579/2021", "2776/1983")["relationship"] == "PARENT_REFERENCE"


# ---------------------------------------------------------------- triangulation unit tests
def _child(villages, surveys, ext=None):
    return {"doc_id": "C/2022", "sro_name": "X", "portal_data": {"villages": villages, "survey_numbers": surveys},
            "pdf_data": ext or {}}


def test_tokenised_survey_cells_and_ward_label_unwrap():
    child = _child(["WARD -AJ (Piratiyur East)"], ["19,71/2,94/1,95/1"])
    score, reasons = RecursivePREngine._triangulate_concordance(child, {"villages": ["Piratiyur"], "survey_numbers": ["94/1"]})
    assert "Survey Number Root Matches" in reasons and "Revenue Village Matches" in reasons
    assert score == 100.0


def test_tokenised_rule_never_pairs_bare_town_survey_with_rural_subdivision():
    # "5,19": comma-joined cell of bare (Town Survey) numbers. The legacy raw rule does not match
    # "19/2"; the new tokenised rule must not introduce a TS-vs-rural false match either.
    child = _child(["WARD -AJ (Piratiyur East)"], ["5,19"])
    _, reasons = RecursivePREngine._triangulate_concordance(child, {"villages": ["Kambarasampettai"], "survey_numbers": ["19/2"]})
    assert "Survey Number Root Matches" not in reasons


def test_old_survey_in_child_remarks_links_rural_parent():
    ext = _extraction("C/2022", ["A"], ["B"], [], "WARD -AJ (Piratiyur East)", "19",
                      "கம்பரசம்பேட்டை கிராமம் அயன் புஞ்சை சர்வே எண் 131/1B ல் உள்ள மனை")
    child = _child(["WARD -AJ (Piratiyur East)"], ["19"], ext)
    _, reasons = RecursivePREngine._triangulate_concordance(child, {"villages": ["Kambarasampettai"], "survey_numbers": ["131/1B"]})
    assert "Survey Number Root Matches" in reasons


def test_triangulation_never_scores_below_baseline():
    from conftest import load_baseline_module
    import sys
    legacy_mod = load_baseline_module("engines/engine_a/recursive_pr_engine.py", "legacy_rpe")
    legacy = legacy_mod.RecursivePREngine._triangulate_concordance
    villages = [[], ["Kambarasampettai"], ["WARD -AJ (Piratiyur East)"], ["Ward -AG (K.Abishekapuram)"], ["K-Abishekapuram"]]
    surveys = [[], ["131/1B"], ["19,71/2,94/1,95/1"], ["173/2H"], ["173/2"], ["13"], ["94/1"]]
    for cv in villages:
        for cs in surveys:
            for pv in villages:
                for ps in surveys:
                    for same in (False, True):
                        child = _child(cv, cs)
                        cand = {"villages": pv, "survey_numbers": ps}
                        new_score, _ = RecursivePREngine._triangulate_concordance(child, cand, is_same_sro=same)
                        old_score, _ = legacy(child, cand, is_same_sro=same)
                        assert new_score >= old_score, (cv, cs, pv, ps, same)


def _registry_homonym_last(claimants):
    """Genuine 3086/2007 earlier in the cascade (Manachanallur), homonym LAST (Srirangam)."""
    r = _base_registry(claimants)
    gen = r.pop((SRG["sro_id"], "3086/2007"))
    hom = r.pop((MAN["sro_id"], "3086/2007"))
    r[(MAN["sro_id"], "3086/2007")] = gen
    r[(SRG["sro_id"], "3086/2007")] = hom
    r[(MAN["sro_id"], "1572/2007")] = r.pop((SRG["sro_id"], "1572/2007"))
    r[(MAN["sro_id"], "500/1998")] = r.pop((SRG["sro_id"], "500/1998"))
    return r


def test_baseline_reproduces_depth_1_abort(tmp_path, monkeypatch):
    """Verified root cause of the 8396/2022 symptom: the genuine parent is rejected on geography,
    the next sister SRO's homonym overwrites the canonical PDF, the on-disk fallback then adopts
    the homonym's PDF (attributing it to the Tier 1 SRO) and queues the homonym's PRs, so
    1572/2007 / 1644/2007 / 1904/2007 are never traversed."""
    from conftest import load_baseline_module
    legacy = load_baseline_module("engines/engine_a/recursive_pr_engine.py", "legacy_rpe_repro")
    monkeypatch.setitem(_install_fakes.__globals__, "rpe", legacy)
    monkeypatch.setitem(_install_fakes.__globals__, "RecursivePREngine", legacy.RecursivePREngine)
    _install_fakes(monkeypatch, _registry_homonym_last(["Lakshmi Constructions"]))
    lin = legacy.RecursivePREngine.execute_lineage_discovery("8396", "2022", TJ3["sro_id"], TJ3["sro_name"], run_folder=str(tmp_path))
    assert "1572/2007" not in lin["master_deeds"]
    assert lin["master_deeds"]["3086/2007"]["sro_name"] == TJ3["sro_name"]  # mis-attributed


def test_download_failed_reason_when_portal_errors(tmp_path, monkeypatch):
    _install_fakes(monkeypatch, {(TJ3["sro_id"], "8396/2022"): ROOT_8396})
    import recursive_pr_engine as rpe
    orig = rpe.EngineACore.fetch_portal_document
    def fetch(sro_id, sro_name, doc_no, year, book_no="1", run_folder="", log_callback=None):
        if f"{doc_no}/{year}" != "8396/2022":
            return {"success": False, "doc_no": doc_no, "year": year, "sro_id": sro_id,
                    "sro_name": sro_name, "total_records_found": 0, "error": "CONNECTION_RESET"}
        return orig(sro_id=sro_id, sro_name=sro_name, doc_no=doc_no, year=year, book_no=book_no,
                    run_folder=run_folder, log_callback=log_callback)
    monkeypatch.setattr(rpe.EngineACore, "fetch_portal_document", staticmethod(fetch))
    lin = _run(tmp_path)
    rec = next(d for d in lin["missing_documents"] if d["document_id"] == "3086/2007")
    assert rec["reason"] == "DOWNLOAD_FAILED"
    assert "CONNECTION_RESET" in json.dumps(rec["tried_sros"])


def test_candidate_order_remarks_then_child_then_cascade_last_and_root_never_cascaded():
    child = {"doc_id": "8396/2022", "pdf_data": {"entries": [{"document_remarks": "R/Srirangam/Book 1/3086/2007"}]}}
    cands = RecursivePREngine._build_parent_sro_candidates("SRO_TJ3", "Trichy Joint 3", child, mother_sro=TJ1)
    assert [c["source"] for c in cands] == ["remarks_named", "child_sro", "cascade_fallback"]
    assert cands[0]["sro_name"] == "Srirangam" and cands[-1]["sro_name"] == "Trichy Joint 1"
    # mother == child SRO -> no duplicate cascade entry
    same = RecursivePREngine._build_parent_sro_candidates("SRO_TJ1", "Trichy Joint 1", None, mother_sro=TJ1)
    assert [c["source"] for c in same] == ["child_sro"]
    # remarks naming the mother office are tried once, as remarks_named (first), not again as fallback
    child2 = {"doc_id": "X/2020", "pdf_data": {"entries": [{"document_remarks": "R/Trichy Joint 1/Book 1/5/2001"}]}}
    c2 = RecursivePREngine._build_parent_sro_candidates("SRO_TJ3", "Trichy Joint 3", child2, mother_sro=TJ1)
    assert [x["source"] for x in c2].count("cascade_fallback") == 0


def test_cascade_fallback_deed_must_still_match_survey_or_village(tmp_path, monkeypatch):
    """A homonym at the mother SRO with unrelated survey/village is not accepted just because it exists."""
    reg = {
        (TJ3["sro_id"], "8396/2022"): ROOT_8396,
        (TJ1["sro_id"], "3086/2007"): dict(villages=["Samayapuram"], surveys=["22/3"],
                                           ext=_extraction("3086/2007", ["Unrelated Seller"], ["Unrelated Buyer"],
                                                           ["PR Number/முந்தைய ஆவண எண்:", "77/1990"], "Samayapuram", "22/3")),
    }
    _install_fakes(monkeypatch, reg)
    lin = _run(tmp_path)
    rec = next(d for d in lin["missing_documents"] if d["document_id"] == "3086/2007")
    assert rec["reason"] == "MISMATCH_SURVEY_VILLAGE"
    assert any(t["source"] == "cascade_fallback" and t["result"] == "MISMATCH_SURVEY_VILLAGE" for t in rec["tried_sros"])
    assert lin["fallback_resolved"] == []

