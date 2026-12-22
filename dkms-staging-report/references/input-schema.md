# Input JSON Schema (schema_version 1.0)

Machine-readable contract: [`data.schema.json`](data.schema.json) (JSON Schema draft 2020-12, kept in sync with the `offline-report-html` skill). `scripts/render_report.py` validates every input against it plus the semantic and cross-field checks in [Validation pipeline](#validation-pipeline) before rendering.

Sample file: `../assets/sample-input.json` (report_type = `dkms_staging_daily_test`).

## Top level

All fields below are required, and undeclared fields are rejected (`additionalProperties: false`).

| Field | Type | Description |
| --- | --- | --- |
| `schema_version` | string | Must be `"1.0"` |
| `report_type` | string | Must be `"dkms_staging_daily_test"` → default title "Linux DKMS Staging Daily Test Report" |
| `sanitized` | boolean | Whether the data has been sanitized |
| `sanitization_note` | string | Optional; notice body shown verbatim beneath the title bar when non-empty |
| `build` | object | Build information, see below |
| `test_scope` | object | Test scope, see below |
| `test_results` | object | Test results, see below |
| `open_issues` | array | Open issue list; use `[]` when there are none |
| `report_config` | object | Report configuration, see below |
| `expected` | object | Expected values for validation and the replay check, see below |

## build

| Field | Required | Description |
| --- | --- | --- |
| `build_id` | Yes | Build ID |
| `commit` | Yes | Short commit; combined with `commit_url` into a link |
| `commit_url` | No | Commit link (only `http://` / `https://` URLs allowed) |
| `report_date` | Yes | Report date, shown as-is in the title bar and Report Date row |
| `branch` | Yes | Branch |
| `jenkins_job_url` | No | Jenkins link; rendered as a "View Jenkins job" link in Build Summary (`http://` / `https://` only) |

## test_scope

| Field | Required | Description |
| --- | --- | --- |
| `standard_os` | Yes | `{distro: [versions]}` with lowercase keys matching `^[a-z0-9_]+$` and non-empty version lists; rendered as "Ubuntu: a / b / c" bullets; display names map ubuntu→Ubuntu, rhel→RHEL, debian→Debian, sles→SLES, others are title-cased |
| `customer_os` | No | Customer OS list, rendered as one bullet joined with " / " (hidden when empty or omitted) |
| `product_families` | Yes | Non-empty, unique product family list, joined on one line with " / "; must match `test_results.per_product_family` |

## test_results

| Field | Required | Description |
| --- | --- | --- |
| `per_product_family` | Yes | At least one `{product_family, executed, passed, failed}` group (`executed`/`passed`/`failed` are integers ≥ 0); the data source for Per-Product Family Results; totals are summed from it |
| `failed_cases` | Yes | `[{id, test_case, product_family, asic, os, error_summary, log_url}]`; may be empty; rendered as the Failed Cases table, where Mapped Issue comes from `expected.failure_issue_mapping` |

`failed_cases` item fields: `id`, `test_case`, `product_family`, `asic`, `os`, `error_summary` are required non-empty strings; `log_url` is optional (`http://` / `https://` only). `id` must be globally unique and referenced by `expected.failure_issue_mapping`.

## open_issues[]

| Field | Required | Description |
| --- | --- | --- |
| `key` | Yes | Issue key (rendered as link text); globally unique |
| `tracker` | Yes | `jira` or `azure_devops` (not shown standalone in the template) |
| `url` | No | Issue link (`http://` / `https://` only) |
| `summary` | Yes | Summary |
| `affected_test_cases` | Yes | Affected test cases, multiple values separated by `,` `;` or `/`; **the basis for conclusion failure matching** |
| `asic` | Yes | Affected ASICs (e.g. `Navi2x/3x/4x`); must parse via `expand_asic_tokens` |
| `priority` | Yes | Text |
| `triage_assignment` | Yes | Non-empty string or `null` → rendered as `-` |
| `assignee` | Yes | Text |
| `reporter` | Yes | Text |
| `created` | Yes | `YYYY-MM-DD`; must be a real calendar date |
| `open_days` | Yes | Number ≥ 0, right-aligned; ≥ 30 amber, ≥ 90 red |

## report_config

| Field | Required | Description |
| --- | --- | --- |
| `promotion_rules.known_issue_is_blocking` | Yes | Boolean; when `true`, known issues are blocking |
| `promotion_rules.unmatched_failure_requires_review` | Yes | Boolean; when `true`, unmatched failures require review and cannot be `PROMOTABLE` |
| `promotion_rules.blocking_conditions` | Yes | Non-empty string array; descriptive text of the blocking conditions rendered under the banner (`[]` hides them) |
| `open_issue_columns` | Yes | Non-empty, unique column names and order for the Open Issue List; allowed: `Key`, `Summary`, `Affected Test Cases`, `ASIC`, `Priority`, `Triage Assignment`, `Assignee`, `Reporter`, `Open Days` |
| `notes` | Yes | Non-empty string array; Reading This Report paragraphs (may be empty) |
| `contact` | No | Contact email matching `^[^@\s]+@[^@\s]+$`; rendered as "Contact: <mailto link>" |

## expected

| Field | Required | Description |
| --- | --- | --- |
| `totals` | Yes | `{executed, passed, failed}` integers ≥ 0; must equal the sums of `per_product_family` |
| `promotion_conclusion` | Yes | `PROMOTABLE` / `CONDITIONAL` / `BLOCKED` |
| `failure_issue_mapping` | Yes | `{failed case id: open issue key}`; every id and key must exist in `test_results.failed_cases` / `open_issues` |

## Validation pipeline

`scripts/render_report.py` runs the same checks as `offline-report-html`'s `build.py`; every diagnostic carries a data path (`path: message`) and any failure aborts with exit code 2 before rendering:

1. **Schema**: `Draft202012Validator` against `data.schema.json` (structural checks, `const`/`enum`, patterns, `additionalProperties: false`). Schema errors short-circuit the later stages.
2. **Semantic**: `open_issues[].created` must be a real calendar date (`fromisoformat`); `open_issues[].asic` must expand via `expand_asic_tokens` (a continuation segment starting with a digit inherits the first segment's leading alphabetic prefix; empty segments are rejected).
3. **Cross-field**:
   - Every product family satisfies `passed + failed == executed`.
   - Product family names in `test_results.per_product_family` are unique and match `test_scope.product_families` exactly.
   - Failed case ids are unique; failed cases reference a known product family; per-family failed case counts and the total match `per_product_family[].failed`.
   - `open_issues[].key` must be unique.
   - `expected.totals` must equal the computed totals.
   - `failure_issue_mapping` keys must be known failed case ids and values must be known open issue keys.
   - If `unmatched_failure_requires_review` is true and any failed case has no mapping, `expected.promotion_conclusion` cannot be `PROMOTABLE`.
   - If `known_issue_is_blocking` is true and at least one failed case is mapped, `expected.promotion_conclusion` cannot be `PROMOTABLE`.

After validation, the script still compares the computed conclusion (PROMOTABLE / NOT PROMOTABLE) and totals against `expected` for the replay check (exit code 3 on mismatch).

## Conclusion derivation pseudocode

```
blocking = []
for fc in failed_cases:
    matched = open_issues where fc.test_case in affected_test_cases
    if not matched:                    blocking += "new failure not matched to an open issue" (needs review)
    elif known_issue_is_blocking:      blocking += "known issue is blocking"
    if fc contains kcl/autoconf:       blocking += "failure related to KCL/Autoconf"
conclusion = "PROMOTABLE" if not blocking else "NOT PROMOTABLE"
```
