#!/usr/bin/env python3
"""Orchestrated TNREGINET EC live experiment (1579/2021).

DRY-RUN by default. Live execution requires BOTH --go and
AI_LEGAL_EC_LIVE_EXPERIMENT=1. Do not start this against the portal until
that is explicitly approved.

Steps (stop at the first anomaly; no retries of a failed step):
  0. Control — fresh session, one search of a small known-count window, print.
     Exercises the optimistic search-and-print path. If this fails, stop.
  1. Session test — in one session, search window A, then window B, then print.
  2. Reload test — GET the search page again on a validated session, then
     search and print.
  3. Full 1579 run — only if steps 1 and 2 behave sensibly.

Each step writes its expected outcomes *before* it runs, has its own hit
budget, and saves a sanitised response plus the ledger hit count afterwards.
The PC is kept awake for the duration of a live run.

Known saved counts (1579/2021, Trichy Joint 1, surveys 173/2 + 173/2H,
villages K-Abishekapuram + Ward -AG (K.Abishekapuram)), from
run_20261130_173653:

  Full period 01-Jan-1975 .. 30-Nov-2026 : 206 (overflow; do not use for 0/1/2)
  Window A   01-Jan-1975 .. 15-Dec-2000  :  83 (Phase-1 count, independently saved)
  Window B   16-Dec-2000 .. 30-Nov-2026  : 123 (implied remainder 206-83; not
                                            independently saved — override if a
                                            later plan has a saved leaf count)

Exact command (from D:\\ai_legal_clean, after approval), PowerShell:

  $env:AI_LEGAL_EC_LIVE_EXPERIMENT = "1"
  python scripts/ec_live_experiment.py --go --out output/ec_live_experiment_1579

cmd.exe:

  set AI_LEGAL_EC_LIVE_EXPERIMENT=1
  python scripts/ec_live_experiment.py --go --out output/ec_live_experiment_1579

Mirror-manual (Bala's Survey Wise fill: Ward -AG, survey 173, blank
subdivision, 01-Nov-2005 .. 30-Nov-2026, Trichy Joint 1). Dry-run by
default; live needs both --go and AI_LEGAL_EC_LIVE_EXPERIMENT=1.
Hit budget is 5. Do not run live until explicitly approved.

  python scripts/ec_live_experiment.py --mirror-manual --out output/mirror_manual_ward_ag_173

  $env:AI_LEGAL_EC_LIVE_EXPERIMENT = "1"
  python scripts/ec_live_experiment.py --mirror-manual --go --out output/mirror_manual_ward_ag_173
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (ROOT, ROOT / "engines", ROOT / "engines" / "engine_a",
          ROOT / "engines" / "engine_b", ROOT / "engines" / "engine_c"):
    s = str(p)
    if s not in sys.path:
        sys.path.insert(0, s)

# --- Known 1579 windows (override on the CLI) ---------------------------------
SRO_NAME = "Trichy Joint 1"
SRO_ID = "20445:1"
DISTRICT_ID = "20034"
VILLAGES = ["K-Abishekapuram", "Ward -AG (K.Abishekapuram)"]
SURVEYS = [["173", "2"], ["173", "2H"]]

WINDOW_A = {"start": "01-Jan-1975", "end": "15-Dec-2000", "count": 83,
            "source": "run_20261130_173653 Phase-1 leaf (independently saved)"}
WINDOW_B = {"start": "16-Dec-2000", "end": "30-Nov-2026", "count": 123,
            "source": "implied remainder 206-83; not independently saved"}
WINDOW_FULL = {"start": "01-Jan-1975", "end": "30-Nov-2026", "count": 206,
               "source": "run_20261130_173653 root overflow"}

# Hit budgets: application POSTs + captcha + session + print + download.
# Step 3 is the two-phase 1579 e2e (3 counts + 2 download searches + 2 prints
# plus sessions / getVillageDetails / captcha).
STEP_BUDGETS = {0: 10, 1: 12, 2: 10, 3: 25}
TOTAL_BUDGET = sum(STEP_BUDGETS.values())  # 57

# Isolation test matching the 1 Dec 2026 manual Survey Wise / Registration Village fill.
MIRROR_MANUAL_BUDGET = 5
MIRROR_MANUAL = {
    "label": "mirror_manual_ward_ag_173",
    "sro_name": SRO_NAME,
    "sro_id": SRO_ID,
    "district_id": DISTRICT_ID,
    "village": "Ward -AG (K.Abishekapuram)",
    "survey_no": "173",
    "subdivision_no": "",
    "date_start": "01-Nov-2005",
    "date_end": "30-Nov-2026",
    "hit_budget": MIRROR_MANUAL_BUDGET,
}


def expected_outcomes(window_a: dict, window_b: dict) -> Dict[str, Any]:
    return {
        "experiment": "ec_live_experiment_1579",
        "run_order": [0, 1, 2, 3],
        "stop_at_first_anomaly": True,
        "no_retries_within_run": True,
        "total_hit_budget": TOTAL_BUDGET,
        "step_budgets": STEP_BUDGETS,
        "known_windows": {"A": window_a, "B": window_b, "full": WINDOW_FULL},
        "steps": {
            "0_control": {
                "budget": STEP_BUDGETS[0],
                "action": (
                    "Health probe first (portal GET; 'try after sometime' is "
                    "INCONCLUSIVE_PORTAL_BUSY — stop, do not treat as session evidence). "
                    "Then a fresh session: one search of window A (1579, "
                    f"{window_a['start']} .. {window_a['end']}, known count "
                    f"{window_a['count']} of 206 in the full period), "
                    "then print immediately (optimistic first-contact path). "
                    "Record the PDF header Search Period / Data Availability Period "
                    "and the min/max registration dates of all entries."
                ),
                "expect": (
                    f"If the PDF has only the {window_a['count']} in-window entries "
                    "and no extras, the print respected the window "
                    "(WINDOW_RESPECTED; Job 05 was likely a payload issue of that era). "
                    "If it has later extras, the print ignores the window "
                    "(PRINT_IGNORES_WINDOW): run steps 1-2 but SKIP the full 1579 run. "
                    f"Certify the control on in-window unique == {window_a['count']}; "
                    "out-of-window extras are a scoping finding, not PDF_EXCEEDS_COUNT. "
                    "In-window unique > known count is PDF_EXCEEDS_COUNT (anomaly). "
                    "'Try after sometime' is INCONCLUSIVE_PORTAL_BUSY (reschedule; "
                    "not session evidence). Daily-limit, error-page, or budget overrun "
                    "is an anomaly. If the control cannot be interpreted, stop."
                ),
            },
            "1_session": {
                "budget": STEP_BUDGETS[1],
                "action": (
                    "One fresh session: search window A (count only), then search "
                    "window B (count only), then one print-only POST using B's form "
                    "state (what the Print button would send after the second "
                    "search; no third search)."
                ),
                "expect": (
                    "Hypothesis H1 (first-search pinning): the print is the "
                    f"certificate for A (count {window_a['count']}), not B "
                    f"(count {window_b['count']}), and not a mix. "
                    "Alternatives recorded as findings if they are unambiguous: "
                    "the print is B (last-search), or an error / overflow page. "
                    "Anomaly: mixed identity, error-page PDF, daily-limit page, "
                    "or budget overrun. Do not retry."
                ),
            },
            "2_reload": {
                "budget": STEP_BUDGETS[2],
                "action": (
                    "On a validated session (one successful search of window A "
                    "already done in this step's session), GET the EC search "
                    "page again, then search window A and print."
                ),
                "expect": (
                    "Either (a) search+print succeeds without a new captcha and "
                    f"the PDF matches window A / count {window_a['count']}, or "
                    "(b) the portal clearly demands a new captcha (a finding, "
                    "not automatically an anomaly). Anomaly: error-page PDF, "
                    "daily-limit page, identity/count mismatch, or budget overrun."
                ),
            },
            "3_full_1579": {
                "budget": STEP_BUDGETS[3],
                "action": (
                    "Only if step 0 found WINDOW_RESPECTED and steps 1 and 2 "
                    "behaved sensibly: a fresh end-to-end 1579/2021 Trichy Joint 1 "
                    "count-first run (--fetch-mode direct). Do not resume the "
                    "16:50 or 17:36 folders. Skip this step if step 0 found "
                    "PRINT_IGNORES_WINDOW (the two-phase design would not shrink "
                    "certificates)."
                ),
                "expect": (
                    "Expected hits: 3 count searches + 2 download searches + 2 "
                    "prints (first contact overflows at 206 and is reused as the "
                    "Phase 1 root), plus 1 count session and 2 download sessions. "
                    "Known-deed recall must find 1579/2021 and 2776/1983. "
                    "A PDF_EXCEEDS_COUNT (in-window unique > count) or "
                    "CONTRADICTED_NIL is an anomaly. Do not start this step if "
                    "step 0 showed the print ignoring the window, or if 1 or 2 "
                    "failed or were inconclusive."
                ),
            },
        },
    }


# --- stay-awake ---------------------------------------------------------------
class StayAwake:
    """Prevent the PC from sleeping during a live run (Windows SetThreadExecutionState)."""

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_AWAYMODE_REQUIRED = 0x00000040

    def __init__(self):
        self._ok = False

    def __enter__(self):
        if sys.platform == "win32":
            try:
                import ctypes
                flags = self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED | self.ES_AWAYMODE_REQUIRED
                ctypes.windll.kernel32.SetThreadExecutionState(flags)
                self._ok = True
            except Exception as e:
                print(f"[!] StayAwake could not set execution state: {e}", file=sys.stderr)
        return self

    def __exit__(self, *exc):
        if self._ok and sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)
            except Exception:
                pass
        return False


def sanitize_text(text: str) -> str:
    if not text:
        return text
    patterns = [
        (r'(name=["\']authToken["\'][^>]*value=["\'])[^"\']*', r'\1REDACTED'),
        (r'(name=["\']csrf["\'][^>]*value=["\'])[^"\']*', r'\1REDACTED'),
        (r'(id=["\']authToken["\'][^>]*value=["\'])[^"\']*', r'\1REDACTED'),
        (r'(txt_Captcha["\'][^>]*value=["\'])[^"\']*', r'\1REDACTED'),
        (r'(captcha_val["\'][^>]*value=["\'])[^"\']*', r'\1REDACTED'),
        (r'(Set-Cookie:\s*)[^\r\n]+', r'\1REDACTED'),
        (r'(cookie["\']?\s*[:=]\s*["\'])[^"\']*', r'\1REDACTED'),
        (r'(JSESSIONID=)[^;\s&]+', r'\1REDACTED'),
        (r'(csrf\s*=\s*[\'"])[a-f0-9\-]+', r'\1REDACTED'),
    ]
    out = text
    for pat, repl in patterns:
        out = re.sub(pat, repl, out, flags=re.I)
    try:
        from ec_har_sanitize import _redact_post_text
        if "=" in out and len(out) < 200000:
            # only try form-encoded bodies
            if "&" in out or out.startswith("authToken=") or "txt_Captcha=" in out:
                out = _redact_post_text(out)
    except Exception:
        pass
    return out


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Experiment:
    def __init__(self, out_dir: Path, windows: Dict[str, dict], live: bool):
        self.out = out_dir
        self.windows = windows
        self.live = live
        self.steps: list = []
        self.stopped_at: Optional[str] = None
        self.ledger_path = str(out_dir / "ec_request_ledger.json")
        self.ledger = None
        self.expected = expected_outcomes(windows["A"], windows["B"])
        (out_dir / "steps").mkdir(parents=True, exist_ok=True)
        write_json(out_dir / "expected_outcomes.json", self.expected)

    def _ledger_snap(self) -> dict:
        if self.ledger is None:
            return {"total": 0, "note": "no ledger (dry-run or not initialised)"}
        try:
            return self.ledger.snapshot()
        except Exception as e:
            return {"error": str(e)}

    def _budget_ok(self, step: int, snap: dict) -> bool:
        used = int(snap.get("total") or 0)
        return used <= TOTAL_BUDGET

    def _mark_step_start(self, step: int) -> int:
        self._step_start_hits = int((self._ledger_snap() or {}).get("total") or 0)
        self._current_step = step
        return self._step_start_hits

    def _step_hits(self) -> int:
        return int((self._ledger_snap() or {}).get("total") or 0) - int(getattr(self, "_step_start_hits", 0) or 0)

    def _over_step_budget(self, step: int) -> Optional[str]:
        used = self._step_hits()
        cap = STEP_BUDGETS[step]
        if used > cap:
            return f"step {step} hit budget exceeded: {used} > {cap}"
        return None

    @staticmethod
    def _slim(res: Optional[dict]) -> dict:
        if not res:
            return {}
        drop = {"search_html", "search_payload", "print_html", "html", "records"}
        return {k: v for k, v in res.items() if k not in drop}

    def record_step(self, step: int, name: str, status: str, detail: dict, sanitised: Optional[str] = None) -> dict:
        snap = self._ledger_snap()
        rec = {
            "step": step,
            "name": name,
            "status": status,
            "at": now_iso(),
            "ledger": snap,
            "detail": detail,
        }
        step_dir = self.out / "steps" / f"{step}_{name}"
        step_dir.mkdir(parents=True, exist_ok=True)
        write_json(step_dir / "result.json", rec)
        if sanitised:
            (step_dir / "response_sanitised.html").write_text(sanitize_text(sanitised), encoding="utf-8")
        write_json(step_dir / "ledger_snapshot.json", snap)
        self.steps.append(rec)
        return rec

    def fail(self, step: int, name: str, reason: str, detail: Optional[dict] = None, sanitised: Optional[str] = None) -> int:
        detail = dict(detail or {})
        detail["anomaly"] = reason
        self.record_step(step, name, "ANOMALY", detail, sanitised)
        self.stopped_at = f"step {step} ({name}): {reason}"
        print(f"ANOMALY at step {step} ({name}): {reason}", file=sys.stderr)
        self.write_summary()
        return 2

    def inconclusive(self, step: int, name: str, reason: str, detail: Optional[dict] = None, sanitised: Optional[str] = None) -> int:
        """Portal busy / 'try after sometime' — not session evidence. Reschedule."""
        detail = dict(detail or {})
        detail["inconclusive"] = reason
        self.record_step(step, name, "INCONCLUSIVE_PORTAL_BUSY", detail, sanitised)
        self.stopped_at = f"step {step} ({name}): INCONCLUSIVE_PORTAL_BUSY: {reason}"
        print(f"INCONCLUSIVE_PORTAL_BUSY at step {step} ({name}): {reason}", file=sys.stderr)
        self.write_summary()
        return 3

    @staticmethod
    def _is_portal_busy(res: Optional[dict]) -> bool:
        if not res:
            return False
        if res.get("transient"):
            return True
        blob = " ".join(str(res.get(k) or "") for k in ("pdf_status", "error", "reason", "message"))
        return "try after sometime" in blob.lower() or res.get("pdf_status") == "PORTAL_TRANSIENT_ERROR"

    def write_summary(self) -> None:
        summary = {
            "generated_at": now_iso(),
            "live": self.live,
            "stopped_at": self.stopped_at,
            "total_hit_budget": TOTAL_BUDGET,
            "step_budgets": STEP_BUDGETS,
            "ledger": self._ledger_snap(),
            "steps": self.steps,
            "expected_outcomes_file": str(self.out / "expected_outcomes.json"),
        }
        write_json(self.out / "summary.json", summary)
        lines = [
            "EC live experiment — summary",
            f"Generated: {summary['generated_at']}",
            f"Live: {self.live}",
            f"Total hit budget: {TOTAL_BUDGET}  (steps {STEP_BUDGETS})",
            f"Ledger hits: {(summary['ledger'] or {}).get('total', 'n/a')}",
            f"Stopped at: {self.stopped_at or 'n/a (all requested steps finished or dry-run)'}",
            "",
            "Steps",
        ]
        for s in self.steps:
            lines.append(f"  [{s['status']}] step {s['step']} {s['name']}  ledger_total={(s.get('ledger') or {}).get('total')}")
            if s["status"] == "ANOMALY":
                lines.append(f"      {(s.get('detail') or {}).get('anomaly')}")
        lines.append("")
        lines.append("Expected outcomes were written to expected_outcomes.json before any live step.")
        (self.out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print((self.out / "summary.txt").read_text(encoding="utf-8"))

    # ----- live helpers -------------------------------------------------------
    def _init_live_clients(self):
        from ec_request_ledger import RequestLedger
        from ec_portal_client import ECPortalClient
        from ec_timing import sleep_jitter
        self.ledger = RequestLedger(self.ledger_path, budget=TOTAL_BUDGET)
        self.ECPortalClient = ECPortalClient
        self.sleep_jitter = sleep_jitter

    def _new_session(self, log):
        Client = self.ECPortalClient
        if not self.ledger.can_afford(1):
            raise RuntimeError("PORTAL_DAILY_LIMIT / experiment budget exhausted before session")
        self.sleep_jitter()
        session = Client.create_session()
        health = Client.health_get(session, log_callback=log)
        if health.get("transient") or self._is_portal_busy(health):
            raise RuntimeError(f"try after sometime (portal busy): {health}")
        if not health.get("ok"):
            raise RuntimeError(f"Portal health GET failed: {health}")
        ss = Client.init_ec_session(session, log_callback=log, max_attempts=3)
        try:
            self.ledger.record("session")
        except Exception:
            pass
        return session, ss

    def _survey_items(self, session, ss, log):
        Client = self.ECPortalClient
        sro = Client.resolve_sro_hierarchy(SRO_NAME, return_details=True)
        if isinstance(sro, tuple):
            sro_info = sro[0]
        else:
            sro_info = sro or {"sro_id": SRO_ID, "sro_name": SRO_NAME}
        sro_info.setdefault("sro_id", SRO_ID)
        sro_info.setdefault("sro_name", SRO_NAME)
        sro_info.setdefault("district_id", DISTRICT_ID)
        matched = Client.match_villages_with_dual_registry(
            session=session, csrf_token=ss["csrf_token"],
            sro_id=sro_info.get("sro_id") or SRO_ID,
            deed_villages=VILLAGES, log_callback=log,
        ) if hasattr(Client, "match_villages_with_dual_registry") else {"matched_villages": [], "unresolved_villages": VILLAGES}
        items = []
        villages = matched.get("matched_villages") or []
        if not villages:
            raise RuntimeError(f"Could not match villages {VILLAGES}: {matched}")
        for vid, vname in villages:
            for s, sub in SURVEYS:
                items.append({"village_id": str(vid), "village_name": vname,
                              "survey_no": s, "subdivision_no": sub})
        return sro_info, items, matched

    def _hook(self, cat, n=1):
        try:
            snap = self.ledger.record(cat, n)
            if snap["total"] >= TOTAL_BUDGET:
                from engine_a_core import EngineACore
                EngineACore.mark_daily_limit()
        except Exception:
            pass

    def _search(self, session, ss, sro_info, items, start, end, out_pdf, log, count_only=False, print_attempts=1):
        Client = self.ECPortalClient
        return Client.execute_ec_search(
            session=session,
            auth_token=ss["auth_token"],
            csrf_token=ss["csrf_token"],
            captcha_code=ss["captcha_code"],
            sro_info=sro_info,
            survey_items=items,
            start_date=start,
            end_date=end,
            output_pdf_path=out_pdf,
            base_form_fields=ss.get("base_form_fields"),
            log_callback=log,
            max_records=190,
            count_only=count_only,
            print_attempts=(0 if count_only else print_attempts),
            rejected_pdf_dir=str(self.out / "rejected"),
            request_hook=self._hook,
        )

    def _print_only(self, session, ss, search_payload, search_html, out_pdf, log, is_ward_block=False):
        """One print POST (no new search), using the form state of the last search."""
        from pathlib import Path as P
        import re
        from ec_print_payload import build_print_payload, build_print_url, print_ajax_headers
        Client = self.ECPortalClient
        print_payload, print_meta = build_print_payload(
            search_payload or [], search_html or "", is_ward_block=is_ward_block,
        )
        headers = print_ajax_headers(Client.EC_SEARCH_URL)
        print_url = build_print_url(Client.BASE_URL, ss["csrf_token"])
        self._hook("print")
        p_resp = session.post(print_url, data=print_payload, headers=headers, verify=False, timeout=120)
        if Client.is_daily_limit_page(getattr(p_resp, "text", "")):
            out = Client.daily_limit_result("directPrintDwnLoad")
            out["print_meta"] = print_meta
            return out
        m_pdf = re.search(r'href=[\'\"]([^\'\"]*actionVal=dwnLoadPdf[^\'\"]*)[\'\"]', p_resp.text or "")
        if not m_pdf:
            return {"success": False, "pdf_saved": None, "pdf_status": "PRINT_FAILED",
                    "error": "no dwnLoadPdf link", "print_meta": print_meta}
        pdf_rel = m_pdf.group(1).replace("&amp;", "&")
        pdf_url = ("https://tnreginet.gov.in/portal/" + pdf_rel) if not pdf_rel.startswith("http") else pdf_rel
        self._hook("download")
        dl_resp = session.get(pdf_url, headers={"Referer": Client.EC_SEARCH_URL}, verify=False, timeout=120)
        content = bytes(getattr(dl_resp, "content", b"") or b"")
        insp = Client.inspect_ec_pdf(content)
        if not insp.get("authentic"):
            return {"success": False, "pdf_saved": None, "pdf_status": insp.get("reason") or "PRINT_FAILED",
                    "error": insp.get("reason"), "print_meta": print_meta, "inspection": insp}
        P(out_pdf).parent.mkdir(parents=True, exist_ok=True)
        with open(out_pdf, "wb") as pf:
            pf.write(content)
        return {"success": True, "pdf_saved": out_pdf, "pdf_status": "PRINTED",
                "print_meta": print_meta, "inspection": insp}

    def health_probe(self, log=None) -> int:
        """Cheap portal GET before step 0. Busy => INCONCLUSIVE_PORTAL_BUSY."""
        log = log or (lambda m: print(m))
        Client = self.ECPortalClient
        try:
            session = Client.create_session()
            health = Client.health_get(session, log_callback=log)
        except Exception as e:
            return self.inconclusive(0, "control", f"health probe failed: {e}", {"trace": traceback.format_exc()})
        if self._is_portal_busy(health) or health.get("transient"):
            return self.inconclusive(0, "control", "health probe: try after sometime (portal busy)", {"health": health})
        if not health.get("ok"):
            return self.inconclusive(0, "control", f"health probe failed: {health}", {"health": health})
        self._health = health
        log(f"Health probe ok: {health}")
        return 0

    def _identify(self, pdf, start, end, expected_count):
        from ec_pdf_identity import identify_ec_pdf, parse_ec_header, extract_header_text
        from ec_count_first import count_pdf_records
        from ec_pdf_guards import classify_pdf_window
        ident = identify_ec_pdf(
            pdf, sro_name=SRO_NAME, villages=VILLAGES, surveys=SURVEYS,
            date_start=start, date_end=end, portal_count=expected_count,
        )
        counts = count_pdf_records(pdf) or {}
        window = {}
        try:
            window = classify_pdf_window(pdf, start, end) or {}
        except Exception:
            window = ident.get("window_counts") or {}
        header = ident.get("header") or {}
        try:
            raw = extract_header_text(pdf)
            header = parse_ec_header(raw) or header
            header_raw_period = None
            if raw:
                import re as _re
                m = _re.search(r"Search Period\s*/[^\n:：]*[:：]\s*([^\n]+)", raw, _re.I)
                header_raw_period = m.group(1).strip() if m else None
                header["search_period_raw"] = header.get("search_period_raw") or header_raw_period
        except Exception:
            header_raw_period = None
        in_win = window.get("in_window_unique")
        out_win = window.get("out_window_unique") or 0
        unique = counts.get("unique")
        compare = in_win if isinstance(in_win, int) else unique
        exceeds = isinstance(compare, int) and isinstance(expected_count, int) and compare > expected_count
        scope = {
            "header_search_period": header.get("search_period"),
            "header_search_period_raw": header.get("search_period_raw"),
            "min_reg_date": window.get("min_reg_date"),
            "max_reg_date": window.get("max_reg_date"),
            "in_window_unique": in_win,
            "out_window_unique": out_win,
            "date_sorted": window.get("date_sorted"),
        }
        return ident, counts, compare, exceeds, scope, window

    # ----- steps --------------------------------------------------------------
    def step0(self) -> int:
        name = "control"
        a = self.windows["A"]
        write_json(self.out / "steps" / "0_control" / "expected.json", self.expected["steps"]["0_control"])
        if not self.live:
            self.record_step(0, name, "DRY_RUN", {"expected": self.expected["steps"]["0_control"]})
            return 0
        log = lambda m: print(m)
        self._mark_step_start(0)
        rc = self.health_probe(log)
        if rc:
            return rc
        try:
            session, ss = self._new_session(log)
            sro_info, items, matched = self._survey_items(session, ss, log)
            out_pdf = str(self.out / "steps" / "0_control" / "control.pdf")
            res = self._search(session, ss, sro_info, items, a["start"], a["end"], out_pdf, log,
                               count_only=False, print_attempts=1)
        except Exception as e:
            if "try after sometime" in str(e).lower() or "transient" in str(e).lower():
                return self.inconclusive(0, name, f"try after sometime: {e}", {"trace": traceback.format_exc()})
            return self.fail(0, name, f"control search/print raised: {e}", {"trace": traceback.format_exc()})
        if self._is_portal_busy(res):
            return self.inconclusive(0, name, "try after sometime during control search/print",
                                     {"res_status": res.get("pdf_status"), "error": res.get("error")})
        if res.get("daily_limit"):
            return self.fail(0, name, "daily-limit page on control", {"res_status": res.get("pdf_status")})
        pdf = res.get("pdf_saved")
        if not res.get("success") or not pdf or not os.path.exists(pdf):
            return self.fail(0, name, f"control print failed: {res.get('pdf_status') or res.get('error')}",
                             {"portal_record_count": res.get("portal_record_count"), "pdf_status": res.get("pdf_status")})
        ident, counts, compare, exceeds, scope, window = self._identify(pdf, a["start"], a["end"], a["count"])
        portal_c = res.get("portal_record_count")
        print_meta = res.get("print_meta") or {}
        detail = {
            "portal_record_count": portal_c, "pdf": pdf, "identity": ident, "counts": counts,
            "scope": scope, "window_counts": window, "print_meta": {
                k: print_meta.get(k) for k in ("txt_PeriodStartDt", "txt_PeriodEndDt", "app_trans_id", "count_no_records")
            },
            "step_hits": self._step_hits(),
        }
        if portal_c is not None and int(portal_c) != int(a["count"]):
            return self.fail(0, name,
                             f"portal count {portal_c} != known saved count {a['count']}",
                             detail)
        if exceeds:
            return self.fail(0, name,
                             f"PDF_EXCEEDS_COUNT: {compare} in-window > known/portal count {a['count']}",
                             detail)
        in_win = scope.get("in_window_unique")
        out_win = int(scope.get("out_window_unique") or 0)
        if isinstance(in_win, int) and in_win != int(a["count"]):
            return self.fail(0, name, f"in-window unique {in_win} != known count {a['count']}", detail)
        # Scoping decision (the point of this control window).
        if out_win == 0 and (in_win == a["count"] or (in_win is None and (counts.get("unique") == a["count"]))):
            finding = "WINDOW_RESPECTED"
        elif out_win > 0 and (in_win == a["count"] or in_win is None):
            finding = "PRINT_IGNORES_WINDOW"
        else:
            finding = "INCONCLUSIVE_SCOPE"
        detail["finding"] = finding
        over = self._over_step_budget(0)
        if over:
            return self.fail(0, name, over, detail)
        if finding == "INCONCLUSIVE_SCOPE":
            return self.fail(0, name, "could not tell whether the print respected the window", detail)
        self.record_step(0, name, "PASS", detail)
        self._control_session = (session, ss, sro_info, items)
        self._step0_finding = finding
        print(f"Step 0 scoping finding: {finding}  header={scope.get('header_search_period_raw')!r}  "
              f"entries {scope.get('min_reg_date')} .. {scope.get('max_reg_date')}  "
              f"in={in_win} extra={out_win}")
        return 0

    def step1(self) -> int:
        name = "session"
        a, b = self.windows["A"], self.windows["B"]
        write_json(self.out / "steps" / "1_session" / "expected.json", self.expected["steps"]["1_session"])
        if not self.live:
            self.record_step(1, name, "DRY_RUN", {"expected": self.expected["steps"]["1_session"]})
            return 0
        log = lambda m: print(m)
        self._mark_step_start(1)
        try:
            session, ss = self._new_session(log)
            sro_info, items, matched = self._survey_items(session, ss, log)
            # Search A (count only? No — the test is search A, search B, then print.
            # First search must be a real search (not print yet). Use count_only=True
            # for A? The hypothesis is about which search the *print* binds to, so
            # both must be real searches in the same session, then one print.
            res_a = self._search(session, ss, sro_info, items, a["start"], a["end"],
                                 str(self.out / "steps" / "1_session" / "search_a.pdf"),
                                 log, count_only=True, print_attempts=0)
            if res_a.get("daily_limit") or res_a.get("session_rejected"):
                return self.fail(1, name, f"search A failed: {res_a.get('pdf_status') or res_a.get('error')}",
                                 {"res_a": {k: res_a.get(k) for k in ("pdf_status", "portal_record_count", "error", "daily_limit")}})
            res_b = self._search(session, ss, sro_info, items, b["start"], b["end"],
                                 str(self.out / "steps" / "1_session" / "search_b.pdf"),
                                 log, count_only=True, print_attempts=0)
            if res_b.get("daily_limit") or res_b.get("session_rejected"):
                return self.fail(1, name, f"search B failed: {res_b.get('pdf_status') or res_b.get('error')}",
                                 {"res_b": {k: res_b.get(k) for k in ("pdf_status", "portal_record_count", "error", "daily_limit")}})
            # Print once from B's form state (what the Print button would send
            # after the second search). No third search.
            out_pdf = str(self.out / "steps" / "1_session" / "print.pdf")
            res_p = self._print_only(session, ss, res_b.get("search_payload"),
                                    res_b.get("search_html"), out_pdf, log)
        except Exception as e:
            return self.fail(1, name, f"session test raised: {e}", {"trace": traceback.format_exc()})
        return self._step1_identify(name, a, b, res_a, res_b, res_p)

    def _step1_identify(self, name, a, b, res_a, res_b, res_p) -> int:
        pdf = res_p.get("pdf_saved")
        if res_p.get("daily_limit"):
            return self.fail(1, name, "daily-limit page on session test print",
                             {"portal_a": res_a.get("portal_record_count"), "portal_b": res_b.get("portal_record_count")})
        if not res_p.get("success") or not pdf or not os.path.exists(pdf):
            return self.fail(1, name, f"print failed: {res_p.get('pdf_status') or res_p.get('error')}",
                             {"portal_a": res_a.get("portal_record_count"), "portal_b": res_b.get("portal_record_count"),
                              "pdf_status": res_p.get("pdf_status")})
        ident_a, counts, reported, _, scope_a, _ = self._identify(pdf, a["start"], a["end"], a["count"])
        ident_b, _, _, _, scope_b, _ = self._identify(pdf, b["start"], b["end"], b["count"])
        unique = (counts or {}).get("unique")
        finding = "INCONCLUSIVE"
        if unique == a["count"] and ident_a.get("ok"):
            finding = "H1_FIRST_SEARCH_PINNING"  # print is A
        elif unique == b["count"] and ident_b.get("ok"):
            finding = "LAST_SEARCH_PRINTED"  # print is B
        elif ident_a.get("mismatches") or ident_b.get("mismatches"):
            # Header date range is the strongest identity signal when Search Period is present.
            hdr = (ident_a.get("header") or {}).get("search_period")
            if hdr == (a["start"], a["end"]):
                finding = "H1_FIRST_SEARCH_PINNING"
            elif hdr == (b["start"], b["end"]):
                finding = "LAST_SEARCH_PRINTED"
        detail = {
            "finding": finding,
            "portal_a": res_a.get("portal_record_count"),
            "portal_b": res_b.get("portal_record_count"),
            "pdf_counts": counts,
            "identity_vs_A": ident_a,
            "identity_vs_B": ident_b,
        }
        sanitised = sanitize_text(res_b.get("search_html") or res_a.get("search_html") or "") or None
        over = self._over_step_budget(1)
        detail["step_hits"] = self._step_hits()
        if over:
            return self.fail(1, name, over, detail, sanitised)
        if finding == "INCONCLUSIVE":
            return self.fail(1, name, "could not tell whether the print is A or B (or it is a mix/error)", detail, sanitised)
        # Both H1 and last-search are "behaved sensibly" (unambiguous). A mix is an anomaly.
        self.record_step(1, name, "PASS", detail, sanitised)
        self._step1_finding = finding
        return 0

    def step2(self) -> int:
        name = "reload"
        a = self.windows["A"]
        write_json(self.out / "steps" / "2_reload" / "expected.json", self.expected["steps"]["2_reload"])
        if not self.live:
            self.record_step(2, name, "DRY_RUN", {"expected": self.expected["steps"]["2_reload"]})
            return 0
        log = lambda m: print(m)
        self._mark_step_start(2)
        try:
            session, ss = self._new_session(log)
            sro_info, items, matched = self._survey_items(session, ss, log)
            # Validate the session with a count-only search of A.
            res_v = self._search(session, ss, sro_info, items, a["start"], a["end"],
                                 str(self.out / "steps" / "2_reload" / "validate.pdf"),
                                 log, count_only=True, print_attempts=0)
            if not res_v.get("count_field_present") and not res_v.get("success") and not res_v.get("portal_record_count"):
                return self.fail(2, name, f"validation search failed: {res_v.get('pdf_status') or res_v.get('error')}")
            # GET the search page again.
            resp = session.get(self.ECPortalClient.EC_SEARCH_URL, verify=False, timeout=30)
            reload_html = sanitize_text(getattr(resp, "text", "") or "")
            (self.out / "steps" / "2_reload" / "reload_get_sanitised.html").write_text(reload_html, encoding="utf-8")
            new_captcha_needed = "incCaptcha" in (resp.text or "") and "captcha" in (resp.text or "").lower()
            # Search + print after reload (one search, then print; print_attempts=1, no retry).
            out_pdf = str(self.out / "steps" / "2_reload" / "reload_print.pdf")
            res = self._search(session, ss, sro_info, items, a["start"], a["end"], out_pdf, log,
                               count_only=False, print_attempts=1)
        except Exception as e:
            return self.fail(2, name, f"reload test raised: {e}", {"trace": traceback.format_exc()})
        if res.get("session_rejected") or (res.get("error") or "").startswith("SESSION_REJECTED"):
            # Finding (b): portal demands a new captcha. Not automatically an anomaly
            # if it is a clear captcha demand and we stop without a bad PDF.
            self.record_step(2, name, "PASS", {
                "finding": "RELOAD_REQUIRES_NEW_CAPTCHA",
                "portal_record_count": res.get("portal_record_count"),
                "error": res.get("error"),
            }, sanitised=reload_html if "reload_html" in dir() else None)
            self._step2_finding = "RELOAD_REQUIRES_NEW_CAPTCHA"
            return 0
        if res.get("daily_limit"):
            return self.fail(2, name, "daily-limit page on reload test")
        pdf = res.get("pdf_saved")
        if not res.get("success") or not pdf or not os.path.exists(pdf):
            return self.fail(2, name, f"reload print failed: {res.get('pdf_status') or res.get('error')}")
        ident, counts, reported, exceeds, scope, window = self._identify(pdf, a["start"], a["end"], a["count"])
        if exceeds or (counts.get("unique") != a["count"] and ident.get("serials", {}).get("unique") != a["count"]):
            return self.fail(2, name, f"reload PDF does not match known count {a['count']}: {counts}",
                             {"ident": ident, "counts": counts})
        over = self._over_step_budget(2)
        detail = {
            "finding": "RELOAD_PRINT_OK_SAME_SESSION",
            "new_captcha_needed_guess": new_captcha_needed if "new_captcha_needed" in dir() else None,
            "portal_record_count": res.get("portal_record_count"),
            "identity": ident, "counts": counts,
            "step_hits": self._step_hits(),
        }
        sanitised = reload_html if "reload_html" in dir() else None
        if over:
            return self.fail(2, name, over, detail, sanitised)
        self.record_step(2, name, "PASS", detail, sanitised)
        self._step2_finding = "RELOAD_PRINT_OK_SAME_SESSION"
        return 0

    def step3_sensible(self) -> bool:
        """Step 0 respected the window, and steps 1 and 2 were unambiguous."""
        if self.stopped_at:
            return False
        s0 = next((s for s in self.steps if s["step"] == 0), None)
        s1 = next((s for s in self.steps if s["step"] == 1), None)
        s2 = next((s for s in self.steps if s["step"] == 2), None)
        if not s0 or not s1 or not s2:
            return False
        if s0["status"] != "PASS" or s1["status"] != "PASS" or s2["status"] != "PASS":
            return False
        f0 = (s0.get("detail") or {}).get("finding")
        if f0 != "WINDOW_RESPECTED":
            return False
        f1 = (s1.get("detail") or {}).get("finding")
        f2 = (s2.get("detail") or {}).get("finding")
        return f1 in ("H1_FIRST_SEARCH_PINNING", "LAST_SEARCH_PRINTED") and f2 in (
            "RELOAD_PRINT_OK_SAME_SESSION", "RELOAD_REQUIRES_NEW_CAPTCHA",
        )

    def step3(self) -> int:
        name = "full_1579"
        write_json(self.out / "steps" / "3_full_1579" / "expected.json", self.expected["steps"]["3_full_1579"])
        if not self.live:
            self.record_step(3, name, "DRY_RUN", {"expected": self.expected["steps"]["3_full_1579"],
                                                   "would_run": "only if steps 1 and 2 behaved sensibly"})
            return 0
        if not self.step3_sensible():
            s0 = next((s for s in self.steps if s["step"] == 0), None)
            f0 = (s0.get("detail") or {}).get("finding") if s0 else None
            if f0 == "PRINT_IGNORES_WINDOW":
                reason = ("step 0 found PRINT_IGNORES_WINDOW; skipping the full 1579 run "
                          "(splitting would not shrink a print that ignores the date window)")
            else:
                reason = "step 0 did not report WINDOW_RESPECTED, or steps 1 and 2 did not both behave sensibly; full 1579 run not started"
            self.record_step(3, name, "SKIPPED", {
                "reason": reason,
                "step0_finding": f0,
                "stopped_at": self.stopped_at,
            })
            return 0
        import subprocess
        self._mark_step_start(3)
        run_out = self.out / "steps" / "3_full_1579" / "pipeline"
        run_out.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable, str(ROOT / "run_scrutiny_pipeline.py"),
            "--doc", "1579", "--year", "2021",
            "--sro", SRO_NAME, "--sro_id", SRO_ID,
            "--district_id", DISTRICT_ID,
            "--fetch-mode", "direct",
            "--ec-max-searches", "12",
            "--output_dir", str(run_out),
            "--no_browser",
        ]
        log_path = self.out / "steps" / "3_full_1579" / "pipeline_stdout.txt"
        print("Starting full 1579 run:", " ".join(cmd))
        try:
            with open(log_path, "w", encoding="utf-8") as fp:
                proc = subprocess.run(cmd, cwd=str(ROOT), stdout=fp, stderr=subprocess.STDOUT, check=False)
        except Exception as e:
            return self.fail(3, name, f"pipeline raised: {e}", {"trace": traceback.format_exc()})
        # The pipeline writes its own ledger under run_out; use that for the step budget.
        pipe_ledgers = list(run_out.rglob("ec_request_ledger.json"))
        pipe_snap = None
        if pipe_ledgers:
            try:
                pipe_snap = json.loads(pipe_ledgers[0].read_text(encoding="utf-8"))
            except Exception:
                pipe_snap = {"path": str(pipe_ledgers[0]), "error": "unreadable"}
        pipe_total = None
        if isinstance(pipe_snap, dict):
            pipe_total = pipe_snap.get("total") or (pipe_snap.get("hits") or {}).get("total")
            if pipe_total is None and "by_category" in pipe_snap:
                try:
                    pipe_total = sum(int(v) for v in (pipe_snap.get("by_category") or {}).values())
                except Exception:
                    pass
        detail = {"cmd": cmd, "returncode": proc.returncode, "log": str(log_path),
                  "pipeline_ledger": str(pipe_ledgers[0]) if pipe_ledgers else None,
                  "pipeline_hits": pipe_total, "step_hits": self._step_hits()}
        if proc.returncode != 0:
            return self.fail(3, name, f"pipeline exited {proc.returncode}", detail)
        if isinstance(pipe_total, int) and pipe_total > STEP_BUDGETS[3]:
            return self.fail(3, name, f"step 3 pipeline hit budget exceeded: {pipe_total} > {STEP_BUDGETS[3]}", detail)
        over = self._over_step_budget(3)
        if over:
            return self.fail(3, name, over, detail)
        self.record_step(3, name, "PASS", detail)
        return 0



def mirror_manual_plan() -> Dict[str, Any]:
    """Describe the single-row manual-fill query. Never hits the portal."""
    q = dict(MIRROR_MANUAL)
    return {
        "experiment": q["label"],
        "live_requires": ["--go", "AI_LEGAL_EC_LIVE_EXPERIMENT=1"],
        "hit_budget": q["hit_budget"],
        "query": {
            "sro_name": q["sro_name"],
            "village": q["village"],
            "survey_no": q["survey_no"],
            "subdivision_no": q["subdivision_no"],
            "date_start": q["date_start"],
            "date_end": q["date_end"],
            "search_mode": "SURVEY_WISE",
            "notes": (
                "Single village as typed (no automatic K-Abishekapuram variant), "
                "bare survey 173 with a blank subdivision, dates 01-Nov-2005 to "
                "30-Nov-2026. Isolation test only — not the 4-step 1579 experiment."
            ),
        },
    }


def run_mirror_manual(out: Path, live: bool) -> int:
    """Dry-run by default. Live path requires the same dual gate as the 1579 script."""
    out.mkdir(parents=True, exist_ok=True)
    plan = mirror_manual_plan()
    plan["live"] = bool(live)
    write_json(out / "mirror_manual_plan.json", plan)
    print(f"Output: {out}")
    print(f"Live: {live}")
    print(f"Mirror-manual hit budget: {MIRROR_MANUAL_BUDGET}")
    print("Plan written to", out / "mirror_manual_plan.json")
    if not live:
        write_json(out / "summary.json", {
            "experiment": plan["experiment"],
            "live": False,
            "status": "DRY_RUN",
            "hit_budget": MIRROR_MANUAL_BUDGET,
            "query": plan["query"],
        })
        (out / "summary.txt").write_text(
            "mirror-manual DRY_RUN (no portal calls).\n"
            f"Query: {plan['query']['village']}, survey {plan['query']['survey_no']}, "
            f"subdiv blank, {plan['query']['date_start']} to {plan['query']['date_end']}, "
            f"{plan['query']['sro_name']}. Budget {MIRROR_MANUAL_BUDGET}.\n"
            "Pass --go and set AI_LEGAL_EC_LIVE_EXPERIMENT=1 to run against the portal.\n",
            encoding="utf-8",
        )
        print("Dry-run only. Pass --go and set AI_LEGAL_EC_LIVE_EXPERIMENT=1 to run against the portal.")
        return 0

    from ec_request_ledger import RequestLedger, default_ledger_path
    from ec_portal_client import ECPortalClient
    from ec_timing import sleep_jitter
    from engine_a_core import EngineACore

    q = MIRROR_MANUAL
    ledger = RequestLedger(default_ledger_path(str(ROOT / "output")))
    hits = {"n": 0}

    def hook(cat, n=1):
        hits["n"] += int(n or 1)
        try:
            snap = ledger.record(cat, n)
            if hits["n"] >= MIRROR_MANUAL_BUDGET or not ledger.can_afford(1):
                EngineACore.mark_daily_limit()
            return snap
        except Exception:
            return None

    def log(m):
        print(m)

    if not ledger.can_afford(1):
        write_json(out / "summary.json", {
            "experiment": plan["experiment"], "live": True,
            "status": "REFUSED", "error": "BUDGET_EXHAUSTED",
            "hit_budget": MIRROR_MANUAL_BUDGET,
        })
        print("Mirror-manual refused: request ledger cannot afford a session.")
        return 1

    with StayAwake():
        sleep_jitter()
        session = ECPortalClient.create_session()
        health = ECPortalClient.health_get(session, log_callback=log)
        if not health.get("ok"):
            write_json(out / "summary.json", {
                "experiment": plan["experiment"], "live": True,
                "status": "INCONCLUSIVE", "error": "portal health failed",
                "health": health, "hits_used": hits["n"],
            })
            return 1
        # One init attempt: a 5-hit budget cannot afford three full auto captcha cycles.
        ss = ECPortalClient.init_ec_session(session, log_callback=log, max_attempts=1, ledger=ledger)
        try:
            hook("session")
        except Exception:
            pass
        sro = ECPortalClient.resolve_sro_hierarchy(q["sro_name"], return_details=True)
        sro_info = sro[0] if isinstance(sro, tuple) else (sro or {})
        sro_info.setdefault("sro_id", q["sro_id"])
        sro_info.setdefault("sro_name", q["sro_name"])
        sro_info.setdefault("district_id", q["district_id"])
        # Single village as typed — no automatic K-Abishekapuram variant in this isolation test.
        # Official matcher kwargs are sro_id + deed_villages (not sro_info / village_names).
        matched = ECPortalClient.match_villages_with_dual_registry(
            session=session, csrf_token=ss["csrf_token"],
            sro_id=sro_info.get("sro_id") or q["sro_id"],
            deed_villages=[q["village"]], log_callback=log,
        )
        villages = matched.get("matched_villages") or []
        if not villages:
            write_json(out / "summary.json", {
                "experiment": plan["experiment"], "live": True,
                "status": "FAILED", "error": "village not matched",
                "matched": {k: matched.get(k) for k in ("unresolved_villages",) if k in (matched or {})},
                "hits_used": hits["n"],
            })
            print("Mirror-manual failed: village not matched.")
            return 1
        vid, vname = villages[0]
        items = [{
            "village_id": str(vid), "village_name": vname,
            "survey_no": q["survey_no"], "subdivision_no": q["subdivision_no"],
        }]
        if hits["n"] >= MIRROR_MANUAL_BUDGET:
            write_json(out / "summary.json", {
                "experiment": plan["experiment"], "live": True,
                "status": "REFUSED", "error": "hit budget exhausted before search",
                "hits_used": hits["n"], "hit_budget": MIRROR_MANUAL_BUDGET,
            })
            return 1
        out_pdf = str(out / "mirror_manual_EC.pdf")
        res = ECPortalClient.execute_ec_search(
            session=session,
            auth_token=ss["auth_token"],
            csrf_token=ss["csrf_token"],
            captcha_code=ss["captcha_code"],
            sro_info=sro_info,
            survey_items=items,
            start_date=q["date_start"],
            end_date=q["date_end"],
            output_pdf_path=out_pdf,
            base_form_fields=ss.get("base_form_fields"),
            log_callback=log,
            max_records=190,
            count_only=False,
            print_attempts=1,
            rejected_pdf_dir=str(out / "rejected"),
            request_hook=hook,
        )
        slim = {k: (res or {}).get(k) for k in (
            "success", "nil", "pdf_status", "portal_record_count",
            "entries_found", "overflow", "split_needed", "transient", "error",
        )}
        status = "PASS" if (res or {}).get("success") else "FAILED"
        write_json(out / "summary.json", {
            "experiment": plan["experiment"],
            "live": True,
            "status": status,
            "hit_budget": MIRROR_MANUAL_BUDGET,
            "hits_used": hits["n"],
            "query": plan["query"],
            "result": slim,
        })
        return 0 if status == "PASS" else 1


def parse_window(values, default: dict) -> dict:
    if not values:
        return dict(default)
    start, end, count = values
    return {"start": start, "end": end, "count": int(count), "source": "CLI override"}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--go", action="store_true", help="Enable live portal calls (also needs AI_LEGAL_EC_LIVE_EXPERIMENT=1)")
    p.add_argument("--out", default="", help="Output folder (default output/ec_live_experiment_<timestamp>)")
    p.add_argument("--window-a", nargs=3, metavar=("START", "END", "COUNT"),
                   help="Override window A (default 01-Jan-1975 15-Dec-2000 83)")
    p.add_argument("--window-b", nargs=3, metavar=("START", "END", "COUNT"),
                   help="Override window B (default 16-Dec-2000 30-Nov-2026 123)")
    p.add_argument("--mirror-manual", action="store_true",
                   help="Single-row query matching the manual Survey Wise fill "
                        "(Ward -AG, survey 173, blank subdiv, 01-Nov-2005..30-Nov-2026, "
                        "Trichy Joint 1). Dry-run by default.")
    args = p.parse_args(argv)

    live = bool(args.go) and os.environ.get("AI_LEGAL_EC_LIVE_EXPERIMENT") == "1"
    if args.go and not live:
        print("Refusing to run live: --go was set but AI_LEGAL_EC_LIVE_EXPERIMENT is not 1.", file=sys.stderr)
        return 2

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    default_name = "mirror_manual_ward_ag_173_" + ts if args.mirror_manual else f"ec_live_experiment_{ts}"
    out = Path(args.out) if args.out else (ROOT / "output" / default_name)
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    if args.mirror_manual:
        return run_mirror_manual(out, live)

    windows = {"A": parse_window(args.window_a, WINDOW_A), "B": parse_window(args.window_b, WINDOW_B)}
    exp = Experiment(out, windows, live)
    print(f"Output: {out}")
    print(f"Live: {live}")
    print(f"Total hit budget: {TOTAL_BUDGET}")
    print("Expected outcomes written to", out / "expected_outcomes.json")

    if not live:
        # Dry-run: record every step as DRY_RUN, write the summary, exit 0.
        exp.step0()
        exp.step1()
        exp.step2()
        exp.step3()
        exp.write_summary()
        print("Dry-run only. Pass --go and set AI_LEGAL_EC_LIVE_EXPERIMENT=1 to run against the portal.")
        return 0

    exp._init_live_clients()
    with StayAwake():
        rc = exp.step0()
        if rc:
            return rc
        rc = exp.step1()
        if rc:
            return rc
        rc = exp.step2()
        if rc:
            return rc
        rc = exp.step3()
        exp.write_summary()
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
