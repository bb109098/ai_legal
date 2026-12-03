"""Shared test configuration: put the three engine directories on sys.path exactly the way
run_scrutiny_pipeline.py does, and provide a loader for the pre-fix (baseline) modules so
regression tests can prove benchmark behaviour is unchanged."""
import os
# Tests must never wait for the live print backoff (30s / 2m / 5m / 10m).
os.environ.setdefault("AI_LEGAL_EC_PRINT_BACKOFF_S", "0")
os.environ.setdefault("AI_LEGAL_EC_JITTER_S", "0")
os.environ.setdefault("AI_LEGAL_EC_SKIP_HEALTH", "1")
# Tests must never wait for the REST document cooldown / retry pause.
os.environ.setdefault("AI_LEGAL_DOC_REST_COOLDOWN_S", "0")
os.environ.setdefault("AI_LEGAL_DOC_REST_JITTER_S", "0")
os.environ.setdefault("AI_LEGAL_DOC_REST_RETRY_WAIT_S", "0")
os.environ.setdefault("AI_LEGAL_EC_REST_COOLDOWN_S", "0")
os.environ.setdefault("AI_LEGAL_EC_REST_COOLDOWN_JITTER_S", "0")
# Device window cache must not leak across tests (same SRO/village/survey fixtures).
os.environ.setdefault("AI_LEGAL_EC_WINDOW_CACHE", "0")
import sys
import subprocess
import importlib.util
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in [os.path.join(ROOT, "engines"), os.path.join(ROOT, "engines", "engine_c"), os.path.join(ROOT, "engines", "engine_b"),
          os.path.join(ROOT, "engines", "engine_a"), os.path.join(ROOT, "data"), ROOT]:
    if p not in sys.path:
        sys.path.insert(0, p)

# Commit the fixes were developed against (pre-fix behaviour reference).
BASELINE_COMMIT = os.environ.get("AI_LEGAL_BASELINE_COMMIT", "a8f583b")


def load_baseline_module(rel_path: str, module_name: str):
    """Imports the pre-fix version of a repository file from git, or skips the test."""
    try:
        src = subprocess.run(["git", "-C", ROOT, "show", f"{BASELINE_COMMIT}:{rel_path}"],
                             check=True, capture_output=True).stdout
    except Exception:
        pytest.skip(f"baseline {BASELINE_COMMIT}:{rel_path} unavailable (no git history)")
    tmp_dir = tempfile.mkdtemp(prefix="ai_legal_baseline_")
    path = os.path.join(tmp_dir, f"{module_name}.py")
    with open(path, "wb") as fh:
        fh.write(src)
    spec = importlib.util.spec_from_file_location(module_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def benchmark_extractions():
    import json
    with open(os.path.join(ROOT, "data", "batch_audit_results.json"), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(autouse=True)
def _no_live_portal_calls(monkeypatch):
    """The REST transport is the only code that talks to the live TNREGINET REST API; tests inject their own
    transport and must never reach it. Fails loudly instead of spending a real daily-limit request."""
    import ec_rest_http

    def _blocked(self, url, body, headers):
        raise AssertionError("test attempted a LIVE TNREGINET REST call; inject a fake transport")

    monkeypatch.setattr(ec_rest_http.RequestsTransport, "__call__", _blocked)


@pytest.fixture(autouse=True)
def _isolate_sro_history(tmp_path, monkeypatch):
    """Keep device-local sro_history.json out of the repo and isolated per test."""
    monkeypatch.setenv("AI_LEGAL_SRO_HISTORY", str(tmp_path / "sro_history.json"))


@pytest.fixture(autouse=True)
def _isolate_captcha_stats(tmp_path, monkeypatch):
    """Captcha attempt stats / learned charset must never touch (or read) the real data/ folder."""
    monkeypatch.setenv("AI_LEGAL_CAPTCHA_STATS", str(tmp_path / "captcha_stats.jsonl"))
    for k in ("AI_LEGAL_CAPTCHA_CHARSET", "AI_LEGAL_CAPTCHA_LENGTH", "AI_LEGAL_CAPTCHA_COLLECT",
              "AI_LEGAL_CAPTCHA_MIN_CHAR_CONF", "AI_LEGAL_CAPTCHA_MIN_MEAN_CONF", "AI_LEGAL_CAPTCHA_MIN_AGREEMENT"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def _legacy_window_print_scope(monkeypatch):
    """Legacy count-first tests model a portal that honours the date window. The production default is
    print scope 'full_period' (log section 31); tests that exercise it set the env var themselves."""
    monkeypatch.setenv("AI_LEGAL_EC_PRINT_SCOPE", "window")
