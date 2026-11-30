# OverPaidEMI Tamil Nadu Digital Title Scrutiny Engine (Local Desktop Edition)

**Autonomous title pedigree, cadastral concordance and bank-style scrutiny**
**Execution environment:** local Python, deterministic engines (no runtime LLM)
**Jurisdiction:** Tamil Nadu Registration Department (TNREGINET) and land administration (Tamil Nilam / TSLR)

The live pipeline lives in this repository (`D:\ai_legal_clean` on the Windows workstation). Three engines run in order:

| Engine | Role |
|--------|------|
| **A** | Fetch the root deed, extract particulars, walk cited prior (PR) deeds. |
| **B** | Plan and run encumbrance-certificate (EC) searches, download official PDFs, write the unified ledger and `<run>\FINAL_OUTPUT\`. |
| **C** | Title scrutiny (deferred as a later stage; a missing search is never treated as "no encumbrance"). |

Standing rules and the current fetch+download+JSON goal: `docs/PROJECT_OVERVIEW.md`.

---

## 1. What you double-click

```
D:\ai_legal_clean\
│
├── START_AI_LEGAL.bat            <-- ⭐ Double-click this. Opens the desktop form.
├── ai_legal_app.py               <-- The form (Doc No, Year, SRO, …). Starts the pipeline only.
├── RUN_LEGAL_SCRUTINY.bat        <-- Optional CLI shortcut (pass Doc, Year, SRO, SRO ID, Plot).
├── run_scrutiny_pipeline.py      <-- The pipeline the form / CLI actually run.
├── output\                       <-- One folder per run (see section 3).
└── ABOUT_ME_AND_HOW_TO_RUN.md    <-- This guide.
```

There is **no** `START_APP.bat`, **no** `RUN_LEGAL_AUDIT.bat`, and **no** `http://localhost:5000` web dashboard in this checkout. Use `START_AI_LEGAL.bat`.

`RUN_LEGAL_SCRUTINY.bat` still works if you prefer the command line. From the repo root:

```bat
RUN_LEGAL_SCRUTINY.bat 8396 2022 "Trichy Joint 1" 20445:1
```

Arguments are: Doc, Year, SRO, SRO ID, and optionally Plot. If you omit them it still defaults to a built-in example (1579/2021 Trichy Joint 1) — prefer the desktop form or pass the arguments explicitly.

---

## 2. Quick start (desktop form)

1. In File Explorer, open `D:\ai_legal_clean\`.
2. Double-click **`START_AI_LEGAL.bat`**.
   - The batch file starts `ai_legal_app.py` with `pythonw` if it is installed (no extra console window), otherwise `python`.
   - Python 3 with **tkinter** (the Windows "tcl/tk" option) is required. This PC already has Python 3.11 with tkinter.
3. Fill the form:
   - **Doc No** and **Year** (required).
   - **SRO** — type to search, then pick from the official list (638 offices). The **SRO ID** fills in automatically (e.g. Trichy Joint 1 → `20445:1`).
   - **Plot / Flat** — optional; leave blank to harvest it from the deed.
   - **Max EC searches** — daily portal budget cap, default **30**.
   - **Resume existing run** — optional. Pick a folder under `output\` (or Browse) to continue a previous run without redoing Engine A or already-verified EC windows.
4. Click **Run**. A live log shows the pipeline output (UTF-8, Tamil-safe). **Stop** ends the run. The form itself never talks to TNREGINET; only the pipeline does, when you click Run.
5. When the run finishes, click **Open output folder**. Explorer opens `<run>\FINAL_OUTPUT\` if that pack exists, otherwise the run folder itself.

To resume the 8396/2022 Trichy Joint 1 count-first run: choose the existing folder

`D:\ai_legal_clean\output\run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst`

set Max EC searches to a budget you are happy with for the day, and click Run. Do not start a second resume on a day when the portal's ~100-request limit is already exhausted.

---

## 3. Output location

Every new run creates an isolated folder:

`output\run_YYYYMMDD_HHMMSS_Doc_<DocNo>_<Year>_<SROName>\`

The files you usually need are in **`FINAL_OUTPUT\`** inside that folder (written at the end of Engine B, and again on resume):

| File | What it is |
|------|------------|
| `README.txt` | Explains every file and states clearly if coverage is **INCOMPLETE** and what remains. |
| `Final_EC_Ledger.json` | Deduplicated unified EC ledger. |
| `EC_Coverage_Reconciliation.json` / `.txt` | Per-window portal count, PDF serials, JSON entries, and status. |
| `Master_Property_EC_<from>_to_<to>.pdf` | Merged **certified survey EC PDFs only**. Omitted when none have been downloaded yet (never a deed copy). |
| `Target_Deed_<doc>_<year>.pdf` | Root / target registered document. |
| `Parent_Deed_<doc>_<year>.pdf` | Each parent / PR deed Engine A fetched (only if that PDF is in the run). |

Working traces, HTML extracts and intermediate JSON stay in the run folder and in `ec_engine_full_trace\`. They are not moved or deleted.

To rebuild `FINAL_OUTPUT` from an existing run **without** any portal calls:

```bat
python run_scrutiny_pipeline.py --final-output-only --resume_run "D:\ai_legal_clean\output\run_...."
```

---

## 4. Current engines (pointer)

The production entry point is `run_scrutiny_pipeline.py` (Engines A, B and C under `engines\`). How EC search, count-first, resume and coverage work is documented in `docs/PROJECT_OVERVIEW.md` and the dated logs under `docs\logs\`.

CLI flags the desktop form uses (do not invent others):

`--doc` `--year` `--sro` `--sro_id` `--plot` `--ec-max-searches` `--ec-max-records` (default 190) `--fetch-mode direct|browser|auto` `--resume_run` `--no_browser`
