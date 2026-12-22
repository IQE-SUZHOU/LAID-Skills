---
name: dkms-staging-report
description: "Render the Linux DKMS Staging Daily Test Report (single-file HTML) from reporting-agent input JSON (report_type=dkms_staging_daily_test). Use when the user needs to generate, render, or rebuild a DKMS staging daily test report, turn Jenkins + Jira test data JSON into a report, or validate report output against sample/replay data by comparing the `expected` block."
---

# DKMS Staging Daily Test Report Renderer

Renders structured input JSON into a single-file HTML **Linux DKMS Staging Daily Test Report**. The HTML is rendered from the shared Jinja2 template `assets/template.html` (template v3.0.0, kept in sync with the `offline-report-html` skill); the visual reference is `assets/template-reference.jpg`.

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

- Python 3 + Jinja2 + jsonschema (`pip install jinja2 jsonschema`); no other dependencies.
- When `-o` is omitted, output goes to `<input>.report.html` next to the input file.
- `--title` overrides the default report title.
- For PDF/PNG, open the HTML in a browser and print or screenshot it (Chrome: `--headless --print-to-pdf`).

## Input

- Full field reference: `references/input-schema.md`
- Machine-readable contract: `references/data.schema.json` (JSON Schema draft 2020-12, identical to the `offline-report-html` skill)
- Sample data: `assets/sample-input.json`

All top-level sections are required, matching `references/data.schema.json`: `schema_version`, `report_type`, `sanitized`, `build`, `test_scope`, `test_results`, `open_issues`, `report_config`, `expected`. Validation uses the same pipeline as `offline-report-html`'s `build.py`:

1. **Schema**: `Draft202012Validator` against `references/data.schema.json`; undeclared fields are rejected, and schema errors short-circuit.
2. **Semantic**: `open_issues[].created` must be a real calendar date; `open_issues[].asic` must parse via `expand_asic_tokens`.
3. **Cross-field**: per-family `passed + failed == executed`; unique product families consistent with `test_scope`; unique failed case ids and issue keys; per-family and total failed counts match `failed_cases`; `expected.totals` match the computed sums; `failure_issue_mapping` references known ids/keys; promotion rules cannot allow `PROMOTABLE` when known issues are blocking or unmatched failures require review.

Every diagnostic carries a data path (`path: message`) and validation failures stop before rendering with exit code 2. After rendering, the script runs the `expected` replay check.

## Output structure (matches `assets/template.html`)

1. **Title bar**: report title plus the report date
2. **Sanitized notice**: `sanitization_note` shown beneath the title bar when non-empty
3. **Build Summary**: Build ID, Commit (link), Report Date, Branch, Jenkins Job link (when present), OS (Standard OS grouped by distribution plus Customer OS), Product Family, Executed / Passed / Failed (passed in green, failed in red)
4. **Promotion Conclusion**: full-width banner; green `PROMOTABLE` or red `NOT PROMOTABLE`, with the promotion-rules caption
5. **Failed Cases**: sortable table (ID, Test Case, Product Family, ASIC, OS, Error Summary, Mapped Issue, Log); Mapped Issue comes from `expected.failure_issue_mapping`
6. **Per-Product Family Results**: executed / passed / failed / pass rate per product family, with a totals row
7. **Open Issue List**: columns come from `report_config.open_issue_columns` (9 supported columns by default); Key renders as a link; empty values render as `-`; search, priority/ASIC filters, column sorting, aging chips and highlights, and a Print / Export PDF button run locally in the browser
8. **Reading This Report**: `notes` entries, then the Contact line
9. **Footer**: template version, data SHA-256 digest, and build timestamp

## Business rules (conclusion derivation)

- **Statistics**: totals are the arithmetic sum over `per_product_family` rows; cross-field validation guarantees counts are consistent with `failed_cases` and `expected.totals`.
- **Failure matching**: `failed_cases[].test_case` ∈ `open_issues[].affected_test_cases` (multiple values may be separated by comma, semicolon, or slash).
- **Known issues**: failures matched to an open issue are known issues; with `promotion_rules.known_issue_is_blocking=false` they are **non-blocking**.
- **Unmatched failures**: with `unmatched_failure_requires_review=true` they count as blocking ("new failure not matched to an open issue") and the conclusion is **NOT PROMOTABLE**.
- **KCL/Autoconf**: when `test_case` or `error_summary` contains the kcl/autoconf keywords, the failure is treated as blocking (heuristic aligned with `blocking_conditions`).
- No blocking failures → **PROMOTABLE**.
- The script prints the per-failure justification (failure ID → matched issue → blocking status) to stdout for reviewer citation; the HTML body strictly follows the template and adds no extra sections.

## Replay / validation use cases

After a valid input is rendered, the script runs a replay check on `expected`:

- Compares `expected.totals`, `expected.failure_issue_mapping`, and `expected.promotion_conclusion`
- stdout prints an `== Expected check (PASS|FAIL) ==` breakdown
- **Exit codes**: `0` success; `1` input read/parse failure; `2` validation failed (schema / semantic / cross-field); `3` rendered but expected mismatch

## Template and visual spec (do not change casually)

- The HTML comes from `assets/template.html` (Jinja2 with `StrictUndefined` and autoescape on; formatting via the `int_fmt` / `pct` filters). Keep it in sync with the `offline-report-html` skill template instead of forking layout or styles into the script.
- Provenance markers are written into the output: the `<!-- build: template vX | data sha256:… | timestamp -->` header line and `<meta name="generator" content="report-template vX">`; `TEMPLATE_VERSION` in `scripts/render_report.py` must match the template version.
- Color semantics: Passed green, Failed red; Promotion `promotable` green / `blocked` red; Open Days 30–89 amber, ≥90 red.
- Print: `@page` A4, `thead` repeats across pages, `break-inside: avoid`, `.no-print` hidden when printing.

## Prohibitions

- Never fabricate data for missing fields; missing values render as `-` and are noted on stdout
- Do not add or remove sections beyond the template structure (coordinate with the report rules owners before extending)
- Do not hand-assemble HTML bypassing the script, so output stays reproducible and replay-comparable
