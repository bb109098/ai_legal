"""Local back end for the browser front end.

Run:  python -m webapp.server        (binds 127.0.0.1 only, default port 8765)

The browser never talks to TNREGINET. This server starts the existing pipeline as a child process on
this computer and relays the official captcha image to the page so a person can type it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .jobs import REPO_ROOT, JOB_ID_RE, JobRunner, JobStore
import ai_legal_app as core

STATIC_DIR = Path(__file__).resolve().parent / "static"
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "testserver"}
UI_HEADER = "x-ai-legal-ui"
NO_STORE = {"Cache-Control": "no-store"}


def find_browser() -> Optional[str]:
    cands = [
        os.environ.get("AI_LEGAL_PDF_BROWSER", ""),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in cands:
        if c and Path(c).is_file():
            return c
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        w = shutil.which(name)
        if w:
            return w
    return None


def render_pdf(html_path: Path, out_path: Path, work_dir: Path) -> bool:
    exe = find_browser()
    if not exe:
        return False
    profile = work_dir / ".pdf_profile"
    try:
        subprocess.run(
            [exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
             f"--user-data-dir={profile}", f"--print-to-pdf={out_path}", html_path.resolve().as_uri()],
            capture_output=True, timeout=90,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    return out_path.is_file() and out_path.stat().st_size > 1000


def _default_saved_dirs() -> List[Path]:
    env = os.environ.get("AI_LEGAL_SAVED_RUN_DIRS", "")
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    dirs = [REPO_ROOT / "output", Path(r"D:\ai_legal_clean\output")]
    return [d for d in dirs if d.is_dir()]


def create_app(data_dir: Optional[Path] = None, saved_run_dirs: Optional[List[Path]] = None,
               python_exe: Optional[str] = None, dev: Optional[bool] = None,
               pipeline_root: Optional[Path] = None) -> FastAPI:
    data_dir = Path(data_dir or os.environ.get("AI_LEGAL_WEBAPP_DATA") or (REPO_ROOT / "webapp_data"))
    store = JobStore(data_dir)
    runner = JobRunner(store, saved_run_dirs if saved_run_dirs is not None else _default_saved_dirs(), python_exe,
                       pipeline_root)
    dev_mode = dev if dev is not None else os.environ.get("AI_LEGAL_WEBAPP_DEV") == "1"
    max_searches = int(os.environ.get("AI_LEGAL_WEBAPP_MAX_SEARCHES", core.DEFAULT_MAX_SEARCHES))

    app = FastAPI(title="Title scrutiny (local)", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.runner = store, runner

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0].lower()
        if host not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Local access only."}, status_code=403)
        if request.method in ("POST", "PUT", "DELETE", "PATCH") and request.headers.get(UI_HEADER) != "1":
            return JSONResponse({"detail": "Missing UI header."}, status_code=403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            resp.headers.setdefault("Cache-Control", "no-cache")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    def _job(job_id: str) -> dict:
        if not JOB_ID_RE.match(job_id):
            raise HTTPException(404, "Case not found.")
        try:
            return store.load(job_id)
        except KeyError:
            raise HTTPException(404, "Case not found.")

    @app.get("/api/health")
    def health():
        return {"ok": True, "dev": dev_mode, "busy": runner.busy(), "pdf": bool(find_browser())}

    @app.get("/api/sros")
    def sros(q: str = "", limit: int = 12):
        hits = core.find_sros(q)[: max(1, min(limit, 50))]
        return [{"name": h.name, "sro_id": h.sro_id, "district": h.district, "label": h.label} for h in hits]

    @app.get("/api/budget")
    def budget():
        return {"line": core.portal_budget_line()}

    @app.get("/api/saved-runs")
    def saved_runs():
        return [{k: r[k] for k in ("name", "doc", "year", "sro_name")} for r in runner.saved_runs()][:30]

    @app.get("/api/jobs")
    def jobs():
        return [store.public(j) for j in store.list(20)]

    @app.post("/api/jobs")
    async def create_job(
        mode: str = Form("live"),
        doc: str = Form(""),
        year: str = Form(""),
        sro: str = Form(""),
        saved_run: str = Form(""),
        confirm_live: str = Form(""),
        files: List[UploadFile] = File(default=[]),
    ):
        mode = mode.strip().lower()
        if mode not in ("live", "saved"):
            raise HTTPException(400, "Unknown mode.")
        if runner.busy():
            raise HTTPException(409, "Another case is being prepared. Please wait for it to finish.")
        uploads = []
        for f in files:
            if not f.filename:
                continue
            uploads.append({"filename": f.filename, "data": await f.read()})

        if mode == "saved":
            src = runner.resolve_saved(saved_run.strip())
            if src is None:
                raise HTTPException(400, "That saved case was not found.")
            m = core_saved_match(src.name)
            job = store.create({"kind": "saved", "doc": m[0], "year": m[1], "sro_name": m[2], "sro_id": ""})
            try:
                if uploads:
                    store.add_uploads(job["id"], uploads)
                dest = runner.prepare_saved(job, src)
            except ValueError as e:
                store.delete(job["id"])
                raise HTTPException(400, str(e))
            runner.start(store.load(job["id"]), runner.saved_command(job, dest))
            return store.public(store.load(job["id"]))

        if confirm_live.strip().lower() not in ("1", "true", "yes", "on"):
            raise HTTPException(400, "Please confirm that this contacts the government portal from this computer.")
        errors, spec = core.validate_inputs(doc, year, sro, max_searches=max_searches)
        if spec is None:
            raise HTTPException(400, " ".join(errors))
        job = store.create({"kind": "live", "doc": spec.doc, "year": spec.year,
                            "sro_name": spec.sro_name, "sro_id": spec.sro_id})
        try:
            if uploads:
                store.add_uploads(job["id"], uploads)
            cmd = runner.live_command(store.load(job["id"]), max_searches)
        except ValueError as e:
            store.delete(job["id"])
            raise HTTPException(400, str(e))
        runner.start(store.load(job["id"]), cmd)
        return store.public(store.load(job["id"]))

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        return store.public(_job(job_id))

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        _job(job_id)
        return {"cancelled": runner.cancel(job_id)}

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str):
        _job(job_id)
        runner.cancel(job_id)
        store.delete(job_id)
        return {"deleted": True}

    @app.get("/api/jobs/{job_id}/captcha")
    def captcha_image(job_id: str):
        _job(job_id)
        p = store.dir(job_id) / "relay" / "captcha_request.png"
        if not p.is_file():
            raise HTTPException(404, "No security code is needed right now.")
        return Response(p.read_bytes(), media_type="image/png", headers=NO_STORE)

    @app.post("/api/jobs/{job_id}/captcha")
    def captcha_submit(job_id: str, code: str = Form(""), captcha_id: str = Form("")):
        _job(job_id)
        outcome = runner.submit_captcha(job_id, code, captcha_id)
        if outcome == "stale":
            raise HTTPException(409, "The security code image just changed. Please type the new one shown now.")
        if outcome != "ok":
            raise HTTPException(400, "Please type the 4 to 8 letters and digits shown in the image.")
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/confirm-captcha")
    def confirm_captcha_image(job_id: str):
        _job(job_id)
        p = store.dir(job_id) / "relay" / "confirm_captcha.png"
        if not p.is_file():
            raise HTTPException(404, "No security code is needed right now.")
        return Response(p.read_bytes(), media_type="image/png", headers=NO_STORE)

    @app.get("/api/jobs/{job_id}/progress")
    def progress(job_id: str):
        _job(job_id)
        return store.progress_view(job_id)

    @app.post("/api/jobs/{job_id}/confirm")
    def confirm_submit(job_id: str, answer: str = Form(""), confirm_id: str = Form(""), code: str = Form("")):
        _job(job_id)
        outcome = runner.submit_confirmation(job_id, answer, confirm_id, code)
        if outcome == "stale":
            raise HTTPException(409, "The property details just changed. Please check the details shown now.")
        if outcome == "invalid_code":
            raise HTTPException(400, "Please type the 4 to 8 letters and digits shown in the image, or leave it empty.")
        if outcome != "ok":
            raise HTTPException(400, "There is nothing to confirm right now.")
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/log")
    def log(job_id: str):
        if not dev_mode:
            raise HTTPException(404, "Not available.")
        _job(job_id)
        return Response(runner.log_tail(job_id), media_type="text/plain; charset=utf-8", headers=NO_STORE)

    def _report(job_id: str):
        job = _job(job_id)
        p = store.report_path(job)
        if p is None:
            raise HTTPException(404, "The report is not ready.")
        return job, p

    @app.get("/api/jobs/{job_id}/report")
    def report_view(job_id: str):
        _, p = _report(job_id)
        return FileResponse(p, media_type="text/html; charset=utf-8", headers={
            **NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"})

    @app.get("/api/jobs/{job_id}/report/download")
    def report_download(job_id: str):
        job, p = _report(job_id)
        name = f"Title_Scrutiny_Report_{job['doc']}_{job['year']}.html"
        return FileResponse(p, media_type="text/html; charset=utf-8", filename=name, headers=NO_STORE)

    @app.get("/api/jobs/{job_id}/report/pdf")
    def report_pdf(job_id: str):
        job, p = _report(job_id)
        out = store.dir(job_id) / "Scrutiny_Report.pdf"
        if not out.is_file() or out.stat().st_mtime < p.stat().st_mtime:
            if not render_pdf(p, out, store.dir(job_id)):
                raise HTTPException(501, "PDF is not available on this computer. Use Download report or Print.")
        return FileResponse(out, media_type="application/pdf",
                            filename=f"Title_Scrutiny_Report_{job['doc']}_{job['year']}.pdf", headers=NO_STORE)

    @app.post("/api/jobs/{job_id}/llm-pack")
    def llm_pack_build(job_id: str):
        """Build/refresh the LLM Review Pack from the completed run (does not re-run the pipeline)."""
        job = _job(job_id)
        if not store.report_path(job):
            raise HTTPException(409, "The Python report is not ready yet.")
        try:
            pack_dir = store.ensure_llm_pack(job)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"Could not build LLM pack: {e}") from e
        return {
            "ok": True,
            "pack_dir": str(pack_dir),
            "zip_ready": bool(store.llm_pack_zip_path(job)),
            "llm_pack_ready": True,
            "llm_report_ready": bool(store.llm_report_html_path(job)),
        }

    @app.get("/api/jobs/{job_id}/llm-pack/download")
    def llm_pack_download(job_id: str):
        job = _job(job_id)
        z = store.llm_pack_zip_path(job)
        if z is None and store.report_path(job):
            try:
                store.ensure_llm_pack(job)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(500, f"Could not build LLM pack: {e}") from e
            z = store.llm_pack_zip_path(job)
        if z is None:
            raise HTTPException(404, "LLM Review Pack is not available.")
        name = f"LLM_Review_Pack_{job['doc']}_{job['year']}.zip"
        return FileResponse(z, media_type="application/zip", filename=name, headers=NO_STORE)

    @app.get("/api/jobs/{job_id}/llm-report")
    def llm_report_view(job_id: str):
        job = _job(job_id)
        p = store.llm_report_html_path(job)
        if p is None:
            raise HTTPException(404, "The LLM reasoned report is not ready.")
        return FileResponse(p, media_type="text/html; charset=utf-8", headers={
            **NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"})

    @app.get("/api/jobs/{job_id}/llm-report/download")
    def llm_report_download(job_id: str):
        job = _job(job_id)
        p = store.llm_report_html_path(job)
        if p is None:
            raise HTTPException(404, "The LLM reasoned report is not ready.")
        name = f"LLM_Reasoned_Report_{job['doc']}_{job['year']}.html"
        return FileResponse(p, media_type="text/html; charset=utf-8", filename=name, headers=NO_STORE)

    @app.post("/api/jobs/{job_id}/advocate-pack")
    def advocate_pack_build(job_id: str):
        """Build/refresh the Advocate Opinion Pack (post-run; no portal)."""
        job = _job(job_id)
        if not store.report_path(job):
            raise HTTPException(409, "The Python report is not ready yet.")
        try:
            pack_dir = store.ensure_advocate_pack(job)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"Could not build advocate pack: {e}") from e
        return {
            "ok": True,
            "pack_dir": str(pack_dir),
            "advocate_pack_ready": True,
            "advocate_report_ready": bool(store.advocate_html_path(job)),
        }

    @app.get("/api/jobs/{job_id}/advocate-pack/download")
    def advocate_pack_download(job_id: str):
        job = _job(job_id)
        z = store.advocate_pack_zip_path(job)
        if z is None and store.report_path(job):
            try:
                store.ensure_advocate_pack(job)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(500, f"Could not build advocate pack: {e}") from e
            z = store.advocate_pack_zip_path(job)
        if z is None:
            raise HTTPException(404, "Advocate Opinion Pack is not available.")
        name = f"Advocate_Opinion_Pack_{job['doc']}_{job['year']}.zip"
        return FileResponse(z, media_type="application/zip", filename=name, headers=NO_STORE)

    @app.get("/api/jobs/{job_id}/advocate-report")
    def advocate_report_view(job_id: str):
        job = _job(job_id)
        p = store.advocate_html_path(job)
        if p is None:
            raise HTTPException(404, "The advocate opinion is not ready.")
        return FileResponse(p, media_type="text/html; charset=utf-8", headers={
            **NO_STORE, "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"})

    @app.get("/api/jobs/{job_id}/advocate-report/download")
    def advocate_report_download(job_id: str):
        job = _job(job_id)
        p = store.advocate_html_path(job)
        if p is None:
            raise HTTPException(404, "The advocate opinion is not ready.")
        name = f"Advocate_Opinion_{job['doc']}_{job['year']}.html"
        return FileResponse(p, media_type="text/html; charset=utf-8", filename=name, headers=NO_STORE)

    @app.post("/api/jobs/{job_id}/advocate-report")
    def advocate_report_generate(job_id: str):
        """Call LLM for advocate_opinion_v2 and write customer Advocate_Opinion.* (post-run)."""
        job = _job(job_id)
        if not store.report_path(job):
            raise HTTPException(409, "The Python report is not ready yet.")
        if not os.environ.get("AI_LEGAL_LLM_API_KEY", "").strip():
            raise HTTPException(
                501,
                "AI_LEGAL_LLM_API_KEY is not set. Prepare the advocate pack, call your LLM with "
                "00_SYSTEM_PROMPT.md + 01_INPUT.json, then: "
                "python scripts/advocate_opinion.py --run_dir <run> --from-json <model.json>",
            )
        try:
            pack_dir = store.ensure_advocate_pack(job)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"Could not build advocate pack: {e}") from e
        run_dir = Path(job["run_dir"])
        try:
            if str(REPO_ROOT) not in sys.path:
                sys.path.insert(0, str(REPO_ROOT))
            from engines.engine_d.call_llm_reasoned_report import call_llm_advocate_opinion
            from engines.engine_d.render_advocate_opinion import render_advocate_opinion_html
            from engines.engine_d.run_layout import organize_final_output
            system_prompt = (pack_dir / "00_SYSTEM_PROMPT.md").read_text(encoding="utf-8")
            review_input = json.loads((pack_dir / "01_INPUT.json").read_text(encoding="utf-8"))
            obj, _raw = call_llm_advocate_opinion(system_prompt=system_prompt, review_input=review_input)
            final = run_dir / "FINAL_OUTPUT"
            final.mkdir(parents=True, exist_ok=True)
            (final / "Advocate_Opinion.json").write_text(
                json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            target_doc = str((review_input.get("target") or {}).get("document_id") or "")
            sro = str((review_input.get("target") or {}).get("sro_name") or "")
            ref = f"PTSR/{(target_doc or 'OPINION').replace('/', '-')}"
            doc_line = ""
            if target_doc:
                parts = target_doc.split("/")
                doc_line = f"Document {parts[0]} of {parts[1]}" if len(parts) == 2 else target_doc
                if sro:
                    doc_line = f"{doc_line} · {sro}"
            html = render_advocate_opinion_html(obj, ref_no=ref, doc_line=doc_line)
            (final / "Advocate_Opinion.html").write_text(html, encoding="utf-8")
            organize_final_output(run_dir)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Advocate opinion LLM failed: {e}") from e
        return {"ok": True, "advocate_report_ready": True, "advocate_pack_ready": True}

    @app.post("/api/jobs/{job_id}/llm-report")
    def llm_report_generate(job_id: str):
        """Optional: call LLM API and write LLM_Reasoned_Report.* (post-run only)."""
        job = _job(job_id)
        if not store.report_path(job):
            raise HTTPException(409, "The Python report is not ready yet.")
        if not os.environ.get("AI_LEGAL_LLM_API_KEY", "").strip():
            raise HTTPException(
                501,
                "AI_LEGAL_LLM_API_KEY is not set. Download the LLM Review Pack and paste into your LLM, "
                "then use the CLI --from-json path, or set the key and retry.",
            )
        try:
            pack_dir = store.ensure_llm_pack(job)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"Could not build LLM pack: {e}") from e
        run_dir = Path(job["run_dir"])
        try:
            if str(REPO_ROOT) not in sys.path:
                sys.path.insert(0, str(REPO_ROOT))
            from engines.engine_d.call_llm_reasoned_report import call_llm_reasoned_report
            from engines.engine_d.render_llm_reasoned_report import render_llm_reasoned_report_html
            system_prompt = (pack_dir / "00_SYSTEM_PROMPT.md").read_text(encoding="utf-8")
            review_input = json.loads((pack_dir / "01_INPUT.json").read_text(encoding="utf-8"))
            obj, _raw = call_llm_reasoned_report(system_prompt=system_prompt, review_input=review_input)
            final = run_dir / "FINAL_OUTPUT"
            final.mkdir(parents=True, exist_ok=True)
            (final / "LLM_Reasoned_Report.json").write_text(
                json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            target_doc = (review_input.get("target") or {}).get("document_id") or f"{job['doc']}/{job['year']}"
            html = render_llm_reasoned_report_html(obj, run_label=run_dir.name, target_doc=str(target_doc))
            (final / "LLM_Reasoned_Report.html").write_text(html, encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"LLM reasoned report failed: {e}") from e
        return {"ok": True, "llm_report_ready": True, "llm_pack_ready": True}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers=NO_STORE)

    return app


def core_saved_match(name: str):
    from .jobs import SAVED_RUN_RE
    m = SAVED_RUN_RE.match(name)
    return (m.group(1), m.group(2), m.group(3).replace("_", " ")) if m else ("", "", name)


def main() -> None:
    import uvicorn
    port = int(os.environ.get("AI_LEGAL_WEBAPP_PORT", "8765"))
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
