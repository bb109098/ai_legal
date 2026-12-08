#!/usr/bin/env python3
"""Post-run LLM reasoned report tooling (does not touch Engines A/B/C).

Examples:
  python scripts/llm_reasoned_report.py --run_dir path/to/run
  python scripts/llm_reasoned_report.py --run_dir path/to/run --call-llm
  python scripts/llm_reasoned_report.py --run_dir path/to/run --from-json model_out.json
"""
from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from engines.engine_d.build_llm_review_pack import (  # noqa: E402
    PACK_DIR_NAME,
    build_llm_review_pack,
)
from engines.engine_d.call_llm_reasoned_report import call_llm_reasoned_report  # noqa: E402
from engines.engine_d.render_llm_reasoned_report import (  # noqa: E402
    render_llm_reasoned_report_html,
)
from engines.engine_d.validate_llm_reasoned_report import (  # noqa: E402
    validate_llm_reasoned_report,
)


def _write_report(run_dir: Path, obj: dict) -> tuple[Path, Path]:
    final = run_dir / "FINAL_OUTPUT"
    final.mkdir(parents=True, exist_ok=True)
    json_path = final / "LLM_Reasoned_Report.json"
    html_path = final / "LLM_Reasoned_Report.html"
    json_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    target = (obj.get("title_chain") or [{}])
    target_doc = ""
    if isinstance(target, list) and target and isinstance(target[-1], dict):
        target_doc = str(target[-1].get("document_id") or "")
    # Prefer last chain doc; fall back to pack input target if present
    pack_input_path = final / PACK_DIR_NAME / "01_INPUT.json"
    if pack_input_path.is_file():
        inp = json.loads(pack_input_path.read_text(encoding="utf-8"))
        target_doc = (inp.get("target") or {}).get("document_id") or target_doc
    html = render_llm_reasoned_report_html(obj, run_label=run_dir.name, target_doc=target_doc)
    html_path.write_text(html, encoding="utf-8")
    return json_path, html_path


def _zip_pack(pack_dir: Path) -> Path:
    zip_path = pack_dir.parent / "LLM_Review_Pack.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pack_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path(PACK_DIR_NAME) / p.relative_to(pack_dir)))
    return zip_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build LLM review pack / reasoned report (post-run only).")
    ap.add_argument("--run_dir", required=True, help="Completed Engine C run directory")
    ap.add_argument("--call-llm", action="store_true", help="Call LLM API if AI_LEGAL_LLM_API_KEY is set")
    ap.add_argument("--from-json", help="Validate+render an existing model JSON file instead of calling the API")
    ap.add_argument("--no-zip", action="store_true", help="Do not write LLM_Review_Pack.zip")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        print(f"[!] run_dir not found: {run_dir}", file=sys.stderr)
        return 2

    pack_dir = build_llm_review_pack(run_dir)
    print(f"[+] LLM Review Pack -> {pack_dir}")
    if not args.no_zip:
        zp = _zip_pack(pack_dir)
        print(f"[+] Pack zip -> {zp}")

    pack_input = json.loads((pack_dir / "01_INPUT.json").read_text(encoding="utf-8"))
    system_prompt = (pack_dir / "00_SYSTEM_PROMPT.md").read_text(encoding="utf-8")

    if args.from_json:
        raw_path = Path(args.from_json)
        raw_obj = json.loads(raw_path.read_text(encoding="utf-8"))
        obj, errors = validate_llm_reasoned_report(raw_obj, pack_input=pack_input)
        if errors:
            print("[!] validation failed:", file=sys.stderr)
            for e in errors:
                print(f"    - {e}", file=sys.stderr)
            return 3
        jp, hp = _write_report(run_dir, obj)
        print(f"[+] LLM Reasoned Report JSON -> {jp}")
        print(f"[+] LLM Reasoned Report HTML -> {hp}")
        return 0

    if args.call_llm:
        try:
            obj, _raw = call_llm_reasoned_report(
                system_prompt=system_prompt,
                review_input=pack_input,
            )
        except Exception as e:
            print(f"[!] LLM call failed: {e}", file=sys.stderr)
            return 4
        jp, hp = _write_report(run_dir, obj)
        print(f"[+] LLM Reasoned Report JSON -> {jp}")
        print(f"[+] LLM Reasoned Report HTML -> {hp}")
        return 0

    print("[i] Pack ready. Pass --call-llm with AI_LEGAL_LLM_API_KEY, or --from-json <model.json>.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
