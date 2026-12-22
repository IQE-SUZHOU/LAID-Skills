# Input JSON Schema (schema_version 1.0)

Sample file: `../assets/sample-input.json` (report_type = `dkms_staging_daily_test`).

## Top level

| Field | Required | Description |
| --- | --- | --- |
| `schema_version` | No | Currently `"1.0"`; a mismatch only raises a warning |
| `report_type` | No | `dkms_staging_daily_test` → default title "Linux DKMS Staging Daily Test Report" |
| `sanitized` | No | When `true`, a sanitization notice is shown below the header band |
| `sanitization_note` | No | Notice body; shown verbatim beneath the title bar when non-empty |
| `build` | **Yes** | Build information, see below |
| `test_scope` | **Yes** | Test scope, see below |
| `test_results` | **Yes** | Test results, see below |
| `open_issues` | No | Open issue list (defaults to an empty array) |
| `report_config` | No | Report configuration (defaults to an empty object) |
| `expected` | No | Replay-validation expectations; compared automatically when present |

## build

| Field | Description |
| --- | --- |
| `build_id` | Build ID |
| `commit` | Short commit; combined with `commit_url` into a link |
| `commit_url` | Commit link (only http/https URLs are rendered) |
| `report_date` | `YYYY-MM-DD`, shown as-is in the title bar and Report Date row |
| `branch` | Branch |
| `jenkins_job_url` | Jenkins link; rendered as a "View Jenkins job" link in Build Summary (http/https only) |

## test_scope

| Field | Description |
| --- | --- |
| `standard_os` | `{distro: [versions]}` rendered as "Ubuntu: a / b / c" bullets; display names map ubuntu→Ubuntu, rhel→RHEL, debian→Debian, sles→SLES, others are title-cased |
| `customer_os` | Customer OS list, rendered as one bullet joined with " / " |
| `product_families` | Product family list, joined on one line with " / " |

## test_results

| Field | Description |
| --- | --- |
| `per_product_family` | `[{product_family, executed, passed, failed}]`, the data source for Per-Product Family Results; totals are summed from it |
| `failed_cases` | `[{id, test_case, product_family, asic, os, error_summary, log_url}]`, used for failure matching and the justification trail; rendered as the Failed Cases table, where Mapped Issue comes from `expected.failure_issue_mapping` (falls back to `affected_test_cases` matching when `expected` is absent) |

## open_issues[]

| Field | Description |
| --- | --- |
| `key` | Issue key (rendered as link text) |
| `tracker` | `jira` / `azure_devops` (not shown standalone in the template) |
| `url` | Issue link (http/https only) |
| `summary` | Summary |
| `affected_test_cases` | Affected test cases, multiple values separated by `,` `;` or `/`; **the basis for failure matching** |
| `asic` / `priority` | Text |
| `triage_assignment` | May be `null` → rendered as `-` |
| `assignee` / `reporter` | Text |
| `created` | `YYYY-MM-DD` |
| `open_days` | Integer, right-aligned |

## report_config

| Field | Description |
| --- | --- |
| `promotion_rules.known_issue_is_blocking` | When `true`, known issues are blocking (default false) |
| `promotion_rules.unmatched_failure_requires_review` | When `true`, unmatched failures are treated as blocking (default true) |
| `promotion_rules.blocking_conditions` | Descriptive text of the blocking conditions; the script implements their semantics: unmatched failures, KCL/Autoconf-related failures, known issues (when known_issue_is_blocking=true) |
| `open_issue_columns` | Column names and order for the Open Issue List; supports Key / Summary / Affected Test Cases / ASIC / Priority / Triage Assignment / Assignee / Reporter / Open Days (the template renders these 9; unsupported names are ignored with a warning) |
| `notes` | Reading This Report paragraphs; the first one goes first, the rest follow the Contact line |
| `contact` | Contact email; rendered as "Contact: <mailto link>" |

## expected (optional validation block)

| Field | Description |
| --- | --- |
| `totals` | `{executed, passed, failed}` expected totals |
| `promotion_conclusion` | `PROMOTABLE` / `NOT PROMOTABLE` |
| `failure_issue_mapping` | `{failure ID: issue key}`; verifies that each failure's matched issues include the expected value |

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
