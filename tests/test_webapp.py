"""Local web app: API, upload checks, captcha relay and report delivery (no portal, fake pipeline)."""
from __future__ import annotations

import json
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
ENGINE_B = str(REPO / "engines" / "engine_b")
if ENGINE_B not in sys.path:
    sys.path.insert(0, ENGINE_B)

from ec_captcha import RelayCaptchaSolver  # noqa: E402
from webapp import jobs as J  # noqa: E402
from webapp import server as S  # noqa: E402

H = {"X-AI-Legal-UI": "1"}

FAKE_PIPELINE = textwrap.dedent('''
    import os, sys, json, argparse
    sys.path.insert(0, r"%(engine_b)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", default=""); ap.add_argument("--year", default="")
    ap.add_argument("--sro", default=""); ap.add_argument("--sro_id", default="")
    ap.add_argument("--ec-max-searches", default=""); ap.add_argument("--fetch-mode", default="")
    ap.add_argument("--output_dir", default=""); ap.add_argument("--no_browser", action="store_true")
    ap.add_argument("--analyze-only", action="store_true"); ap.add_argument("--resume_run", default="")
    a = ap.parse_args()

    def write(run, extra=""):
        fo = os.path.join(run, "FINAL_OUTPUT"); os.makedirs(fo, exist_ok=True)
        open(os.path.join(fo, "Scrutiny_Report.html"), "w", encoding="utf-8").write(
            "<html><body><h1>Report</h1><p>%%s</p></body></html>" %% extra)
        json.dump({"complete": True}, open(os.path.join(fo, "Bundle_Manifest.json"), "w"))

    if a.analyze_only:
        print("[OFFLINE] analysing")
        write(a.resume_run, "saved-ok")
        sys.exit(0)
    if a.doc == "9999":
        print("[!] PORTAL_DAILY_LIMIT: Maximum Limit of 100 request"); sys.exit(2)
    run = os.path.join(a.output_dir, "run_20261203_000000_Doc_%%s_%%s_X" %% (a.doc, a.year))
    os.makedirs(run, exist_ok=True)
    print("Run Sandbox    : " + run, flush=True)
    print("[STEP 1/3] EXECUTING ENGINE A", flush=True)
    print("[STEP 2/3] EXECUTING ENGINE B", flush=True)
    if a.doc == "4242":
        from ec_captcha import human_solver
        code = human_solver().solve(b"\\x89PNG-fake-image")
        write(run, "CODE-OK" if code == "ABCD1" else "CODE-BAD:%%s" %% code)
    else:
        write(run, "live-ok")
    print("[STEP 3/3] EXECUTING ENGINE C", flush=True)
''' % {"engine_b": ENGINE_B})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    root = tmp_path / "pipeline"
    root.mkdir()
    (root / "run_scrutiny_pipeline.py").write_text(FAKE_PIPELINE, encoding="utf-8")
    saved = tmp_path / "saved"
    run = saved / "run_20261112_214255_Doc_1579_2021_Trichy_Joint_1"
    run.mkdir(parents=True)
    (run / "01_portal_summary.json").write_text("{}", encoding="utf-8")
    app = S.create_app(data_dir=tmp_path / "data", saved_run_dirs=[saved], python_exe=sys.executable,
                       dev=True, pipeline_root=root)
    monkeypatch.setattr(S.core, "portal_budget_line", lambda root=None: "Portal hits today: 0 / 100")
    return TestClient(app, base_url="http://127.0.0.1")


def _sro_name(client):
    hits = client.get("/api/sros", params={"q": "Trichy Joint 1"}).json()
    assert hits, "SRO master should contain Trichy Joint 1"
    return hits[0]["sro_id"]


def _wait(client, job_id, want=("done", "failed", "cancelled"), timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in want:
            return j
        time.sleep(0.2)
    raise AssertionError(f"timeout, last={j}")


def _post_live(client, doc="1579", year="2021", files=None, confirm="1"):
    data = {"mode": "live", "doc": doc, "year": year, "sro": _sro_name(client), "confirm_live": confirm}
    return client.post("/api/jobs", data=data, files=files or [], headers=H)


# ---------- unit ----------
def test_relay_captcha_solver_round_trip_and_cleanup(tmp_path):
    relay = tmp_path / "relay"
    solver = RelayCaptchaSolver(str(relay), timeout=10, poll=0.05)
    out = {}

    def run():
        out["code"] = solver.solve(b"image-bytes")

    t = threading.Thread(target=run)
    t.start()
    for _ in range(100):
        if (relay / "captcha_request.json").is_file():
            break
        time.sleep(0.05)
    req = json.loads((relay / "captcha_request.json").read_text())
    assert (relay / "captcha_request.png").read_bytes() == b"image-bytes"
    (relay / "captcha_answer.json").write_text(json.dumps({"id": "stale", "code": "WRONG"}))
    time.sleep(0.2)
    assert t.is_alive(), "an answer for another request id must be ignored"
    (relay / "captcha_answer.json").write_text(json.dumps({"id": req["id"], "code": "ab-cd1"}))
    t.join(10)
    assert out["code"] == "ABCD1"
    assert not list(relay.iterdir()), "image, request and answer are deleted afterwards"


def test_relay_captcha_times_out_without_answer(tmp_path):
    assert RelayCaptchaSolver(str(tmp_path / "r"), timeout=0.3, poll=0.05).solve(b"x") is None


def test_document_kind_guess_and_filenames():
    assert J.guess_document_kind("ENCUMBRANCE CERTIFICATE ...") == "Encumbrance certificate (EC)"
    assert J.guess_document_kind("பட்டா / சிட்டா") == "Patta"
    assert J.guess_document_kind("") == "Scanned PDF (no readable text)"
    assert J.guess_document_kind("", is_pdf=False) == "Scanned document or photo"
    assert J.safe_filename("..\\..\\evil name.pdf") == "evil name.pdf"
    assert J.friendly_error("x PORTAL_DAILY_LIMIT y", 2).startswith("The government portal's daily")


# ---------- API ----------
def test_local_only_and_ui_header_guard(env):
    assert env.get("/api/health").json()["ok"] is True
    assert env.post("/api/jobs", data={"mode": "live"}).status_code == 403
    bad = TestClient(env.app, base_url="http://evil.example")
    assert bad.get("/api/health").status_code == 403


def test_index_and_static_served(env):
    r = env.get("/")
    assert r.status_code == 200 and "Title Scrutiny" in r.text
    assert env.get("/static/app.js").status_code == 200
    assert env.get("/static/app.css").status_code == 200


def test_live_requires_confirmation_and_valid_inputs(env):
    assert _post_live(env, confirm="").status_code == 400
    assert _post_live(env, doc="abc").status_code == 400
    r = env.post("/api/jobs", data={"mode": "live", "doc": "1", "year": "2021", "sro": "No Such Office", "confirm_live": "1"}, headers=H)
    assert r.status_code == 400 and "SRO" in r.json()["detail"]


def test_live_flow_report_download_delete(env):
    r = _post_live(env, files=[("files", ("deed.pdf", b"%PDF-1.4\n%fake", "application/pdf"))])
    assert r.status_code == 200, r.text
    job = _wait(env, r.json()["id"])
    assert job["status"] == "done" and job["report_ready"] and job["bundle_complete"] is True
    assert job["uploads"][0]["used_in_report"] is False and len(job["uploads"][0]["sha256"]) == 64
    jid = job["id"]
    view = env.get(f"/api/jobs/{jid}/report")
    assert "live-ok" in view.text and "default-src 'none'" in view.headers["content-security-policy"]
    dl = env.get(f"/api/jobs/{jid}/report/download")
    assert "attachment" in dl.headers["content-disposition"] and "1579_2021" in dl.headers["content-disposition"]
    assert env.get("/api/jobs").json()[0]["id"] == jid
    assert env.delete(f"/api/jobs/{jid}", headers=H).json()["deleted"] is True
    assert env.get(f"/api/jobs/{jid}").status_code == 404


def test_captcha_is_relayed_through_the_browser_api(env):
    r = _post_live(env, doc="4242")
    jid = r.json()["id"]
    j = _wait(env, jid, want=("waiting_captcha", "done", "failed"))
    assert j["status"] == "waiting_captcha" and len(j["captcha_id"]) == 32
    assert env.get(f"/api/jobs/{jid}/captcha").content == b"\x89PNG-fake-image"
    assert env.post(f"/api/jobs/{jid}/captcha", data={"code": "!!"}, headers=H).status_code == 400
    stale = env.post(f"/api/jobs/{jid}/captcha", data={"code": "abcd1", "captcha_id": "0" * 32}, headers=H)
    assert stale.status_code == 409 and "changed" in stale.json()["detail"]
    assert env.get(f"/api/jobs/{jid}").json()["status"] == "waiting_captcha", "a stale answer must not be consumed"
    ok = env.post(f"/api/jobs/{jid}/captcha", data={"code": "abcd1", "captcha_id": j["captcha_id"]}, headers=H)
    assert ok.status_code == 200
    j = _wait(env, jid)
    assert j["status"] == "done"
    assert "CODE-OK" in env.get(f"/api/jobs/{jid}/report").text
    assert env.get(f"/api/jobs/{jid}/captcha").status_code == 404


def test_daily_limit_gives_plain_message_and_no_report(env):
    j = _wait(env, _post_live(env, doc="9999").json()["id"])
    assert j["status"] == "failed" and "daily request limit" in j["error"] and not j["report_ready"]
    assert env.get(f"/api/jobs/{j['id']}/report").status_code == 404
    assert "PORTAL_DAILY_LIMIT" in env.get(f"/api/jobs/{j['id']}/log").text


def test_saved_case_runs_offline_on_a_copy(env, tmp_path):
    runs = env.get("/api/saved-runs").json()
    assert runs[0]["doc"] == "1579" and "path" not in runs[0]
    r = env.post("/api/jobs", data={"mode": "saved", "saved_run": runs[0]["name"]}, headers=H)
    assert r.status_code == 200, r.text
    j = _wait(env, r.json()["id"])
    assert j["status"] == "done" and "saved-ok" in env.get(f"/api/jobs/{j['id']}/report").text
    original = tmp_path / "saved" / runs[0]["name"]
    assert not (original / "FINAL_OUTPUT").exists(), "the original saved case is never modified"
    assert env.post("/api/jobs", data={"mode": "saved", "saved_run": "../../etc"}, headers=H).status_code == 400


def test_upload_validation_rejects_wrong_types(env):
    bad = _post_live(env, files=[("files", ("run.exe", b"MZ\x90\x00", "application/octet-stream"))])
    assert bad.status_code == 400
    disguised = _post_live(env, files=[("files", ("note.pdf", b"MZ\x90\x00not a pdf", "application/pdf"))])
    assert disguised.status_code == 400
    assert env.get("/api/jobs").json() == [], "rejected uploads leave no case behind"


def test_job_ids_cannot_escape_the_data_folder(env):
    assert env.get("/api/jobs/..%5C..%5Cwindows/report").status_code == 404
    assert env.get("/api/jobs/not-an-id").status_code == 404


def test_pdf_endpoint_reports_missing_browser_plainly(env, monkeypatch):
    j = _wait(env, _post_live(env).json()["id"])
    monkeypatch.setattr(S, "render_pdf", lambda *a, **k: False)
    assert env.get(f"/api/jobs/{j['id']}/report/pdf").status_code == 501

    def fake(html, out, work):
        out.write_bytes(b"%PDF-1.4 " + b"x" * 2000)
        return True

    monkeypatch.setattr(S, "render_pdf", fake)
    r = env.get(f"/api/jobs/{j['id']}/report/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"


def test_log_hidden_outside_test_mode(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "run_scrutiny_pipeline.py").write_text(FAKE_PIPELINE, encoding="utf-8")
    app = S.create_app(data_dir=tmp_path / "d", saved_run_dirs=[], python_exe=sys.executable, dev=False, pipeline_root=root)
    c = TestClient(app, base_url="http://127.0.0.1")
    r = c.post("/api/jobs", data={"mode": "live", "doc": "1579", "year": "2021", "sro": c.get("/api/sros", params={"q": "Trichy Joint 1"}).json()[0]["sro_id"], "confirm_live": "1"}, headers=H)
    jid = r.json()["id"]
    _wait(c, jid)
    assert c.get(f"/api/jobs/{jid}/log").status_code == 404
