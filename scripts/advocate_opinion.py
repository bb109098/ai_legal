#!/usr/bin/env python3
"""Post-run advocate opinion tooling (no Engines A/B/C re-run).

Examples:
  python scripts/advocate_opinion.py --run_dir path/to/run
  python scripts/advocate_opinion.py --run_dir path/to/run --call-llm
  python scripts/advocate_opinion.py --run_dir path/to/run --from-json opinion.json
  python scripts/advocate_opinion.py --run_dir path/to/run --write-fetch-commands
  python scripts/advocate_opinion.py --run_dir path/to/run --organize-layout
  python scripts/advocate_opinion.py --run_dir path/to/run --purge-debug --days 14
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

from engines.engine_d.build_advocate_opinion_pack import (  # noqa: E402
    ADVOCATE_PACK_DIR_NAME,
    build_advocate_opinion_pack,
)
from engines.engine_d.call_llm_reasoned_report import call_llm_advocate_opinion  # noqa: E402
from engines.engine_d.fetch_missing_deed import (  # noqa: E402
    dry_run_fetch_command,
    write_fetch_commands_file,
)
from engines.engine_d.render_advocate_opinion import render_advocate_opinion_html  # noqa: E402
from engines.engine_d.run_layout import organize_final_output, purge_debug_duplicates  # noqa: E402
from engines.engine_d.validate_advocate_opinion import validate_advocate_opinion  # noqa: E402


def _write_opinion(run_dir: Path, obj: dict) -> tuple[Path, Path]:
    final = run_dir / "FINAL_OUTPUT"
    final.mkdir(parents=True, exist_ok=True)
    json_path = final / "Advocate_Opinion.json"
    html_path = final / "Advocate_Opinion.html"
    # Strip nothing from JSON; HTML omits internal_notes
    json_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pack_input_path = final / ADVOCATE_PACK_DIR_NAME / "01_INPUT.json"
    target_doc = ""
    sro = ""
    if pack_input_path.is_file():
        inp = json.loads(pack_input_path.read_text(encoding="utf-8"))
        target_doc = str((inp.get("target") or {}).get("document_id") or "")
        sro = str((inp.get("target") or {}).get("sro_name") or "")
    ref = f"PTSR/{(target_doc or 'OPINION').replace('/', '-')}"
    doc_line = ""
    if target_doc:
        parts = target_doc.split("/")
        doc_line = f"Document {parts[0]} of {parts[1]}" if len(parts) == 2 else target_doc
        if sro:
            doc_line = f"{doc_line} · {sro}"
    html = render_advocate_opinion_html(obj, ref_no=ref, doc_line=doc_line)
    html_path.write_text(html, encoding="utf-8")
    organize_final_output(run_dir)
    return json_path, html_path


def _zip_pack(pack_dir: Path) -> Path:
    zip_path = pack_dir.parent / "Advocate_Opinion_Pack.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pack_dir.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=str(Path(ADVOCATE_PACK_DIR_NAME) / p.relative_to(pack_dir)))
    return zip_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Advocate opinion pack / letter (post-run).")
    ap.add_argument("--run_dir", required=True)
    ap.add_argument("--call-llm", action="store_true",
                    help="Call LLM API if AI_LEGAL_LLM_API_KEY is set (uses pack prompt+input)")
    ap.add_argument("--from-json", help="Validate+render advocate opinion JSON")
    ap.add_argument("--write-fetch-commands", action="store_true",
                    help="If opinion written, also write pending_fetch_commands.json")
    ap.add_argument("--dry-run-fetches", action="store_true",
                    help="Dry-run fetch commands from pending_fetch_commands.json")
    ap.add_argument("--organize-layout", action="store_true")
    ap.add_argument("--purge-debug", action="store_true")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--execute-purge", action="store_true", help="Actually delete (default dry-run)")
    ap.add_argument("--no-zip", action="store_true")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        print(f"[!] run_dir not found: {run_dir}", file=sys.stderr)
        return 2

    pack_dir = build_advocate_opinion_pack(run_dir)
    print(f"[+] Advocate Opinion Pack -> {pack_dir}")
    if not args.no_zip:
        print(f"[+] Pack zip -> {_zip_pack(pack_dir)}")

    pack_input = json.loads((pack_dir / "01_INPUT.json").read_text(encoding="utf-8"))
    system_prompt = (pack_dir / "00_SYSTEM_PROMPT.md").read_text(encoding="utf-8")

    if args.call_llm:
        try:
            obj, _raw = call_llm_advocate_opinion(
                system_prompt=system_prompt, review_input=pack_input
            )
        except Exception as e:  # noqa: BLE001
            print(f"[!] LLM call failed: {e}", file=sys.stderr)
            return 5
        jp, hp = _write_opinion(run_dir, obj)
        print(f"[+] Advocate Opinion JSON -> {jp}")
        print(f"[+] Advocate Opinion HTML -> {hp}")
        if args.write_fetch_commands:
            cmds = list(obj.get("fetch_commands") or [])
            path = write_fetch_commands_file(run_dir, cmds)
            print(f"[+] Pending fetch commands -> {path} ({len(cmds)})")
        return 0

    if args.from_json:
        raw = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        obj, errors = validate_advocate_opinion(raw, pack_input=pack_input)
        if errors:
            print("[!] validation failed:", file=sys.stderr)
            for e in errors:
                print(f"    - {e}", file=sys.stderr)
            return 3
        jp, hp = _write_opinion(run_dir, obj)
        print(f"[+] Advocate Opinion JSON -> {jp}")
        print(f"[+] Advocate Opinion HTML -> {hp}")
        if args.write_fetch_commands:
            cmds = list(obj.get("fetch_commands") or [])
            path = write_fetch_commands_file(run_dir, cmds)
            print(f"[+] Pending fetch commands -> {path} ({len(cmds)})")
        return 0

    if args.dry_run_fetches:
        pending = run_dir / "FINAL_OUTPUT" / "pending_fetch_commands.json"
        if not pending.is_file():
            print("[!] no pending_fetch_commands.json", file=sys.stderr)
            return 4
        data = json.loads(pending.read_text(encoding="utf-8"))
        for i, cmd in enumerate(data.get("commands") or []):
            preview = dry_run_fetch_command(cmd)
            print(f"[{i}] ok={preview['ok']} would_fetch={preview.get('would_fetch')}")
        return 0

    if args.organize_layout:
        print(organize_final_output(run_dir))
    if args.purge_debug:
        print(purge_debug_duplicates(run_dir, older_than_days=args.days, dry_run=not args.execute_purge))

    print("[i] Pack ready. Pass --call-llm with AI_LEGAL_LLM_API_KEY, or --from-json <advocate.json>.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
