# Title scrutiny bundle and `--analyze-only` (base tier, V1)

This is the written contract for the offline analysis path of `run_scrutiny_pipeline.py` and for the
base-tier bundle it produces. It was approved after review; code and tests follow it, not the other way round.

## Command-line options

| Option | Meaning |
| --- | --- |
| `--analyze-only` | Offline. Requires `--resume_run <existing run folder>`. Skips Engines A and B, runs Engine C, then publishes the bundle. `--doc`, `--year`, `--sro` are not required. The whole call runs inside a network block; any attempt to reach the network is recorded and fails the run (exit 3). Cannot be combined with `--final-output-only`. |
| `--flat`, `--door` | Override the target unit's flat / door number(s) (door: comma or semicolon separated). The report records, under `target_property.unit_identity`, the value used, the deed's own value and the source (`USER_OVERRIDE`, `TARGET_DEED`, `NOT_ON_RECORD`). An override that contradicts the deed is added to the opinion conditions ("confirm which unit is being scrutinised"). It is never applied silently. |
| `--ec-window "path\|DD-Mon-YYYY\|DD-Mon-YYYY\|PORTAL_COUNT"` | Repeatable. Ingests a user-downloaded EC PDF for that window through the existing offline `ingest_client_windows`. Valid only with `--analyze-only`; otherwise exit 2. |

### Exit codes (`--analyze-only`)

| Code | Meaning |
| --- | --- |
| 0 | Analysis ran and the bundle is COMPLETE. |
| 1 | Run folder not found, or the bundle is INCOMPLETE (a file missing, or a consistency problem listed in the manifest). |
| 2 | Usage error (missing `--resume_run`, bad `--ec-window`, `--ec-window` without `--analyze-only`, `--analyze-only` with `--final-output-only`). |
| 3 | A network attempt was blocked during analysis. |

## The bundle (`<run>/FINAL_OUTPUT/`)

`Title_Tree.json`, `Title_Tree.html`, `Scrutiny_Report.json`, `Scrutiny_Report.html`,
`ec_elimination_log.json`, `Final_EC_Ledger.json`, `EC_Coverage_Reconciliation.json`, plus
`Bundle_Manifest.json` (size and SHA-256 of each file, verdict, `complete` flag, list of anything missing or
inconsistent). A bundle is never silently partial. The manifest checks that the final ledger and the ledger
Engine C scrutinised have the same number of entries, and that the report and the reconciliation agree on
EC coverage. The coverage check is deliberately strict: a disagreement makes the bundle INCOMPLETE.

## Integrity rules the report enforces

* **Tree integrity gate.** If the Title Tree fails to build, fails its self-check (13 checks) or fails to write,
  `overall_title_risk` cannot be CLEAR or CONDITIONAL_CLEAR; it becomes `INCONCLUSIVE_TREE_VERIFICATION_FAILED`.
  A worse verdict is never softened.
* **No chain basis.** Records the tree can only display without a determined chain basis are counted in
  `elimination_audit.records_displayed_without_chain_basis` (a visible 0 when none); a non-zero count is a condition.
* **A field label is never a value.** Survey numbers go through one gate, `clean_survey_raw` in `ec_property_tracer`.
  A captured label (for example the Tamil "புல எண்", "survey no.") becomes `NOT_ON_RECORD`, the record is flagged,
  and `extraction_integrity.survey_number_label_rejected` lists the affected documents (a visible 0 when none).
  A non-zero count adds a condition and a requisition. The tree verifier fails if a label reaches a survey field.
* **Audit blockers are never dropped by a recompile.** When `write_final_output` recompiles the ledger it carries
  forward the audit status and blockers already saved on the run's ledgers.

## Known gaps (WP-7 backlog)

1. **EC coverage has two sources of truth.** Engine C's `load_coverage` reads `01_ec_search_matrix_plan.json`
   (`window_outcomes`) and the ledger; Engine B's reconciliation reads `ec_query_plan.json`. They can disagree
   (legacy runs have no `ec_query_plan.json`). Engine C must read the reconciliation data instead of computing its own
   answer. Until then the bundle reports the disagreement and stays INCOMPLETE.
2. **Funnel provenance extraction differs from the engine's.** `ec_elimination_funnel` reads source file and page
   (`_source_pdf` / `source_pdfs`, basename) separately from the shared `tx_provenance` helper.
3. **Saved ledgers can pre-date the current extractor.** `--analyze-only` reads the saved ledger as is; stale
   ledgers (survey label, label-prefixed floor / ward values, no page provenance) are surfaced by the integrity
   block but not repaired. A `--refresh-ledger` option would re-extract; not built.
4. **Blockers are carried forward, not re-evaluated.** A blocker saved on a ledger stays until a live Engine B
   run replaces the ledger; client-ingested windows do not clear it.
5. **Old ledgers carry a wrong extent.** The saved 1579/2021 ledger has `sqft` 13.0 for 83/2024 where the tracer's
   own extent parse gives 2340. `ingest_client_windows` also does not refresh the root `04_` ledger
   (`--analyze-only` copies the trace ledger over it).
