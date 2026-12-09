"""Job storage and pipeline runner for the local web app.

One folder per case under ``<data_dir>/jobs/<id>/``. A live case starts
``run_scrutiny_pipeline.py`` as a child process on this computer; a saved case copies an existing run
folder and re-analyses it offline. Nothing here talks to a portal itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import ai_legal_app as core  # noqa: E402


def _ensure_engine_b_on_path() -> None:
    p = str(REPO_ROOT / "engines" / "engine_b")
    if p not in sys.path:
        sys.path.insert(0, p)

JOB_ID_RE = re.compile(r"^\d{8}_\d{6}_[0-9a-f]{6}$")
SAVED_RUN_RE = re.compile(r"^run_\d{8}_\d{6}_Doc_(\d+)_(\d{4})_(.+)$")
REPORT_REL = Path("FINAL_OUTPUT") / "Scrutiny_Report.html"
MANIFEST_REL = Path("FINAL_OUTPUT") / "Bundle_Manifest.json"
LLM_PACK_DIR_REL = Path("FINAL_OUTPUT") / "LLM_Review_Pack"
LLM_PACK_ZIP_REL = Path("FINAL_OUTPUT") / "LLM_Review_Pack.zip"
LLM_REPORT_HTML_REL = Path("FINAL_OUTPUT") / "LLM_Reasoned_Report.html"
LLM_REPORT_JSON_REL = Path("FINAL_OUTPUT") / "LLM_Reasoned_Report.json"
ADVOCATE_PACK_DIR_REL = Path("FINAL_OUTPUT") / "Advocate_Opinion_Pack"
ADVOCATE_PACK_ZIP_REL = Path("FINAL_OUTPUT") / "Advocate_Opinion_Pack.zip"
ADVOCATE_HTML_REL = Path("FINAL_OUTPUT") / "Advocate_Opinion.html"
ADVOCATE_JSON_REL = Path("FINAL_OUTPUT") / "Advocate_Opinion.json"

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_FILES = 10
ALLOWED_UPLOAD_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}

LIVE_STAGES = [
    "Confirm your property",
    "Ownership chain",
    "Plan record periods",
    "Collect records",
    "Your report",
]
SAVED_STAGES = ["Preparing your report"]
LAST_LIVE_STAGE = len(LIVE_STAGES) - 1

_STEP_RE = re.compile(r"\[STEP (\d)/3\]")
# Only used when a pipeline writes no progress events (an older pipeline, or a test double):
# the old three printed steps map onto the five customer steps.
_LEGACY_STEP_TO_STAGE = {1: 0, 2: 2, 3: 4}

PROGRESS_FILE = "progress.jsonl"
MAX_NOTES = 6


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def friendly_error(log_text: str, exit_code: Optional[int]) -> str:
    t = log_text or ""
    if "PORTAL_DAILY_LIMIT" in t:
        return ("The government portal's daily request limit has been reached. "
                "Nothing was lost. Please try again tomorrow.")
    if "CAPTCHA_UNSOLVED" in t:
        return "The security code was not entered or was not accepted. Please start again and type it carefully."
    if "Root target deed could not be fetched" in t or "Failed to fetch root deed" in t:
        return ("We could not fetch this document. Please check the document number, year and "
                "registration office, then try again.")
    if exit_code == 4 or "CUSTOMER_NOT_CONFIRMED" in t:
        return ("Stopped. The property details were not confirmed, so nothing further was fetched "
                "from the government portal. You can start again with the correct details.")
    if exit_code == 3:
        return "The offline analysis tried to use the network and was stopped for safety."
    return "Something went wrong while preparing this report. Please try again."


def guess_document_kind(text: str, is_pdf: bool = True) -> str:
    """A label for the customer's own reference only. Never used as evidence."""
    t = (text or "").lower()
    if not t.strip():
        return "Scanned document or photo" if not is_pdf else "Scanned PDF (no readable text)"
    rules = [
        ("encumbrance", "Encumbrance certificate (EC)"),
        ("வில்லங்க", "Encumbrance certificate (EC)"),
        ("town survey land register", "Town survey register (TSLR)"),
        ("tslr", "Town survey register (TSLR)"),
        ("chitta", "Chitta"),
        ("பட்டா", "Patta"),
        ("patta", "Patta"),
        ("a-register", "A-Register"),
        ("a register", "A-Register"),
        ("sale deed", "Registered document"),
        ("settlement deed", "Registered document"),
        ("sub registrar", "Registered document"),
        ("பதிவு", "Registered document"),
    ]
    for key, label in rules:
        if key in t:
            return label
    return "Document (type not recognised)"


REVENUE_INPUT_DIR = "revenue_inputs"
_DEED_MARKERS = ("sale deed", "settlement deed", "sub registrar", "sub-registrar", "encumbrance", "வில்லங்க", "பதிவு")


def revenue_hint(text: str) -> str:
    """Engine R record type for an uploaded file that clearly is a revenue record, else ''."""
    t = (text or "").lower()
    if not t.strip() or any(m in t for m in _DEED_MARKERS):
        return ""
    if "town survey land register" in t:
        return "TSLR_EXTRACT"
    if "a-register" in t or "a register" in t:
        return "A_REGISTER"
    if "chitta" in t or "patta" in t or "பட்டா" in t or "சிட்டா" in t:
        return "PATTA_CHITTA"
    return ""


def _sniff_ext(head: bytes) -> Optional[str]:
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    return None


def safe_filename(name: str) -> str:
    base = os.path.basename(name or "").replace("\x00", "")
    base = re.sub(r"[^\w.\- ()]", "_", base, flags=re.UNICODE).strip(" .")
    return base[:120] or "upload"


def _pdf_text_sample(path: Path) -> str:
    try:
        import pdfplumber
        out = []
        with pdfplumber.open(str(path)) as pdf:
            for page in pdf.pages[:2]:
                out.append(page.extract_text() or "")
        return "\n".join(out)
    except Exception:
        return ""


class JobStore:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def dir(self, job_id: str) -> Path:
        if not JOB_ID_RE.match(job_id or ""):
            raise KeyError(job_id)
        return self.root / job_id

    def new_id(self) -> str:
        return datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]

    def create(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        job_id = self.new_id()
        d = self.root / job_id
        (d / "uploads").mkdir(parents=True)
        (d / "relay").mkdir()
        job = {
            "id": job_id, "status": "queued", "stage_index": 0, "message": "Queued",
            "created": _now(), "started": None, "finished": None, "exit_code": None,
            "run_dir": "", "error": "", "uploads": [], "bundle_complete": None,
        }
        job.update(fields)
        self.save(job)
        return job

    def save(self, job: Dict[str, Any]) -> None:
        with self._lock:
            d = self.root / job["id"]
            tmp = d / "job.json.tmp"
            tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
            dst = d / "job.json"
            for attempt in range(5):
                try:
                    os.replace(tmp, dst)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02 * (attempt + 1))

    def load(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            p = self.dir(job_id) / "job.json"
            if not p.is_file():
                raise KeyError(job_id)
            return json.loads(p.read_text(encoding="utf-8"))

    def update(self, job_id: str, **changes: Any) -> Dict[str, Any]:
        with self._lock:
            job = self.load(job_id)
            job.update(changes)
            self.save(job)
            return job

    def list(self, limit: int = 20) -> List[Dict[str, Any]]:
        jobs = []
        for p in sorted(self.root.iterdir(), reverse=True):
            if p.is_dir() and JOB_ID_RE.match(p.name) and (p / "job.json").is_file():
                try:
                    jobs.append(self.load(p.name))
                except Exception:
                    continue
            if len(jobs) >= limit:
                break
        return jobs

    def delete(self, job_id: str) -> None:
        d = self.dir(job_id)
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    def report_path(self, job: Dict[str, Any]) -> Optional[Path]:
        run_dir = job.get("run_dir") or ""
        if not run_dir:
            return None
        p = Path(run_dir) / REPORT_REL
        return p if p.is_file() else None

    def _run_path(self, job: Dict[str, Any], rel: Path) -> Optional[Path]:
        run_dir = job.get("run_dir") or ""
        if not run_dir:
            return None
        p = Path(run_dir) / rel
        return p if p.exists() else None

    def llm_pack_dir(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, LLM_PACK_DIR_REL)
        return p if p and p.is_dir() else None

    def llm_pack_zip_path(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, LLM_PACK_ZIP_REL)
        return p if p and p.is_file() else None

    def llm_report_html_path(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, LLM_REPORT_HTML_REL)
        return p if p and p.is_file() else None

    def llm_report_json_path(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, LLM_REPORT_JSON_REL)
        return p if p and p.is_file() else None

    def advocate_pack_zip_path(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, ADVOCATE_PACK_ZIP_REL)
        return p if p and p.is_file() else None

    def advocate_html_path(self, job: Dict[str, Any]) -> Optional[Path]:
        p = self._run_path(job, ADVOCATE_HTML_REL)
        if p and p.is_file():
            return p
        # Prefer customer/ subfolder when organized
        alt = self._run_path(job, Path("FINAL_OUTPUT") / "customer" / "Advocate_Opinion.html")
        return alt if alt and alt.is_file() else None

    def ensure_advocate_pack(self, job: Dict[str, Any]) -> Path:
        run_dir = job.get("run_dir") or ""
        if not run_dir or not Path(run_dir).is_dir():
            raise FileNotFoundError("This case has no completed run folder.")
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from engines.engine_d.build_advocate_opinion_pack import (
            build_advocate_opinion_pack,
            ADVOCATE_PACK_DIR_NAME,
        )
        import zipfile
        pack_dir = build_advocate_opinion_pack(Path(run_dir))
        zip_path = Path(run_dir) / ADVOCATE_PACK_ZIP_REL
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(pack_dir.rglob("*")):
                if p.is_file():
                    zf.write(p, arcname=str(Path(ADVOCATE_PACK_DIR_NAME) / p.relative_to(pack_dir)))
        return pack_dir

    def ensure_llm_pack(self, job: Dict[str, Any]) -> Path:
        """Build/refresh LLM Review Pack + zip under the job run FINAL_OUTPUT (post-run only)."""
        run_dir = job.get("run_dir") or ""
        if not run_dir or not Path(run_dir).is_dir():
            raise FileNotFoundError("This case has no completed run folder.")
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from engines.engine_d.build_llm_review_pack import build_llm_review_pack, PACK_DIR_NAME
        pack_dir = build_llm_review_pack(Path(run_dir))
        zip_path = Path(run_dir) / LLM_PACK_ZIP_REL
        if zip_path.exists():
            zip_path.unlink()
        import zipfile
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(pack_dir.rglob("*")):
                if p.is_file():
                    zf.write(p, arcname=str(Path(PACK_DIR_NAME) / p.relative_to(pack_dir)))
        return pack_dir

    def captcha_pending(self, job_id: str) -> bool:
        return (self.dir(job_id) / "relay" / "captcha_request.png").is_file()

    def captcha_id(self, job_id: str) -> str:
        try:
            meta = json.loads((self.dir(job_id) / "relay" / "captcha_request.json").read_text(encoding="utf-8"))
            return str(meta.get("id") or "")
        except (OSError, ValueError):
            return ""

    def _relay_json(self, job_id: str, name: str) -> Dict[str, Any]:
        try:
            data = json.loads((self.dir(job_id) / "relay" / name).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, KeyError):
            return {}

    def confirm_request(self, job_id: str) -> Dict[str, Any]:
        """The pending 'is this your property?' question (id and card), or {}."""
        return self._relay_json(job_id, "confirm_request.json")

    def progress_view(self, job_id: str) -> Dict[str, Any]:
        """Fold the pipeline's progress events into what the page shows: step, card, owner timeline, periods."""
        path = self.dir(job_id) / PROGRESS_FILE
        step: Optional[int] = None
        step_message = ""
        card: Optional[Dict[str, Any]] = None
        chain: Dict[str, Dict[str, Any]] = {}
        periods: List[Dict[str, Any]] = []
        notes: List[str] = []
        stopped = ""
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("kind")
            if kind == "step":
                step = int(ev.get("step") or 1) - 1
                step_message = str(ev.get("message") or "")
            elif kind == "note":
                notes.append(str(ev.get("message") or ""))
            elif kind == "card" and isinstance(ev.get("card"), dict):
                card = ev["card"]
            elif kind == "chain_item":
                key = str(ev.get("doc_id") or "")
                if key:
                    row = chain.setdefault(key, {"doc_id": key})
                    row.update({k: v for k, v in ev.items() if k not in ("seq", "t", "kind")})
            elif kind == "periods" and isinstance(ev.get("periods"), list):
                periods = [dict(p) for p in ev["periods"] if isinstance(p, dict)]
            elif kind == "period_status":
                match = [p for p in periods
                         if p.get("date_start") == ev.get("date_start") and p.get("date_end") == ev.get("date_end")]
                if match:
                    match[0].update({k: v for k, v in ev.items() if k in ("status", "fetched", "count")})
                else:
                    periods.append({k: v for k, v in ev.items() if k not in ("seq", "t", "kind")})
            elif kind == "stopped":
                stopped = str(ev.get("message") or "Stopped.")
        return {
            "step": step, "step_message": step_message, "card": card,
            "chain": list(chain.values()), "periods": periods,
            "notes": notes[-MAX_NOTES:], "stopped": stopped,
        }

    def public(self, job: Dict[str, Any]) -> Dict[str, Any]:
        status = job["status"]
        live = job.get("kind") != "saved"
        confirm = self.confirm_request(job["id"]) if (status == "running" and live) else {}
        if status == "running" and confirm.get("id"):
            status = "waiting_confirm"
        elif status == "running" and self.captcha_pending(job["id"]):
            status = "waiting_captcha"
        stages = LIVE_STAGES if live else SAVED_STAGES
        progress = self.progress_view(job["id"]) if live else {}
        stage_index = job.get("stage_index", 0)
        if progress.get("step") is not None and status in ("running", "waiting_captcha", "waiting_confirm"):
            stage_index = max(0, min(int(progress["step"]), LAST_LIVE_STAGE))
        captcha: Dict[str, Any] = {}
        if status == "waiting_captcha":
            meta = self._relay_json(job["id"], "captcha_request.json")
            captcha = {"purpose": str(meta.get("purpose") or ""), "item": str(meta.get("item") or "")}
        if confirm.get("card") and not progress.get("card"):
            progress["card"] = confirm["card"]
        return {
            "id": job["id"], "kind": job.get("kind"), "doc": job.get("doc"), "year": job.get("year"),
            "sro_name": job.get("sro_name"), "status": status, "stages": stages,
            "stage_index": stage_index, "message": job.get("message", ""),
            "error": job.get("error", ""), "created": job.get("created"), "finished": job.get("finished"),
            "report_ready": bool(self.report_path(job)),
            "llm_pack_ready": bool(self.llm_pack_zip_path(job) or self.llm_pack_dir(job)),
            "llm_report_ready": bool(self.llm_report_html_path(job)),
            "advocate_pack_ready": bool(self.advocate_pack_zip_path(job)),
            "advocate_report_ready": bool(self.advocate_html_path(job)),
            "bundle_complete": job.get("bundle_complete"),
            "uploads": job.get("uploads", []),
            "captcha_id": self.captcha_id(job["id"]) if status == "waiting_captcha" else "",
            "captcha": captcha,
            "confirm_id": str(confirm.get("id") or "") if status == "waiting_confirm" else "",
            "confirm_captcha": bool(confirm.get("captcha")) if status == "waiting_confirm" else False,
            "progress": progress,
        }

    def add_uploads(self, job_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """items: [{'filename': str, 'data': bytes}]. Returns stored metadata. Raises ValueError."""
        if len(items) > MAX_UPLOAD_FILES:
            raise ValueError(f"Please upload at most {MAX_UPLOAD_FILES} files.")
        stored = []
        up_dir = self.dir(job_id) / "uploads"
        for i, it in enumerate(items, 1):
            data = it["data"]
            if len(data) > MAX_UPLOAD_BYTES:
                raise ValueError(f"'{safe_filename(it['filename'])}' is larger than 25 MB.")
            ext = _sniff_ext(data[:16])
            declared = Path(it["filename"]).suffix.lower()
            if ext is None or declared not in ALLOWED_UPLOAD_EXT:
                raise ValueError(f"'{safe_filename(it['filename'])}' is not a PDF, JPG, PNG or TIFF file.")
            name = f"{i:02d}_{safe_filename(it['filename'])}"
            path = up_dir / name
            path.write_bytes(data)
            text = _pdf_text_sample(path) if ext == ".pdf" else ""
            hint = revenue_hint(text) if ext == ".pdf" else ""
            if hint:
                rev_dir = self.dir(job_id) / REVENUE_INPUT_DIR
                rev_dir.mkdir(exist_ok=True)
                (rev_dir / f"{hint}__{name}").write_bytes(data)
            stored.append({
                "name": safe_filename(it["filename"]), "stored_as": name, "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "looks_like": guess_document_kind(text, is_pdf=(ext == ".pdf")),
                "revenue_hint": hint,
                "used_in_report": bool(hint),
            })
        job = self.load(job_id)
        job["uploads"] = stored
        self.save(job)
        return stored


class JobRunner:
    def __init__(self, store: JobStore, saved_run_dirs: Optional[List[Path]] = None, python_exe: Optional[str] = None,
                 pipeline_root: Optional[Path] = None):
        self.store = store
        self.pipeline_root = Path(pipeline_root or REPO_ROOT)
        self.saved_run_dirs = [Path(p) for p in (saved_run_dirs or [])]
        self.python_exe = python_exe
        self._procs: Dict[str, subprocess.Popen] = {}
        self._lock = threading.Lock()
        self.recover()

    def recover(self) -> None:
        for job in self.store.list(limit=500):
            if job["status"] in ("queued", "running"):
                self.store.update(job["id"], status="failed", finished=_now(),
                                  error="This case was interrupted when the app closed. Please start it again.")

    def busy(self) -> bool:
        with self._lock:
            return any(p.poll() is None for p in self._procs.values())

    def saved_runs(self) -> List[Dict[str, str]]:
        out = []
        for base in self.saved_run_dirs:
            if not base.is_dir():
                continue
            for p in base.iterdir():
                m = SAVED_RUN_RE.match(p.name)
                if p.is_dir() and m and (p / "01_portal_summary.json").is_file():
                    out.append({
                        "name": p.name, "doc": m.group(1), "year": m.group(2),
                        "sro_name": m.group(3).replace("_", " "), "path": str(p),
                        "mtime": p.stat().st_mtime,
                    })
        out.sort(key=lambda r: r["mtime"], reverse=True)
        for r in out:
            r.pop("mtime")
        return out

    def resolve_saved(self, name: str) -> Optional[Path]:
        for r in self.saved_runs():
            if r["name"] == name:
                return Path(r["path"])
        return None

    def _env(self, job_dir: Path) -> Dict[str, str]:
        env = dict(os.environ)
        env.update({
            "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
            "AI_LEGAL_CAPTCHA_MODE": "manual",
            "AI_LEGAL_CAPTCHA_RELAY_DIR": str(job_dir / "relay"),
            "AI_LEGAL_PROGRESS_FILE": str(job_dir / PROGRESS_FILE),
            "AI_LEGAL_REVENUE_INPUT_DIR": str(job_dir / REVENUE_INPUT_DIR),
        })
        return env

    def start(self, job: Dict[str, Any], cmd: List[str]) -> None:
        t = threading.Thread(target=self._run, args=(job["id"], cmd), daemon=True)
        t.start()

    def live_command(self, job: Dict[str, Any], max_searches: int) -> List[str]:
        errors, spec = core.validate_inputs(job["doc"], job["year"], job["sro_id"] or job["sro_name"], max_searches=max_searches)
        if spec is None:
            raise ValueError(" ".join(errors))
        job_dir = self.store.dir(job["id"])
        cmd = core.build_command(spec, python_exe=self.python_exe, repo_root=self.pipeline_root)
        cmd += ["--output_dir", str(job_dir / "run")]
        return cmd

    def saved_command(self, job: Dict[str, Any], copied_run: Path) -> List[str]:
        return [core.pipeline_python(self.python_exe), "-u", str(self.pipeline_root / core.PIPELINE_SCRIPT),
                "--analyze-only", "--resume_run", str(copied_run), "--no_browser"]

    def _run(self, job_id: str, cmd: List[str]) -> None:
        store = self.store
        job_dir = store.dir(job_id)
        log_path = job_dir / "pipeline.log"
        store.update(job_id, status="running", started=_now(), message="Starting")
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        buf: List[str] = []
        code: Optional[int] = None
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(self.pipeline_root), env=self._env(job_dir), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                bufsize=1, creationflags=flags,
            )
            with self._lock:
                self._procs[job_id] = proc
            with open(log_path, "w", encoding="utf-8") as lf:
                for line in proc.stdout:  # type: ignore[union-attr]
                    lf.write(line)
                    lf.flush()
                    buf.append(line)
                    if len(buf) > 4000:
                        del buf[:2000]
                    self._on_line(job_id, line)
            code = proc.wait()
        except Exception as e:  # noqa: BLE001
            buf.append(f"[runner] {type(e).__name__}: {e}")
        finally:
            with self._lock:
                self._procs.pop(job_id, None)
        self._finish(job_id, code, "".join(buf))

    def _on_line(self, job_id: str, line: str) -> None:
        m = _STEP_RE.search(line)
        if m:
            idx = _LEGACY_STEP_TO_STAGE.get(int(m.group(1)), 0)
            job = self.store.load(job_id)
            has_events = (self.store.dir(job_id) / PROGRESS_FILE).is_file()
            if job.get("kind") != "saved" and not has_events and idx != job.get("stage_index"):
                self.store.update(job_id, stage_index=idx, message=LIVE_STAGES[idx])
        found = core.SANDBOX_RE.findall(line)
        if found:
            self.store.update(job_id, run_dir=found[-1].strip().strip('"'))

    def _finish(self, job_id: str, code: Optional[int], log_text: str) -> None:
        job = self.store.load(job_id)
        if job["status"] == "cancelled":
            return
        if job.get("kind") == "saved" and not job.get("run_dir"):
            job["run_dir"] = job.get("copied_run", "")
        run_dir = job.get("run_dir") or ""
        report = Path(run_dir) / REPORT_REL if run_dir else None
        complete = None
        if run_dir and (Path(run_dir) / MANIFEST_REL).is_file():
            try:
                complete = bool(json.loads((Path(run_dir) / MANIFEST_REL).read_text(encoding="utf-8")).get("complete"))
            except Exception:
                complete = None
        ok = bool(report and report.is_file()) and code in (0, 1)
        stopped = not ok and code == 4
        self.store.update(
            job_id, run_dir=run_dir, exit_code=code, finished=_now(), bundle_complete=complete,
            stage_index=(len(SAVED_STAGES if job.get("kind") == "saved" else LIVE_STAGES) - 1) if ok else job.get("stage_index", 0),
            status="done" if ok else ("stopped" if stopped else "failed"),
            message="Your report is ready" if ok else ("Stopped" if stopped else "Could not complete"),
            error="" if ok else friendly_error(log_text, code),
        )

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            proc = self._procs.get(job_id)
        if not proc or proc.poll() is not None:
            return False
        self.store.update(job_id, status="cancelled", finished=_now(), message="Cancelled", error="")
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.terminate()
        return True

    def log_tail(self, job_id: str, lines: int = 80) -> str:
        p = self.store.dir(job_id) / "pipeline.log"
        if not p.is_file():
            return ""
        try:
            return "".join(p.read_text(encoding="utf-8", errors="replace").splitlines(True)[-lines:])
        except OSError:
            return ""

    def submit_captcha(self, job_id: str, code: str, request_id: str = "") -> str:
        """Returns 'ok', 'invalid' (not a usable code / nothing pending) or 'stale' (the image changed)."""
        _ensure_engine_b_on_path()
        from ec_captcha import sanitize_captcha_text  # noqa: WPS433
        relay = self.store.dir(job_id) / "relay"
        meta = relay / "captcha_request.json"
        clean = sanitize_captcha_text(code)
        if not clean or not meta.is_file():
            return "invalid"
        try:
            req = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "invalid"
        if request_id and request_id != req.get("id"):
            return "stale"
        tmp = relay / "captcha_answer.json.tmp"
        tmp.write_text(json.dumps({"id": req["id"], "code": clean}), encoding="utf-8")
        os.replace(tmp, relay / "captcha_answer.json")
        return "ok"

    def submit_confirmation(self, job_id: str, answer: str, request_id: str = "", code: str = "") -> str:
        """Record the customer's yes/no (and the security code typed on the card, if any).

        Returns 'ok', 'invalid' or 'stale'. A blank code is allowed: the code is then asked later if needed."""
        answer = (answer or "").strip().lower()
        if answer not in ("yes", "no"):
            return "invalid"
        req = self.store.confirm_request(job_id)
        if not req.get("id"):
            return "invalid"
        if request_id and request_id != req["id"]:
            return "stale"
        clean = ""
        if answer == "yes" and req.get("captcha") and (code or "").strip():
            _ensure_engine_b_on_path()
            from ec_captcha import sanitize_captcha_text  # noqa: WPS433
            clean = sanitize_captcha_text(code)
            if not clean:
                return "invalid_code"
        relay = self.store.dir(job_id) / "relay"
        tmp = relay / "confirm_answer.json.tmp"
        tmp.write_text(json.dumps({"id": req["id"], "answer": answer, "code": clean}), encoding="utf-8")
        os.replace(tmp, relay / "confirm_answer.json")
        return "ok"

    def prepare_saved(self, job: Dict[str, Any], src: Path) -> Path:
        dest = self.store.dir(job["id"]) / "run" / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest)
        self.store.update(job["id"], copied_run=str(dest), run_dir=str(dest))
        return dest
