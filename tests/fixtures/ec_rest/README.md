# REST EC fixtures (WP-1)

Offline proof only. No live portal calls are made from these files.

| File | What it is |
|---|---|
| `footer_excerpt_count_42.txt` | Header + footer text from the 19:31 IST 2 Dec 2026 dry-run EC (Ward AG, surveys 173/2 and 173/2H). Footer line is the official `Number of Entries/பதிவுகளின் எண்ணிக்கை: 42`. No party names or entry rows. |
| `footer_count_42.pdf` | Synthetic certificate PDF with the same bilingual footer (and an English-only line). Built for the footer parser. Not the official 22-page EC. |
| `footer_count_missing.pdf` / `footer_missing.txt` | Deliberate malformed fixtures: no footer count. The parser must fail loud. |
| `footer_count_ambiguous.pdf` / `footer_ambiguous.txt` | Deliberate malformed fixtures: two different footer integers. The parser must fail loud. |
| `website_union_count_206.json` | Known website count-first result for the 1579/2021 *combined* union (both Engine A villages, both surveys): 206 for the full period, then 83 + 123. |
| `surveyWise_request_ward_ag_only.json` | Recorded REST request payload from the dry run (one village, two surveys) and the 42-entry outcome. No `deviceUUID`. |
| `loadVillage_ids_trichy_joint_1_excerpt.json` | Public dropdown ids for the two chain villages (and the two unused Abishekapuram wards, listed only so tests can assert we do not add them). |
| `result_codes.json` | Text descriptions of `1000002` / `1015` / `1000001` / `1002`. Raw error bodies were not retained. `1000002` is **not** a MailEC product path (owner t143u). |
| `slice_entries_overlapping_boundary.json` | Synthetic overlapping date-window entries for merge/dedupe tests. |

The official 22-page dry-run PDF stays gitignored under `captures/raw/rest_dryrun_20261202/` (personal title records). Parser tests use the excerpt and the synthetic PDF. If the official PDF is present on the same machine, an optional test also parses it and expects 42, but that file is not committed.
| `wp5_combined_1579_note.json` | WP-5 live combined run (2 Dec 2026): empty 200 on the full period; two date-split PDFs, 83 + 120 = 203 entries, both-village cross-check PASS. Official PDFs are not in git. |

## WP-6 PDF page cut

Official REST EC PDFs are not stored here (personal title records). The page-cut tests in `tests/test_ec_rest_pdf_fit.py` build a synthetic A4 landscape page with a column drawn past x = 842 and, when present on disk, optionally measure the gitignored WP-5 slice `output/rest_wp5_1579_2021_20261202/slice_01Jan1975_to_16Dec2000.pdf`. The official file is never rewritten; a `_fullwidth.pdf` copy is used for viewing.
