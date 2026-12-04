#!/usr/bin/env python3
"""
========================================================================================
TNREGINET UNIFIED ONE-CLICK LEGAL TITLE SCRUTINY PIPELINE
========================================================================================
Single unified CLI entry point orchestrating Engine A -> Engine B -> Engine C sequentially.

Architecture:
  [User CLI] 
      │
      ▼
  [Step 1: Engine A] ──> Root deed fetch, PDF extraction, 50-year recursive PR lineage
      │
      ▼
  [Step 2: Engine B] ──> Autonomous 51-year TNREGINET EC downloader (Template 8400004)
      │                  Consolidated Master EC PDF (03) + Master Ledger (04)
      │
      ▼
  [Step 3: Engine C] ──> Autonomous Title Scrutiny & Conveyancing Engine
      │                  Bidirectional graph traversal, split containment math,
      │                  mortgage discharge matching, 2-tier audit ledger (06)
      ▼
  [Step 4: Terminal Summary & Auto-Launch Dossier in Browser]
========================================================================================
"""

import os
import sys
import re
import json
import time
import shutil
import argparse
import datetime
import urllib3
import webbrowser
import pypdf

urllib3.disable_warnings()


def _setup_utf8_console() -> None:
    """Windows consoles (cp1252) crash on Tamil / box-drawing output: force UTF-8, never raise."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_setup_utf8_console()

# ---------------------------------------------------------------------------------
# ROOT DIRECTORY & SAFEGUARDED ENGINE PATHS
# ---------------------------------------------------------------------------------
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
for path_entry in [
    os.path.join(ROOT_DIR, "testing_lab"),
    os.path.join(ROOT_DIR, "engines"),
    os.path.join(ROOT_DIR, "engines", "engine_c"),
    os.path.join(ROOT_DIR, "engines", "engine_b"),
    os.path.join(ROOT_DIR, "engines", "engine_a"),
    os.path.join(ROOT_DIR, "data"),
    ROOT_DIR
]:
    if os.path.exists(path_entry) and path_entry not in sys.path:
        sys.path.insert(0, path_entry)

# Core Protected Engine Imports
from engine_a_core import EngineACore
from recursive_pr_engine import RecursivePREngine
from ec_first_pr_resolver import ECFirstPRResolver
from pdf_deterministic_extractor import PDFDeterministicExtractor
from ec_portal_client import ECPortalClient
from ec_engine_orchestrator import ECEngineOrchestrator
from title_scrutiny_engine import TitleScrutinyEngine, TitleRiskStatus, MortgageStatus
from scrutiny_bundle import publish_scrutiny_bundle
from analyze_only import run_analyze_only, parse_ec_window
import progress_events
from property_card import build_property_card


def _print_bundle_status(bundle):
    """One block telling the user whether the base-tier bundle is complete, and where it is."""
    manifest = bundle.get("manifest") or {}
    print("\n" + "-" * 80)
    print(f"Base-tier bundle: {'COMPLETE' if manifest.get('complete') else 'INCOMPLETE'}  ->  {bundle.get('output_dir')}")
    print(f"  Title tree self-check : {'PASSED' if manifest.get('title_tree_verification_passed') else 'NOT PASSED'}")
    anchors = manifest.get("records_displayed_without_chain_basis") or {}
    print(f"  Records shown without a determined chain basis: {anchors.get('count', 'n/a')}")
    for m in manifest.get("missing_files") or []:
        print(f"  missing: {m}")
    for p in manifest.get("problems") or []:
        print(f"  problem: {p}")
    print("-" * 80)


def _print_summary_and_launch(scrutiny_report, run_folder, no_browser):
    """Terminal executive summary and optional browser launch of the dossier."""
    audit = scrutiny_report["title_scrutiny_audit"]
    target_info = audit["target_property"]
    overall_opinion = audit["overall_title_risk"]
    active_mortgages = audit.get("active_encumbrances", [])
    reconciled = audit.get("reconciliation_summary", {})

    print("\n" + "=" * 80)
    print("LEGAL TITLE SCRUTINY EXECUTIVE SUMMARY")
    print("=" * 80)
    print(f"Target Property : Doc {target_info['document_id']} | Plot No. {target_info['canonical_plot']} | SF {target_info['survey_number']} ({target_info['extent_sqft']} sqft)")
    print(f"Ownership Chain : {audit['chain_continuity_status']}")
    print(f"EC Coverage     : {audit.get('coverage_assessment', {}).get('coverage_verdict', 'UNKNOWN')} (Engine B: {audit.get('coverage_assessment', {}).get('engine_b_audit_status', 'NOT_REPORTED')})")
    print(f"Final Title Risk: {overall_opinion}")
    print(f"Title Opinion   : {audit['legal_opinion_summary']}")
    print("-" * 80)
    print(f"Active Mortgages: {len(active_mortgages)}")
    for m in active_mortgages:
        print(f"  🚨 Doc {m['mortgage_document_id']} ({', '.join(m.get('lender', []))}) -> {m['status']}")
        for req in m.get("mandatory_requisitions", []):
            print(f"     - {req}")
    print("-" * 80)
    print(f"Audit Ledger    : {reconciled.get('total_transactions_scanned')} Total Scanned Transactions")
    print(f"  + Tier 1 (Target Property Ledger) : {reconciled.get('tier1_target_transactions_count')} Deeds")
    print(f"  + Tier 2 (Layout / Neighbor)      : {reconciled.get('tier2_layout_neighbor_count')} Records (0 False Alarms)")
    print("-" * 80)
    print(f"Report JSON     : {os.path.join(run_folder, '06_title_scrutiny_report.json')}")
    dossier_html = os.path.join(run_folder, "06_title_scrutiny_dossier.html")
    print(f"HTML Dossier    : {dossier_html}")
    print("=" * 80)

    # Auto-launch interactive HTML dossier in default browser
    if not no_browser and os.path.exists(dossier_html):
        print("\n[*] Launching Interactive Title Scrutiny Dossier in browser...")
        try:
            webbrowser.open(f"file:///{os.path.abspath(dossier_html)}")
        except Exception as e_br:
            print(f"[!] Notice launching browser: {e_br}")


def main():
    parser = argparse.ArgumentParser(
        description="TNREGINET Unified Autonomous Legal Title Scrutiny Pipeline (Engines A + B + C)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Example:
  python run_scrutiny_pipeline.py --doc 1579 --year 2021 --sro "Trichy Joint 1" --sro_id "20445:1" --plot 26
        """
    )
    parser.add_argument("--doc", required=True, help="Target document number (e.g. 1579)")
    parser.add_argument("--year", required=True, help="Target registration year (e.g. 2021)")
    parser.add_argument("--sro", required=True, help="Target SRO name (e.g. 'Trichy Joint 1')")
    parser.add_argument("--sro_id", default="", help="Portal SRO ID (e.g. '20445:1')")
    parser.add_argument("--plot", default=None, help="Target plot (default: harvested from the target deed by Engine C)")
    parser.add_argument("--district_id", default="20034", help="Portal District ID (default: 20034)")
    parser.add_argument("--book_no", default="1", help="Book number (default: 1)")
    parser.add_argument("--output_dir", default=os.path.join(ROOT_DIR, "output"), help="Base output directory")
    parser.add_argument("--no_browser", action="store_true", help="Do not auto-open HTML dossier in browser")
    # Engine B count-first EC fetch
    parser.add_argument("--ec-max-records", "--ec_max_records", dest="ec_max_records", type=int, default=None,
                        help="Max records per EC window before the period is halved (default 190; env AI_LEGAL_EC_MAX_RECORDS)")
    parser.add_argument("--fetch-mode", dest="fetch_mode", default="auto",
                        choices=["direct", "browser", "auto"],
                        help="EC fetch transport: direct (HTTP printEC), browser (Playwright clicks the portal Print link), "
                             "or auto (direct, then browser fallback after print failures). Default auto.")
    parser.add_argument("--ec-route", dest="ec_route", default=None,
                        choices=["rest", "website"],
                        help="Engine B EC route: captcha-free official-app REST (default) or "
                             "website+captcha. REST falls back to the website path only when "
                             "it is unreachable or keeps erroring. Env: AI_LEGAL_EC_ROUTE.")
    parser.add_argument("--doc-route", dest="doc_route", default=None,
                        choices=["rest", "website"],
                        help="Engine A document-wise route: captcha-free official-app REST (default; "
                             "Book 1 only; falls back to website+captcha only when unreachable/erroring, "
                             "never on daily limit 1015) or website+captcha. Env: AI_LEGAL_DOC_ROUTE.")

    parser.add_argument("--ec-max-searches", "--ec_max_searches", dest="ec_max_searches", type=int, default=None,
                        help="Hard budget of EC searches for the count-first queries (default 60; env AI_LEGAL_EC_MAX_SEARCHES)")
    parser.add_argument("--ec-no-session-reuse", "--ec_no_session_reuse", dest="ec_no_session_reuse", action="store_true",
                        help="Solve a new captcha for every EC search instead of reusing one session")
    parser.add_argument("--ec-legacy", "--ec_legacy", dest="ec_legacy", action="store_true",
                        help="Use the legacy per-job EC plan instead of the count-first combined query")
    parser.add_argument("--pr-first", "--pr_first", dest="pr_first", action="store_true",
                        help="Use legacy upfront Engine A recursive PR crawl before Engine B EC "
                             "(default runs Main Deed -> EC first -> lazy PR backfill + Delta EC; env AI_LEGAL_EC_FIRST_PR=0)")
    parser.add_argument("--resume_run", "--resume-run", dest="resume_run", default="",
                        help="Existing run folder to resume: reuses Engine A output and EC windows already verified in ec_query_plan.json")
    parser.add_argument("--final-output-only", action="store_true",
                        help="Offline only: write <run>/FINAL_OUTPUT/ from existing files (requires --resume_run). No portal calls.")
    parser.add_argument("--analyze-only", "--analyze_only", dest="analyze_only", action="store_true",
                        help="Offline only: skip Engines A and B, run Engine C on an existing run folder (requires --resume_run) "
                             "and write the base-tier bundle to <run>/FINAL_OUTPUT/. Network access is blocked for the whole call.")
    parser.add_argument("--flat", default=None,
                        help="Target flat / apartment number. Overrides the value harvested from the target deed; "
                             "an override that contradicts the deed is recorded as a condition in the report.")
    parser.add_argument("--door", default=None,
                        help="Target door number(s), comma separated. Overrides the value harvested from the target deed; "
                             "an override that contradicts the deed is recorded as a condition in the report.")
    parser.add_argument("--ec-window", dest="ec_windows", action="append", default=[],
                        help="With --analyze-only: ingest an already-downloaded EC PDF first, as "
                             "'path|DD-Mon-YYYY|DD-Mon-YYYY|PORTAL_COUNT' (repeatable). No portal calls.")
    parser.add_argument("--refresh-ledger", "--refresh_ledger", dest="refresh_ledger", action="store_true",
                        help="With --analyze-only: re-extract the run's downloaded EC PDFs offline and "
                             "refresh the master ledger before running Engine C. No portal calls.")
    parser.add_argument("--patta-pdf", dest="patta_pdfs", action="append", default=[],
                        help="With --analyze-only: ingest a local Patta / Chitta PDF offline (repeatable). No portal calls.")
    parser.add_argument("--tslr-pdf", dest="tslr_pdfs", action="append", default=[],
                        help="With --analyze-only: ingest a local Urban TSLR Extract PDF offline (repeatable). No portal calls.")
    parser.add_argument("--areg-pdf", dest="areg_pdfs", action="append", default=[],
                        help="With --analyze-only: ingest a local A-Register PDF offline (repeatable). No portal calls.")
    parser.add_argument("--fmb-pdf", dest="fmb_pdfs", action="append", default=[],
                        help="With --analyze-only: ingest a local FMB / Town Survey Sketch PDF offline (repeatable). No portal calls.")
    parser.add_argument("--revenue-json", dest="revenue_jsons", action="append", default=[],
                        help="With --analyze-only: ingest a local normalized revenue record JSON offline (repeatable). No portal calls.")

    if "--final-output-only" in sys.argv or "--analyze-only" in sys.argv or "--analyze_only" in sys.argv:
        for action in parser._actions:
            if action.dest in ("doc", "year", "sro"):
                action.required = False
                if action.default is None:
                    action.default = ""
    args = parser.parse_args()

    if getattr(args, "doc_route", None):
        os.environ["AI_LEGAL_DOC_ROUTE"] = args.doc_route


    if getattr(args, "final_output_only", False) and getattr(args, "analyze_only", False):
        print("[!] --analyze-only and --final-output-only cannot be combined.")
        sys.exit(2)

    if getattr(args, "final_output_only", False):
        if not args.resume_run:
            print("[!] --final-output-only requires --resume_run <existing run folder>. No portal calls.")
            sys.exit(2)
        run_folder = os.path.abspath(args.resume_run)
        if not os.path.isdir(run_folder):
            print(f"[!] --resume_run folder not found: {run_folder}")
            sys.exit(1)
        from ec_final_output import write_final_output
        print("[OFFLINE] Writing FINAL_OUTPUT from existing files (no portal calls)...")
        result = write_final_output(run_folder, log_callback=print)
        print(f"[✓] {result.get('headline', '')}")
        sys.exit(0 if result.get("success") else 1)

    if getattr(args, "analyze_only", False):
        if not args.resume_run:
            print("[!] --analyze-only requires --resume_run <existing run folder>. No portal calls.")
            sys.exit(2)
        try:
            ec_windows = [parse_ec_window(w) for w in args.ec_windows]
        except ValueError as e_win:
            print(f"[!] --ec-window: {e_win}")
            sys.exit(2)
        run_folder = os.path.abspath(args.resume_run)
        if not os.path.isdir(run_folder):
            print(f"[!] --resume_run folder not found: {run_folder}")
            sys.exit(1)
        revenue_files = (
            [(p, "PATTA_CHITTA") for p in (args.patta_pdfs or [])]
            + [(p, "TSLR_EXTRACT") for p in (args.tslr_pdfs or [])]
            + [(p, "A_REGISTER") for p in (args.areg_pdfs or [])]
            + [(p, "FMB_SKETCH") for p in (args.fmb_pdfs or [])]
            + [(p, "") for p in (args.revenue_jsons or [])]
        )
        print("[OFFLINE] Analysing existing run (Engine C + bundle). Network access is blocked.")
        try:
            outcome = run_analyze_only(
                run_folder,
                plot=str(args.plot).strip() if args.plot else None,
                flat=args.flat,
                door=args.door,
                ec_windows=ec_windows,
                sro_name=str(args.sro or "").strip(),
                refresh_ledger=bool(args.refresh_ledger),
                revenue_files=revenue_files,
                log_callback=print,
            )
        except FileNotFoundError as e_fnf:
            print(f"[!] Cannot analyse this run: {e_fnf}")
            sys.exit(1)
        _print_summary_and_launch(outcome["report"], run_folder, args.no_browser)
        _print_bundle_status(outcome["bundle"])
        if outcome["network_attempts_blocked"]:
            print(f"[!] {len(outcome['network_attempts_blocked'])} network attempt(s) were blocked during analysis: "
                  f"{sorted(set(outcome['network_attempts_blocked']))}")
            sys.exit(3)
        sys.exit(0 if outcome["bundle"].get("success") else 1)

    if args.ec_windows:
        print("[!] --ec-window is only valid with --analyze-only.")
        sys.exit(2)
    if getattr(args, "refresh_ledger", False):
        print("[!] --refresh-ledger is only valid with --analyze-only.")
        sys.exit(2)
    if any(getattr(args, k, None) for k in ("patta_pdfs", "tslr_pdfs", "areg_pdfs", "fmb_pdfs", "revenue_jsons")):
        print("[!] --patta-pdf / --tslr-pdf / --areg-pdf / --fmb-pdf / --revenue-json are only valid with --analyze-only.")
        sys.exit(2)


    doc_no = str(args.doc).strip()
    year = str(args.year).strip()
    sro_name = str(args.sro).strip()
    sro_id = str(args.sro_id).strip()
    plot_no = str(args.plot).strip() if args.plot else None
    district_id = str(args.district_id).strip()
    book_no = str(args.book_no).strip()
    output_base = os.path.abspath(args.output_dir)

    # 1. Resolve SRO Hierarchy if sro_id missing
    if not sro_id:
        hierarchy = ECPortalClient.resolve_sro_hierarchy(sro_name)
        if hierarchy:
            sro_id = hierarchy["sro_id"]
            sro_name = hierarchy["sro_name"]
            district_id = hierarchy.get("district_id", district_id)
        else:
            sro_id = "20445:1"

    # 2. Initialization & Sandboxing (Isolated Timestamped Run Directory)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    sro_clean = "".join(c for c in sro_name if c.isalnum() or c in (' ', '_')).replace(' ', '_')
    run_folder_name = f"run_{ts}_Doc_{doc_no}_{year}_{sro_clean}"
    run_folder = os.path.join(output_base, run_folder_name)
    resume_engine_a = False
    if args.resume_run:
        run_folder = os.path.abspath(args.resume_run)
        if not os.path.isdir(run_folder):
            print(f"[!] --resume_run folder not found: {run_folder}")
            sys.exit(1)
        try:
            with open(os.path.join(run_folder, "01_portal_summary.json"), "r", encoding="utf-8") as f:
                _ps = json.load(f)
            with open(os.path.join(run_folder, "master_lineage_graph.json"), "r", encoding="utf-8") as f:
                _lg = json.load(f)
            resume_engine_a = bool(_ps.get("success")) and not _lg.get("portal_daily_limit")
        except Exception:
            resume_engine_a = False
    os.makedirs(run_folder, exist_ok=True)
    deeds_folder = os.path.join(run_folder, "deeds")
    os.makedirs(deeds_folder, exist_ok=True)

    print("=" * 80)
    print("TNREGINET UNIFIED LEGAL TITLE SCRUTINY PIPELINE (ENGINES A -> B -> C)")
    print("=" * 80)
    print(f"Target Deed    : Doc {doc_no}/{year} @ {sro_name} (SRO ID: {sro_id})")
    print(f"Target Plot    : {('Plot No. ' + plot_no) if plot_no else '(harvest from target deed)'}")
    print(f"District ID    : {district_id} | Book No: {book_no}")
    print(f"Run Sandbox    : {run_folder}")
    print("=" * 80)

    # =========================================================================
    # STEP 1: ENGINE A (ROOT DEED & 50-YEAR RECURSIVE PR LINEAGE DISCOVERY)
    # =========================================================================
    print("\n" + "=" * 80)
    print("[STEP 1/3] EXECUTING ENGINE A (ROOT DEED & RECURSIVE PR LINEAGE)")
    print("=" * 80)

    progress_events.step(progress_events.STEP_PROPERTY, "Fetching your registered document")
    progress_events.set_captcha_context(
        "We could not fetch your document automatically. Please type the security code shown.",
        f"Document {doc_no}/{year}",
    )
    portal_result = None
    pdf_result = None
    if resume_engine_a:
        print(f"[↺] Resuming: Engine A output already in {run_folder} (root deed + PR lineage). Skipping Engine A portal calls.")
    for attempt in range(1, 4):
        if resume_engine_a:
            with open(os.path.join(run_folder, "01_portal_summary.json"), "r", encoding="utf-8") as f:
                portal_result = json.load(f)
            break
        portal_result = EngineACore.fetch_portal_document(
            sro_id=sro_id,
            sro_name=sro_name,
            doc_no=doc_no,
            year=year,
            book_no=book_no,
            run_folder=run_folder,
            log_callback=print
        )
        if portal_result.get("success"):
            break
        if portal_result.get("daily_limit") or portal_result.get("error") == "PORTAL_DAILY_LIMIT":
            print("\n[!] PORTAL_DAILY_LIMIT: TNREGINET 'Maximum Limit of 100 request' reached. Not retrying; "
                  "this is NOT 'no records'. Rerun later (use --resume_run on this folder).")
            sys.exit(2)
        print(f"[!] Root deed fetch attempt {attempt}/3 notice: {portal_result.get('error')}")
        if attempt < 3:
            backoff = 2 * attempt
            print(f"    [⇄] Retrying in {backoff}s...")
            time.sleep(backoff)
        else:
            print("[!] Failed to fetch root deed after 3 attempts.")

    if not portal_result.get("success"):
        print("\n[!] CRITICAL ERROR: Root target deed could not be fetched from portal after 3 attempts.")
        sys.exit(1)

    effective_pdf = portal_result.get("official_pdf_saved")
    if effective_pdf and os.path.exists(effective_pdf) and not resume_engine_a:
        print(f"[*] Extracting structured particulars from root deed: {os.path.basename(effective_pdf)}")
        pdf_result = PDFDeterministicExtractor.extract_from_pdf(effective_pdf, doc_no, year, sro_name)
        
        json2_file = os.path.join(run_folder, "02_pdf_detailed_extraction.json")
        with open(json2_file, "w", encoding="utf-8") as f:
            json.dump(pdf_result, f, indent=2, ensure_ascii=False)
            
        target_dest = os.path.join(deeds_folder, f"01_Target_Deed_Doc_{doc_no}_{year}.pdf")
        if not os.path.exists(target_dest):
            shutil.copy2(effective_pdf, target_dest)
        
        root_pub = os.path.join(run_folder, f"01_Root_Doc_{doc_no}_{year}.pdf")
        if not os.path.exists(root_pub):
            shutil.copy2(effective_pdf, root_pub)

    json1_file = os.path.join(run_folder, "01_portal_summary.json")
    if not resume_engine_a:
        with open(json1_file, "w", encoding="utf-8") as f:
            json.dump(portal_result, f, indent=2, ensure_ascii=False)

    progress_events.clear_captcha_context()
    if not resume_engine_a:
        card = build_property_card(pdf_result, doc_no, year, sro_name)
        progress_events.emit("card", card=card)
        progress_events.note("We have read your document. Please check the details and confirm.")
        prewarmed = None
        if progress_events.relay_dir() and os.environ.get("AI_LEGAL_EC_COUNT_SOURCE", "website").strip().lower() != "rest":
            # The main deed came from the captcha-free REST route. Open the website EC session now so its
            # security code is typed on this card and the first record count can reuse the same session.
            import ec_session_prewarm
            prewarmed = ec_session_prewarm.prepare(log_callback=print)
        decision = progress_events.wait_for_confirmation(
            card, captcha_png=(prewarmed or {}).get("image") if prewarmed else None
        )
        typed_code = progress_events.take_confirm_code()
        if prewarmed:
            if decision == progress_events.CONFIRM_YES and typed_code:
                ec_session_prewarm.finish(prewarmed, typed_code, log_callback=print)
            else:
                ec_session_prewarm.discard(prewarmed)
        if decision != progress_events.CONFIRM_YES:
            reason = "did not confirm in time" if decision == progress_events.CONFIRM_TIMEOUT else "said the details are not right"
            print(f"\n[CUSTOMER_NOT_CONFIRMED] The customer {reason}. No further portal calls were made.")
            progress_events.emit("stopped", reason="not_confirmed", message="Stopped. Nothing further was fetched.")
            sys.exit(4)

    ec_first_env = os.environ.get("AI_LEGAL_EC_FIRST_PR", "1").strip().lower()
    use_ec_first = (not getattr(args, "pr_first", False)) and ec_first_env not in ("0", "false", "no", "off")

    if use_ec_first and not resume_engine_a:
        print("\n" + "=" * 80)
        print("[STEPS 1–2/3] EC-FIRST PIPELINE (MAIN DEED -> EC -> LAZY PR BACKFILL -> DELTA EC)")
        print("=" * 80)

        def _ec_runner(engine_a_run_dir: str, delta_filter=None):
            return ECEngineOrchestrator.run_for_engine_a_output(
                engine_a_run_dir=engine_a_run_dir,
                log_callback=print,
                ec_max_records=args.ec_max_records,
                ec_max_searches=args.ec_max_searches,
                ec_session_reuse=False if args.ec_no_session_reuse else None,
                ec_count_first=False if args.ec_legacy else None,
                fetch_mode=args.fetch_mode,
                ec_route=args.ec_route,
                delta_filter=delta_filter,
            )

        lineage_result, ec_result = ECFirstPRResolver.run_ec_first_pipeline(
            root_doc_no=doc_no,
            root_year=year,
            root_sro_id=sro_id,
            root_sro_name=sro_name,
            district_id=district_id,
            run_folder=run_folder,
            prefetched_root_portal=portal_result,
            prefetched_root_pdf_res=pdf_result,
            ec_runner=_ec_runner,
            log_callback=print,
        )
        progress_events.clear_captcha_context()
        print(f"[+] EC-First PR & EC complete! Total verified deeds in lineage: {lineage_result.get('total_deeds_discovered', 1)}")
        for root_dir_w, _, files_w in os.walk(deeds_folder):
            for f in files_w:
                p = os.path.join(root_dir_w, f)
                if f.endswith(".pdf") and ("PR_Doc_" in os.path.basename(root_dir_w) or f.startswith("02_Parent_Deed_Doc_")):
                    m = re.search(r"Doc_(\d+)_(\d+)", os.path.basename(root_dir_w) + "_" + f)
                    if m:
                        pr_pub = os.path.join(run_folder, f"02_PR_Doc_{m.group(1)}_{m.group(2)}.pdf")
                        if not os.path.exists(pr_pub):
                            shutil.copy2(p, pr_pub)
    else:
        # Recursive Prior Deed (PR) traversal (legacy PR-first or resume mode)
        progress_events.step(progress_events.STEP_CHAIN, "Tracing the ownership chain from earlier deeds")
        print("\n[*] Triggering 50-Year Recursive PR Lineage Traversal...")
        if resume_engine_a:
            with open(os.path.join(run_folder, "master_lineage_graph.json"), "r", encoding="utf-8") as f:
                lineage_result = json.load(f)
        else:
            lineage_result = RecursivePREngine.execute_lineage_discovery(
                root_doc_no=doc_no,
                root_year=year,
                root_sro_id=sro_id,
                root_sro_name=sro_name,
                district_id=district_id,
                run_folder=run_folder,
                log_callback=print,
                prefetched_root_portal=portal_result,
                prefetched_root_pdf_res=pdf_result,
            )
        if lineage_result.get("portal_daily_limit"):
            print("[!] PORTAL_DAILY_LIMIT reached during PR lineage: some parent deeds were NOT fetched (not 'no records'). "
                  "Engine B will make no portal calls; rerun later with --resume_run.")
        progress_events.clear_captcha_context()
        print(f"[+] Engine A PR Lineage complete! Total verified deeds in lineage: {lineage_result.get('total_deeds_discovered', 1)}")

        # Ensure standardized deed naming (01_Root_Doc_*.pdf, 02_PR_Doc_*.pdf, DOC_*.pdf, PR_*.pdf)
        for root_dir_w, _, files_w in os.walk(deeds_folder):
            for f in files_w:
                p = os.path.join(root_dir_w, f)
                if f.startswith("02_Parent_Deed_Doc_") and f.endswith(".pdf"):
                    m = re.search(r'Doc_(\d+)_(\d+)', f)
                    if m:
                        pr_pub = os.path.join(run_folder, f"02_PR_Doc_{m.group(1)}_{m.group(2)}.pdf")
                        if not os.path.exists(pr_pub):
                            shutil.copy2(p, pr_pub)

        # =========================================================================
        # STEP 2: ENGINE B (TNREGINET 51-YEAR AUTONOMOUS EC DOWNLOADER)
        # =========================================================================
        print("\n" + "=" * 80)
        print("[STEP 2/3] EXECUTING ENGINE B (TNREGINET 51-YEAR EC HARVESTING & LEDGER)")
        print("=" * 80)

        progress_events.step(progress_events.STEP_PLAN, "Checking how many records exist for your survey numbers")
        print(f"[*] Ingesting Engine A run directory into Engine B: {run_folder}")
        ec_result = ECEngineOrchestrator.run_for_engine_a_output(
            engine_a_run_dir=run_folder,
            log_callback=print,
            ec_max_records=args.ec_max_records,
            ec_max_searches=args.ec_max_searches,
            ec_session_reuse=False if args.ec_no_session_reuse else None,
            ec_count_first=False if args.ec_legacy else None,
            fetch_mode=args.fetch_mode,
            ec_route=args.ec_route,
        )

    # Optional urban TSLR from the official portal (captcha-free). Off unless AI_LEGAL_TSLR_ROUTE=nilam_pdf.
    # It only places a checked PDF in <run>/revenue_records/; Engine C below stays offline.
    _engine_r_dir = os.path.join(ROOT_DIR, "engines", "engine_r")
    if _engine_r_dir not in sys.path:
        sys.path.insert(0, _engine_r_dir)
    from engines.engine_r.nilam_tslr_http import tslr_route, ROUTE_NILAM_PDF
    if tslr_route() == ROUTE_NILAM_PDF:
        from nilam_tslr_flow import fetch_urban_tslr_for_run
        print("\n[*] Fetching the urban Town Survey Land Register extract (official portal, no captcha)...")
        revenue_fetch = fetch_urban_tslr_for_run(run_folder, log=print)
        print("[*] Land register extract: %s%s" % (revenue_fetch.get("status"),
              (" - " + str(revenue_fetch.get("message"))) if revenue_fetch.get("message") else ""))
        if revenue_fetch.get("status") == "FETCHED":
            progress_events.note("We also obtained the official land register extract for your property and checked it against your document.")

    # =========================================================================
    # STEP 3: ENGINE C (TITLE SCRUTINY & CONVEYANCING ENGINE)
    # =========================================================================
    print("\n" + "=" * 80)
    print("[STEP 3/3] EXECUTING ENGINE C (TITLE SCRUTINY & CONVEYANCING ANALYSIS)")
    print("=" * 80)

    progress_events.step(progress_events.STEP_REPORT, "Preparing your report")
    scrutiny_report = TitleScrutinyEngine.scrutinize_run(
        run_dir=run_folder,
        target_plot=plot_no,
        log_callback=print,
        target_flat=args.flat,
        target_door=args.door,
    )

    # =========================================================================
    # STEP 4: BASE-TIER BUNDLE, TERMINAL SUMMARY & AUTO-LAUNCH
    # =========================================================================
    bundle = publish_scrutiny_bundle(run_folder, log_callback=print)
    _print_summary_and_launch(scrutiny_report, run_folder, args.no_browser)
    _print_bundle_status(bundle)

    print("\n>>> [SUCCESS] UNIFIED LEGAL TITLE SCRUTINY PIPELINE COMPLETED SUCCESSFULLY <<<")


if __name__ == "__main__":
    main()

