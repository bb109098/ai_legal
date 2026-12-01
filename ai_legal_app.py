#!/usr/bin/env python3
"""Desktop launcher for the TNREGINET title-scrutiny pipeline.

The window itself makes no portal calls. It only validates inputs and starts
`run_scrutiny_pipeline.py` with the same CLI flags a user would type.

When the pipeline opens a new portal session it first tries OCR on the official
TNREGINET captcha (up to 5 fresh images). If that does not succeed, it shows the
image in a local prompt (a Tk dialog on the desktop, or a CLI prompt). Type the
code and press OK. Cookies stay in that local process and are not written to the
log. Set AI_LEGAL_CAPTCHA_MODE=manual to skip OCR, or ocr to skip the prompt.
Each Phase-2 window needs a fresh session and a new code.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent
PIPELINE_SCRIPT = "run_scrutiny_pipeline.py"
DEFAULT_MAX_SEARCHES = 30
OUTPUT_SUBDIR = "output"
FINAL_OUTPUT_NAME = "FINAL_OUTPUT"
SRO_MASTER_CANDIDATES = (
    REPO_ROOT / "data" / "tnreginet_official_sro_master.json",
    REPO_ROOT / "tnreginet_official_sro_master.json",
)
DOC_RE = re.compile(r"^\d{1,7}$")
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
SANDBOX_RE = re.compile(r"Run Sandbox\s*:\s*(.+)$", re.I | re.M)


def portal_budget_line(root: Optional[Path] = None) -> str:
    """Hits used today vs the 100-request device ledger. Safe if the ledger is missing."""
    root = Path(root) if root else REPO_ROOT
    try:
        bdir = str(root / "engines" / "engine_b")
        if bdir not in sys.path:
            sys.path.insert(0, bdir)
        from ec_request_ledger import RequestLedger, default_ledger_path
        return RequestLedger(default_ledger_path(str(root / OUTPUT_SUBDIR))).status_line()
    except Exception:
        return "Portal hits today: ledger unavailable"


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested, no GUI / no portal)
# ---------------------------------------------------------------------------

@dataclass
class SroEntry:
    name: str
    sro_id: str
    district: str = ""
    district_id: str = ""
    zone_id: str = ""

    @property
    def label(self) -> str:
        if self.district:
            return f"{self.name}  —  {self.district}"
        return self.name


@dataclass
class RunSpec:
    doc: str
    year: str
    sro_name: str
    sro_id: str
    plot: str = ""
    max_searches: int = DEFAULT_MAX_SEARCHES
    resume_run: str = ""
    no_browser: bool = True
    repo_root: str = ""
    fetch_mode: str = "auto"


def load_sro_directory(root: Optional[Path] = None) -> List[SroEntry]:
    """Load official SROs from the TNREGINET master JSON (fallback: sro_registry_data)."""
    root = Path(root) if root else REPO_ROOT
    paths = [
        root / "data" / "tnreginet_official_sro_master.json",
        root / "tnreginet_official_sro_master.json",
    ]
    for path in paths:
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            entries: List[SroEntry] = []
            if isinstance(raw, dict):
                for district, sros in raw.items():
                    for s in sros or []:
                        name = str(s.get("name") or "").strip()
                        sro_id = str(s.get("id") or "").strip()
                        if name and sro_id:
                            entries.append(SroEntry(
                                name=name,
                                sro_id=sro_id,
                                district=str(district),
                                district_id=str(s.get("district_id") or ""),
                                zone_id=str(s.get("zone_id") or ""),
                            ))
            if entries:
                entries.sort(key=lambda e: (e.district.lower(), e.name.lower()))
                return entries
    # Fallback to the Python registry if the JSON is missing
    try:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        import sro_registry_data as srd  # noqa: WPS433
        entries = []
        for district, sros in (getattr(srd, "DISTRICT_SRO_DIRECTORY", {}) or {}).items():
            for s in sros or []:
                name = str(s.get("name") or "").strip()
                sro_id = str(s.get("id") or "").strip()
                if name and sro_id:
                    entries.append(SroEntry(name=name, sro_id=sro_id, district=str(district),
                                            district_id=str(s.get("district_id") or ""),
                                            zone_id=str(s.get("zone_id") or "")))
        entries.sort(key=lambda e: (e.district.lower(), e.name.lower()))
        return entries
    except Exception:
        return []


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().casefold()


def find_sros(query: str, directory: Optional[Sequence[SroEntry]] = None) -> List[SroEntry]:
    """Filter SROs by name, id, district, or 'Name — District' label."""
    directory = list(directory) if directory is not None else load_sro_directory()
    q = _norm(query)
    if not q:
        return list(directory)
    exact = [e for e in directory if _norm(e.name) == q or _norm(e.label) == q or _norm(e.sro_id) == q]
    if exact:
        return exact
    starts = [e for e in directory if _norm(e.name).startswith(q) or _norm(e.label).startswith(q)]
    if len(starts) == 1:
        return starts
    contains = [
        e for e in directory
        if q in _norm(e.name) or q in _norm(e.label) or q in _norm(e.sro_id) or q in _norm(e.district)
    ]
    return starts or contains


def resolve_sro(query: str, directory: Optional[Sequence[SroEntry]] = None) -> Optional[SroEntry]:
    hits = find_sros(query, directory)
    if len(hits) == 1:
        return hits[0]
    # Unique exact name even if other substring hits exist
    q = _norm(query)
    exact = [e for e in (directory or load_sro_directory()) if _norm(e.name) == q]
    if len(exact) == 1:
        return exact[0]
    return None


def list_run_folders(output_dir: Optional[Path] = None, root: Optional[Path] = None) -> List[Path]:
    """Existing run folders under output/, newest first."""
    root = Path(root) if root else REPO_ROOT
    output_dir = Path(output_dir) if output_dir else (root / OUTPUT_SUBDIR)
    if not output_dir.is_dir():
        return []
    folders = [p for p in output_dir.iterdir() if p.is_dir() and p.name.startswith("run_")]
    folders.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return folders


def validate_inputs(
    doc: str,
    year: str,
    sro: str,
    plot: str = "",
    max_searches: Any = DEFAULT_MAX_SEARCHES,
    resume_run: str = "",
    directory: Optional[Sequence[SroEntry]] = None,
    fetch_mode: str = "auto",
) -> Tuple[List[str], Optional[RunSpec]]:
    """Return (errors, spec). spec is None when validation fails."""
    errors: List[str] = []
    doc = (doc or "").strip()
    year = (year or "").strip()
    sro = (sro or "").strip()
    plot = (plot or "").strip()
    resume_run = (resume_run or "").strip().strip('"')

    if not DOC_RE.match(doc):
        errors.append("Document number must be digits only (e.g. 8396).")
    if not YEAR_RE.match(year):
        errors.append("Year must be a 4-digit year between 1900 and 2099 (e.g. 2022).")

    entry = resolve_sro(sro, directory) if sro else None
    if not sro:
        errors.append("Choose an SRO from the list (or type a name to search).")
    elif entry is None:
        errors.append(f"SRO '{sro}' was not found in the official SRO master. Pick one from the list.")

    ms = max_searches
    if ms is None or str(ms).strip() == "":
        ms = DEFAULT_MAX_SEARCHES
    try:
        ms_int = int(str(ms).strip())
        if ms_int < 1:
            raise ValueError
    except ValueError:
        errors.append("Max EC searches must be a whole number of 1 or more (default 30).")
        ms_int = DEFAULT_MAX_SEARCHES

    mode = (fetch_mode or "auto").strip().lower()
    if mode not in ("direct", "browser", "auto"):
        errors.append("Fetch mode must be direct, browser, or auto.")
        mode = "auto"

    if resume_run and not Path(resume_run).is_dir():
        errors.append(f"Resume folder does not exist: {resume_run}")

    if errors:
        return errors, None
    assert entry is not None
    return [], RunSpec(
        doc=doc,
        year=year,
        sro_name=entry.name,
        sro_id=entry.sro_id,
        plot=plot,
        max_searches=ms_int,
        resume_run=str(Path(resume_run).resolve()) if resume_run else "",
        no_browser=True,
        repo_root=str(REPO_ROOT),
        fetch_mode=mode,
    )


def pipeline_python(executable: Optional[str] = None) -> str:
    """Prefer python.exe over pythonw.exe so the child process can stream stdout."""
    exe = executable or sys.executable
    base, name = os.path.split(exe)
    if name.lower() == "pythonw.exe":
        cand = os.path.join(base, "python.exe")
        if os.path.isfile(cand):
            return cand
    return exe


def build_command(spec: RunSpec, python_exe: Optional[str] = None, repo_root: Optional[Path] = None) -> List[str]:
    """Build the exact argv for run_scrutiny_pipeline.py. No process is started."""
    root = Path(repo_root or spec.repo_root or REPO_ROOT)
    script = root / PIPELINE_SCRIPT
    cmd = [
        pipeline_python(python_exe),
        "-u",
        str(script),
        "--doc", spec.doc,
        "--year", spec.year,
        "--sro", spec.sro_name,
        "--sro_id", spec.sro_id,
        "--ec-max-searches", str(spec.max_searches),
    ]
    if spec.plot:
        cmd.extend(["--plot", spec.plot])
    if spec.resume_run:
        cmd.extend(["--resume_run", spec.resume_run])
    if spec.no_browser:
        cmd.append("--no_browser")
    if spec.fetch_mode and spec.fetch_mode != "auto":
        cmd.extend(["--fetch-mode", spec.fetch_mode])
    elif spec.fetch_mode:
        cmd.extend(["--fetch-mode", "auto"])
    return cmd


def detect_run_folder_from_log(text: str, resume_run: str = "") -> str:
    """Pick the run folder out of pipeline stdout ('Run Sandbox : ...')."""
    if resume_run and Path(resume_run).is_dir():
        # Prefer an explicit resume path; the log still confirms it.
        pass
    matches = SANDBOX_RE.findall(text or "")
    if matches:
        return matches[-1].strip().strip('"')
    return (resume_run or "").strip()


def folder_to_open(run_dir: str) -> str:
    """FINAL_OUTPUT if it exists, otherwise the run folder itself."""
    if not run_dir:
        return ""
    final = os.path.join(run_dir, FINAL_OUTPUT_NAME)
    if os.path.isdir(final):
        return final
    return run_dir


def open_in_explorer(path: str) -> None:
    if not path:
        return
    path = os.path.abspath(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 — user-facing folder open
    elif sys.platform == "darwin":
        os.system(f'open "{path}"')  # noqa: S605
    else:
        os.system(f'xdg-open "{path}"')  # noqa: S605


# ---------------------------------------------------------------------------
# GUI (imported only when the window is opened — tests stay tkinter-free)
# ---------------------------------------------------------------------------

def _build_window() -> "AiLegalApp":
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class AiLegalApp:
        def __init__(self, root: "tk.Tk"):
            self.root = root
            self.root.title("Ai_legal — Title Scrutiny")
            self.root.minsize(760, 560)
            self.root.geometry("860x680")
            self.sros = load_sro_directory()
            self.proc = None
            self.reader_thread = None
            self.run_dir = ""
            self._log_lines: List[str] = []
            self._build()

        def _build(self) -> None:
            import tkinter as tk
            from tkinter import ttk

            pad = {"padx": 8, "pady": 4}
            frm = ttk.Frame(self.root, padding=10)
            frm.pack(fill="both", expand=True)

            ttk.Label(frm, text="Enter a registered document and run the existing pipeline. This window does not call the portal itself. When a session starts, type the official TNREGINET captcha in the prompt that appears — the code stays on this computer and is not logged.",
                      wraplength=800).grid(row=0, column=0, columnspan=4, sticky="w", **pad)

            ttk.Label(frm, text="Doc No").grid(row=1, column=0, sticky="e", **pad)
            self.doc_var = tk.StringVar()
            ttk.Entry(frm, textvariable=self.doc_var, width=16).grid(row=1, column=1, sticky="w", **pad)

            ttk.Label(frm, text="Year").grid(row=1, column=2, sticky="e", **pad)
            self.year_var = tk.StringVar()
            ttk.Entry(frm, textvariable=self.year_var, width=10).grid(row=1, column=3, sticky="w", **pad)

            ttk.Label(frm, text="SRO").grid(row=2, column=0, sticky="e", **pad)
            self.sro_var = tk.StringVar()
            self.sro_combo = ttk.Combobox(frm, textvariable=self.sro_var, width=52, values=self._sro_labels())
            self.sro_combo.grid(row=2, column=1, columnspan=3, sticky="we", **pad)
            self.sro_combo.bind("<<ComboboxSelected>>", self._on_sro_chosen)
            self.sro_combo.bind("<KeyRelease>", self._on_sro_typed)
            self.sro_combo.bind("<FocusOut>", self._on_sro_chosen)

            ttk.Label(frm, text="SRO ID").grid(row=3, column=0, sticky="e", **pad)
            self.sro_id_var = tk.StringVar()
            self.sro_id_entry = ttk.Entry(frm, textvariable=self.sro_id_var, width=18, state="readonly")
            self.sro_id_entry.grid(row=3, column=1, sticky="w", **pad)
            ttk.Label(frm, text="(filled from the official SRO list)").grid(row=3, column=2, columnspan=2, sticky="w", **pad)

            ttk.Label(frm, text="Plot / Flat").grid(row=4, column=0, sticky="e", **pad)
            self.plot_var = tk.StringVar()
            ttk.Entry(frm, textvariable=self.plot_var, width=16).grid(row=4, column=1, sticky="w", **pad)
            ttk.Label(frm, text="optional — leave blank to harvest from the deed").grid(row=4, column=2, columnspan=2, sticky="w", **pad)

            ttk.Label(frm, text="Max EC searches").grid(row=5, column=0, sticky="e", **pad)
            self.max_var = tk.StringVar(value=str(DEFAULT_MAX_SEARCHES))
            ttk.Entry(frm, textvariable=self.max_var, width=10).grid(row=5, column=1, sticky="w", **pad)
            ttk.Label(frm, text="Fetch mode").grid(row=5, column=2, sticky="e", **pad)
            self.fetch_var = tk.StringVar(value="auto")
            self.fetch_combo = ttk.Combobox(frm, textvariable=self.fetch_var, width=12, state="readonly",
                                            values=("auto", "direct", "browser"))
            self.fetch_combo.grid(row=5, column=3, sticky="w", **pad)
            ttk.Label(frm, text="daily portal budget cap (default 30)").grid(row=5, column=2, columnspan=2, sticky="w", **pad)

            ttk.Label(frm, text="Resume existing run").grid(row=6, column=0, sticky="e", **pad)
            self.resume_var = tk.StringVar()
            self.resume_combo = ttk.Combobox(frm, textvariable=self.resume_var, width=52, values=self._resume_labels())
            self.resume_combo.grid(row=6, column=1, columnspan=2, sticky="we", **pad)
            ttk.Button(frm, text="Browse…", command=self._browse_resume).grid(row=6, column=3, sticky="w", **pad)

            btns = ttk.Frame(frm)
            btns.grid(row=7, column=0, columnspan=4, sticky="w", pady=(10, 4))
            self.run_btn = ttk.Button(btns, text="Run", command=self._on_run)
            self.run_btn.pack(side="left", padx=4)
            self.stop_btn = ttk.Button(btns, text="Stop", command=self._on_stop, state="disabled")
            self.stop_btn.pack(side="left", padx=4)
            self.open_btn = ttk.Button(btns, text="Open output folder", command=self._on_open, state="disabled")
            self.open_btn.pack(side="left", padx=4)

            self.status_var = tk.StringVar(value="Ready. Fill the form and click Run.")
            ttk.Label(frm, textvariable=self.status_var).grid(row=8, column=0, columnspan=2, sticky="w", **pad)
            self.budget_var = tk.StringVar(value=portal_budget_line())
            ttk.Label(frm, textvariable=self.budget_var).grid(row=8, column=2, columnspan=2, sticky="e", **pad)

            ttk.Label(frm, text="Live log").grid(row=9, column=0, columnspan=4, sticky="w", padx=8)
            log_frame = ttk.Frame(frm)
            log_frame.grid(row=10, column=0, columnspan=4, sticky="nsew")
            frm.rowconfigure(10, weight=1)
            frm.columnconfigure(1, weight=1)
            frm.columnconfigure(2, weight=1)
            self.log = tk.Text(log_frame, wrap="word", height=18, font=self._log_font())
            scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
            self.log.configure(yscrollcommand=scroll.set)
            self.log.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")
            self.log.configure(state="disabled")

            self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        def _log_font(self):
            # Nirmala UI / Latha render Tamil correctly on Windows.
            for family in ("Nirmala UI", "Latha", "Segoe UI", "TkDefaultFont"):
                return (family, 10)
            return ("TkDefaultFont", 10)

        def _sro_labels(self) -> List[str]:
            return [e.label for e in self.sros]

        def _resume_labels(self) -> List[str]:
            return [str(p) for p in list_run_folders()]

        def _append_log(self, text: str) -> None:
            self._log_lines.append(text)
            self.log.configure(state="normal")
            self.log.insert("end", text)
            self.log.see("end")
            self.log.configure(state="disabled")

        def _on_sro_typed(self, _event=None) -> None:
            q = self.sro_var.get()
            hits = find_sros(q, self.sros) if q.strip() else self.sros
            labels = [e.label for e in hits] if hits else self._sro_labels()
            self.sro_combo.configure(values=labels)
            entry = resolve_sro(q, self.sros)
            if entry:
                self._set_sro_id(entry.sro_id)

        def _on_sro_chosen(self, _event=None) -> None:
            entry = resolve_sro(self.sro_var.get(), self.sros)
            if entry:
                # Keep the searchable full label in the box once chosen
                if self.sro_var.get().strip() != entry.label:
                    # Don't fight mid-typing unless this is a completed choice
                    if _event and getattr(_event, "type", None) is not None:
                        self.sro_var.set(entry.label)
                self._set_sro_id(entry.sro_id)
            elif not self.sro_var.get().strip():
                self._set_sro_id("")

        def _set_sro_id(self, value: str) -> None:
            import tkinter as tk
            self.sro_id_entry.configure(state="normal")
            self.sro_id_var.set(value)
            self.sro_id_entry.configure(state="readonly")

        def _browse_resume(self) -> None:
            from tkinter import filedialog
            start = str(REPO_ROOT / OUTPUT_SUBDIR)
            if not os.path.isdir(start):
                start = str(REPO_ROOT)
            chosen = filedialog.askdirectory(parent=self.root, initialdir=start, title="Select an existing run folder")
            if chosen:
                self.resume_var.set(chosen)

        def _on_run(self) -> None:
            from tkinter import messagebox
            if self.proc is not None and self.proc.poll() is None:
                messagebox.showinfo("Already running", "A pipeline run is already in progress. Stop it first, or wait for it to finish.")
                return
            errors, spec = validate_inputs(
                self.doc_var.get(),
                self.year_var.get(),
                self.sro_var.get(),
                self.plot_var.get(),
                self.max_var.get(),
                self.resume_var.get(),
                directory=self.sros,
                fetch_mode=self.fetch_var.get(),
            )
            if errors or spec is None:
                messagebox.showerror("Check the form", "\n".join(errors))
                return
            cmd = build_command(spec)
            self.run_dir = spec.resume_run
            self._log_lines = []
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.configure(state="disabled")
            self._append_log("Command:\n  " + " ".join(_quote(a) for a in cmd) + "\n\n")
            self.status_var.set("Running… this can take a while. The portal is used only by the pipeline, not by this window.")
            self.run_btn.configure(state="disabled")
            self.stop_btn.configure(state="normal")
            self.open_btn.configure(state="disabled")
            self._start_process(cmd, spec)

        def _start_process(self, cmd: List[str], spec: RunSpec) -> None:
            import subprocess

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            flags = 0
            if sys.platform == "win32" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
                flags = subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                self.proc = subprocess.Popen(
                    cmd,
                    cwd=str(REPO_ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=flags,
                )
            except Exception as e:
                self._append_log(f"\nCould not start the pipeline: {e}\n")
                self.status_var.set("Failed to start.")
                self.run_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                return

            def reader() -> None:
                assert self.proc is not None and self.proc.stdout is not None
                # Byte mode + decode so Tamil survives even if the locale is not UTF-8.
                for raw in iter(self.proc.stdout.readline, b""):
                    try:
                        line = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        line = raw.decode("utf-8", errors="replace")
                    self.root.after(0, lambda t=line: self._append_log(t))
                self.proc.stdout.close()
                code = self.proc.wait()
                self.root.after(0, lambda: self._on_finished(code))

            self.reader_thread = threading.Thread(target=reader, daemon=True)
            self.reader_thread.start()

        def _on_finished(self, code: int) -> None:
            detected = detect_run_folder_from_log("".join(self._log_lines), self.run_dir)
            if detected:
                self.run_dir = detected
            opened = folder_to_open(self.run_dir) if self.run_dir else ""
            if code == 0:
                self.status_var.set("Finished successfully. Use Open output folder for FINAL_OUTPUT.")
            else:
                self.status_var.set(f"Pipeline exited with code {code}. Check the log.")
            self._append_log(f"\n--- exit {code} ---\n")
            if opened:
                self._append_log(f"Output: {opened}\n")
            self._persist_gui_log()
            self.run_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.open_btn.configure(state="normal" if self.run_dir else "disabled")
            self.budget_var.set(portal_budget_line())
            self.proc = None

        def _persist_gui_log(self) -> None:
            """Save the GUI buffer into the run folder so the live log is not lost."""
            if not self.run_dir or not self._log_lines:
                return
            try:
                debug = os.path.join(self.run_dir, "_debug")
                os.makedirs(debug, exist_ok=True)
                gui_path = os.path.join(debug, "gui.log")
                with open(gui_path, "w", encoding="utf-8") as fh:
                    fh.write("".join(self._log_lines))
                user_path = os.path.join(self.run_dir, "user.log")
                if not os.path.isfile(user_path):
                    with open(user_path, "w", encoding="utf-8") as fh:
                        fh.write("".join(self._log_lines))
            except OSError:
                pass

        def _on_stop(self) -> None:
            proc = self.proc
            if proc is None or proc.poll() is not None:
                return
            self.status_var.set("Stopping…")
            try:
                if sys.platform == "win32":
                    import subprocess
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        check=False,
                    )
                else:
                    proc.terminate()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        def _on_open(self) -> None:
            from tkinter import messagebox
            target = folder_to_open(self.run_dir) if self.run_dir else ""
            if not target or not os.path.isdir(target):
                # Last resort: newest run folder
                folders = list_run_folders()
                target = folder_to_open(str(folders[0])) if folders else ""
            if not target or not os.path.isdir(target):
                messagebox.showinfo("No output yet", "No run folder was found. Run the pipeline first, or pick a resume folder.")
                return
            open_in_explorer(target)

        def _on_close(self) -> None:
            from tkinter import messagebox
            if self.proc is not None and self.proc.poll() is None:
                if not messagebox.askyesno("Stop and close?", "A pipeline run is still in progress. Stop it and close the window?"):
                    return
                self._on_stop()
            self.root.destroy()

    def _quote(arg: str) -> str:
        if re.search(r"[\s\"]", arg):
            return '"' + arg.replace('"', '\\"') + '"'
        return arg

    # _quote is used inside the class; bind it at module level too for the closure.
    import tkinter as tk
    root = tk.Tk()
    # Make _quote visible to methods without being a method — already referenced as _quote in _on_run
    # It's in this function's scope; methods defined in this function close over it. Good.
    app = AiLegalApp(root)
    return app


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--build-command"]:
        # Tiny CLI for smoke tests: print argv as JSON, do not run anything.
        # Usage: --build-command --doc 8396 --year 2022 --sro "Trichy Joint 1" [--resume PATH]
        import argparse
        p = argparse.ArgumentParser(add_help=False)
        p.add_argument("--doc", default="")
        p.add_argument("--year", default="")
        p.add_argument("--sro", default="")
        p.add_argument("--plot", default="")
        p.add_argument("--ec-max-searches", default=str(DEFAULT_MAX_SEARCHES))
        p.add_argument("--resume_run", "--resume-run", dest="resume_run", default="")
        p.add_argument("--fetch-mode", dest="fetch_mode", default="auto")
        ns, _rest = p.parse_known_args(args[1:])
        errors, spec = validate_inputs(ns.doc, ns.year, ns.sro, ns.plot, ns.ec_max_searches, ns.resume_run,
                                       fetch_mode=ns.fetch_mode)
        if errors or spec is None:
            print("VALIDATION_FAILED", file=sys.stderr)
            for e in errors:
                print(e, file=sys.stderr)
            return 2
        cmd = build_command(spec)
        print(json.dumps(cmd, ensure_ascii=False))
        return 0

    try:
        app = _build_window()
    except ModuleNotFoundError as e:
        if "tkinter" in str(e).lower() or "tkinter" in repr(e).lower():
            print("tkinter is not installed for this Python. Reinstall Python and tick 'tcl/tk'.", file=sys.stderr)
            return 1
        raise
    app.root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
