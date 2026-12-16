---
name: dkms-staging-report
description: "Render the Linux DKMS Staging Daily Test Report (single-file HTML) from reporting-agent input JSON (report_type=dkms_staging_daily_test). Use when the user needs to generate, render, or rebuild a DKMS staging daily test report, turn Jenkins + Jira test data JSON into a report, or validate report output against sample/replay data by comparing the `expected` block."
---

# DKMS Staging Daily Test Report Renderer

Renders structured input JSON into a single-file HTML **Linux DKMS Staging Daily Test Report**. The layout baseline is the bundled local reference image `assets/template-reference.jpg`; the rendering pipeline has no external dependencies.

Principle (from the LAI implementation plan): **code computes, the model writes**. The script owns statistics, failure matching, and conclusion derivation. It never fabricates data, and it draws no root-cause or regression conclusions without supporting evidence.

## Quick start

From the skill directory:

```bash
python3 scripts/render_report.py <input.json> -o <report.html>
```

From anywhere else, use the full path to the installed skill directory (its location depends on the agent, e.g. the global or project-level skills directory; the layout below the skill root is always the same):

```bash
python3 <skill-dir>/scripts/render_report.py <input.json> -o <report.html>
```

Smoke test with the bundled sample (run from the skill directory):

```bash
python3 scripts/render_report.py assets/sample-input.json -o /tmp/sample-report.html
```

- Standard-library Python 3 only; nothing to install.
- When `-o` is omitted, output goes to `<input>.report.html` next to the input file.
- `--title` overrides the default report title.
- For PDF/PNG, open the HTML in a browser and print or screenshot it (Chrome: `--headless --print-to-pdf`).

## Input

- Full field reference: `references/input-schema.md`
- Sample data: `assets/sample-input.json`

Required minimum: `build`, `test_scope`, `test_results`. Optional: `open_issues`, `report_config`, `expected`. When `expected` is present, the script automatically runs a replay check.

## Output structure (matches the template)

1. **Header band**: report title plus the date on the right (`report_date` formatted as MM/DD/YY)
2. **Sanitized notice**: shown only when `sanitized: true`; displays `sanitization_note`
3. **Build Summary**: Build ID, Commit (link), Report Date, Branch, OS (Standard OS grouped by distribution plus Customer OS), Product Family, Executed / Passed / Failed (passed in green, failed in red)
4. **Promotion Conclusion**: full-width banner; green `PROMOTABLE` or red `NOT PROMOTABLE`
5. **Per-Product Family Results**: executed/passed/failed per product family
6. **Open Issue List**: columns come from `report_config.open_issue_columns` (9 by default); Key renders as a link; empty values render as `-`
7. **Reading This Report**: `notes` entries (first one first), the Contact line, then the remaining notes

## Business rules (conclusion derivation)

- **Statistics**: totals are the arithmetic sum over `per_product_family` rows; if the `failed_cases` count differs from the failed total, a WARNING is printed.
- **Failure matching**: `failed_cases[].test_case` ∈ `open_issues[].affected_test_cases` (multiple values may be separated by comma, semicolon, or slash).
- **Known issues**: failures matched to an open issue are known issues; with `promotion_rules.known_issue_is_blocking=false` they are **non-blocking**.
- **Unmatched failures**: with `unmatched_failure_requires_review=true` they count as blocking ("new failure not matched to an open issue") and the conclusion is **NOT PROMOTABLE**.
- **KCL/Autoconf**: when `test_case` or `error_summary` contains the kcl/autoconf keywords, the failure is treated as blocking (heuristic aligned with `blocking_conditions`).
- No blocking failures → **PROMOTABLE**.
- The script prints the per-failure justification (failure ID → matched issue → blocking status) to stdout for reviewer citation; the HTML body strictly follows the template and adds no extra sections.

## Replay / validation use cases

When the input contains `expected`:

- Compare `expected.totals`, `expected.failure_issue_mapping`, and `expected.promotion_conclusion`
- stdout prints an `== Expected check (PASS|FAIL) ==` breakdown
- **Exit codes**: `0` success; `1` input read failure; `2` missing required schema sections; `3` rendered but expected mismatch

## Visual spec (do not change casually)

- Fonts: Segoe UI / system-ui stack; body 15px, title 23px, section headings 19px, conclusion 27px
- Palette: header band `#D9E2F2`, navy `#1F3864`, body `#333333`, table borders `#9DB8D9`, label cells `#EEF3F9`, green `#2E7D32`, red `#C62828`, links `#1F4E9C`, sanitized notice `#8A4B00`, conclusion green bg `#E8F5E9` / border `#81C784` (red bg `#FBE9E7` / border `#E57373`)
- Page max width 1160px; Open Issue table widths: Key 9% / Summary 25% / Affected 11% / Open Days 8%

## Prohibitions

- Never fabricate data for missing fields; missing values render as `-` and are noted on stdout
- Do not add or remove sections beyond the template structure (coordinate with the report rules owners before extending)
- Do not hand-assemble HTML bypassing the script, so output stays reproducible and replay-comparable
