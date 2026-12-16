#!/usr/bin/env python3
"""Render the Linux DKMS Staging Daily Test Report as a single HTML file.

Input: JSON following the "Reporting Agent Sample Input Data" schema
(see references/input-schema.md). Code computes statistics, failure -> open
issue matching and the promotion conclusion; the HTML layout mirrors the
bundled template reference (assets/template-reference.jpg).

Exit codes: 0 ok; 1 input read/parse error; 2 schema error;
3 output rendered but `expected` check mismatched.
"""

import argparse
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

REPORT_TITLES = {
    "dkms_staging_daily_test": "Linux DKMS Staging Daily Test Report",
}

OS_DISPLAY = {"ubuntu": "Ubuntu", "rhel": "RHEL", "debian": "Debian", "sles": "SLES"}

DEFAULT_ISSUE_COLUMNS = [
    "Key", "Summary", "Affected Test Cases", "ASIC", "Priority",
    "Triage Assignment", "Assignee", "Reporter", "Open Days",
]

COLUMN_FIELDS = {
    "Key": "key",
    "Summary": "summary",
    "Affected Test Cases": "affected_test_cases",
    "ASIC": "asic",
    "Priority": "priority",
    "Triage Assignment": "triage_assignment",
    "Assignee": "assignee",
    "Reporter": "reporter",
    "Open Days": "open_days",
    "Created": "created",
}

COLUMN_CLASSES = {
    "key": "col-key",
    "summary": "col-summary",
    "affected_test_cases": "col-affected",
    "open_days": "col-days",
    "created": "col-days",
}


def esc(value):
    return html.escape(str(value), quote=True)


def safe_url(url):
    if not url:
        return None
    url = str(url).strip()
    if re.match(r"^(https?://|mailto:)", url, re.I):
        return url
    return None


def link(url, text):
    href = safe_url(url)
    if href:
        return '<a href="%s">%s</a>' % (esc(href), esc(text))
    return esc(text)


def fmt_date(value):
    if not value:
        return "-"
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").strftime("%m/%d/%y")
    except ValueError:
        return str(value)


def split_test_cases(value):
    if not value:
        return []
    return [t for t in re.split(r"[,;/]+", str(value)) if t.strip()]


def cell(value):
    if value is None or value == "":
        return "-"
    return str(value)


def derive_title(data, override):
    if override:
        return override
    rtype = data.get("report_type", "")
    if rtype in REPORT_TITLES:
        return REPORT_TITLES[rtype]
    words = re.sub(r"[_\-]+", " ", rtype).strip()
    return (words.title() + " Report") if words else "Test Report"


def compute(data):
    """Compute totals, failure->issue matching, blocking reasons and conclusion."""
    results = data.get("test_results") or {}
    families = results.get("per_product_family") or []
    failed_cases = results.get("failed_cases") or []
    open_issues = data.get("open_issues") or []
    config = data.get("report_config") or {}
    rules = config.get("promotion_rules") or {}

    totals = {
        "executed": sum(int(f.get("executed", 0)) for f in families),
        "passed": sum(int(f.get("passed", 0)) for f in families),
        "failed": sum(int(f.get("failed", 0)) for f in families),
    }

    issues_by_case = {}
    for issue in open_issues:
        for tc in split_test_cases(issue.get("affected_test_cases")):
            issues_by_case.setdefault(tc, []).append(issue)

    known_blocking = bool(rules.get("known_issue_is_blocking", False))
    unmatched_requires_review = bool(rules.get("unmatched_failure_requires_review", True))

    evidence = []
    blocking = []
    for fc in failed_cases:
        fid = fc.get("id", "?")
        tc = fc.get("test_case", "")
        matched = issues_by_case.get(tc, [])
        text = ("%s %s" % (tc, fc.get("error_summary", ""))).lower()
        kcl_hit = ("kcl" in text) or ("autoconf" in text)

        if not matched:
            status = "unmatched · needs review · blocking"
            if unmatched_requires_review:
                blocking.append("%s (%s): new failure not matched to an open issue" % (fid, tc))
        elif known_blocking:
            status = "known issue · blocking"
            blocking.append("%s (%s): known issue treated as blocking" % (fid, tc))
        else:
            status = "known issue · non-blocking"
        if kcl_hit:
            status += " · KCL/Autoconf"
            blocking.append("%s (%s): failure related to KCL/Autoconf" % (fid, tc))

        keys = ", ".join(i.get("key", "?") for i in matched) or "-"
        evidence.append({
            "id": fid,
            "test_case": tc,
            "keys": keys,
            "status": status,
        })

    warnings = []
    if len(failed_cases) != totals["failed"]:
        warnings.append(
            "failed_cases count (%d) != sum(failed) (%d)" % (len(failed_cases), totals["failed"])
        )
    for fam in families:
        e, p, f = fam.get("executed", 0), fam.get("passed", 0), fam.get("failed", 0)
        if e != p + f:
            warnings.append("family %s: executed(%s) != passed(%s)+failed(%s)" % (
                fam.get("product_family", "?"), e, p, f))

    return {
        "totals": totals,
        "evidence": evidence,
        "blocking": blocking,
        "warnings": warnings,
        "conclusion": "NOT PROMOTABLE" if blocking else "PROMOTABLE",
    }


def check_expected(data, computed):
    expected = data.get("expected")
    if not isinstance(expected, dict):
        return None
    lines = []
    ok = True

    exp_totals = expected.get("totals") or {}
    diffs = []
    for k in ("executed", "passed", "failed"):
        if k in exp_totals and exp_totals[k] != computed["totals"][k]:
            diffs.append("%s expected %s, got %s" % (k, exp_totals[k], computed["totals"][k]))
    if diffs:
        ok = False
        lines.append("totals: MISMATCH (%s)" % "; ".join(diffs))
    else:
        lines.append("totals: OK")

    t, p, f = computed["totals"]["executed"], computed["totals"]["passed"], computed["totals"]["failed"]
    lines[-1] += " (%d/%d/%d)" % (t, p, f)

    exp_map = expected.get("failure_issue_mapping") or {}
    if exp_map:
        got = {e["id"]: e["keys"] for e in computed["evidence"]}
        bad = []
        for fid, want in exp_map.items():
            have = got.get(fid, "-")
            if want not in [k.strip() for k in have.split(",")]:
                bad.append("%s expected %s, got %s" % (fid, want, have))
        if bad:
            ok = False
            lines.append("mapping: MISMATCH (%s)" % "; ".join(bad))
        else:
            lines.append("mapping: OK (%d/%d)" % (len(exp_map), len(exp_map)))

    exp_concl = expected.get("promotion_conclusion")
    if exp_concl:
        if exp_concl != computed["conclusion"]:
            ok = False
            lines.append("conclusion: MISMATCH (expected %s, got %s)" % (exp_concl, computed["conclusion"]))
        else:
            lines.append("conclusion: OK (%s)" % exp_concl)

    return ok, lines


def render_os_cell(test_scope):
    parts = []
    std = test_scope.get("standard_os") or {}
    if std:
        items = []
        for cat, values in std.items():
            name = OS_DISPLAY.get(str(cat).lower(), str(cat).title())
            items.append("<li>%s: %s</li>" % (esc(name), esc(" / ".join(values))))
        parts.append(
            '<div class="os-block"><div class="os-title">Standard OS</div>'
            "<ul>%s</ul></div>" % "".join(items)
        )
    cust = test_scope.get("customer_os") or []
    if cust:
        parts.append(
            '<div class="os-block"><div class="os-title">Customer OS</div>'
            "<ul><li>%s</li></ul></div>" % esc(" / ".join(cust))
        )
    return "".join(parts) or "-"


def render_open_issues(open_issues, columns):
    head = "".join(
        '<th class="%s">%s</th>' % (COLUMN_CLASSES.get(COLUMN_FIELDS.get(c, ""), ""), esc(c))
        for c in columns
    )
    body = []
    for issue in open_issues:
        cells = []
        for col in columns:
            field = COLUMN_FIELDS.get(col)
            cls = COLUMN_CLASSES.get(field, "")
            if field == "key":
                inner = link(issue.get("url"), cell(issue.get("key")))
            elif field is None:
                inner = "-"
            else:
                inner = esc(cell(issue.get(field)))
            cells.append('<td class="%s">%s</td>' % (cls, inner))
        body.append("<tr>%s</tr>" % "".join(cells))
    if not body:
        body.append('<tr><td colspan="%d">None</td></tr>' % max(len(columns), 1))
    return "<thead><tr>%s</tr></thead><tbody>%s</tbody>" % (head, "".join(body))


def render_html(data, computed, title):
    build = data.get("build") or {}
    scope = data.get("test_scope") or {}
    results = data.get("test_results") or {}
    config = data.get("report_config") or {}
    families = results.get("per_product_family") or []
    open_issues = data.get("open_issues") or []

    columns = config.get("open_issue_columns") or DEFAULT_ISSUE_COLUMNS
    columns = [c for c in columns]

    report_date = fmt_date(build.get("report_date"))
    totals = computed["totals"]

    sanitize = ""
    if data.get("sanitized"):
        note = data.get("sanitization_note") or "Build data, issue keys, names, summaries, and links are placeholders."
        sanitize = '<p class="sanitize-note">Sanitized sample. %s</p>' % esc(note)

    family_rows = "".join(
        "<tr><td>%s</td><td>%s</td><td class=\"passed\">%s</td><td class=\"failed\">%s</td></tr>"
        % (esc(fam.get("product_family", "-")), esc(fam.get("executed", 0)),
           esc(fam.get("passed", 0)), esc(fam.get("failed", 0)))
        for fam in families
    )

    promotable = computed["conclusion"] == "PROMOTABLE"
    conclusion_cls = "conclusion" if promotable else "conclusion not-promotable"

    notes = config.get("notes") or []
    contact = config.get("contact")
    note_html = ""
    if notes:
        note_html += '<p class="read-note">%s</p>' % esc(notes[0])
    if contact:
        note_html += '<p class="read-note">Contact: <a href="mailto:%s">%s</a></p>' % (esc(contact), esc(contact))
    for extra in notes[1:]:
        note_html += '<p class="read-note">%s</p>' % esc(extra)

    product_families = scope.get("product_families") or []
    commit = link(build.get("commit_url"), cell(build.get("commit")))

    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · {date}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #ffffff; color: #333333; font-family: "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, "PingFang SC", "Microsoft YaHei", sans-serif; font-size: 15px; line-height: 1.55; }}
  .page {{ max-width: 1160px; margin: 0 auto; }}
  .report-header {{ background: #D9E2F2; display: flex; align-items: center; justify-content: space-between; gap: 24px; padding: 15px 28px; }}
  .report-header h1 {{ margin: 0; font-size: 23px; font-weight: 700; color: #1F3864; }}
  .report-date {{ font-size: 16px; color: #1F3864; white-space: nowrap; }}
  .content {{ padding: 0 28px 40px; }}
  .sanitize-note {{ color: #8A4B00; margin: 18px 0 0; }}
  h2.section {{ font-size: 19px; font-weight: 700; color: #1F3864; margin: 30px 0 12px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #9DB8D9; padding: 11px 14px; vertical-align: middle; text-align: left; font-size: 15px; }}
  th {{ background: #D9E2F2; color: #1F3864; font-weight: 700; }}
  .build-summary td.label {{ background: #EEF3F9; color: #1F3864; width: 250px; }}
  .os-title {{ color: #1F3864; font-weight: 700; margin: 2px 0 6px; }}
  .os-block ul {{ margin: 0 0 12px 0; padding-left: 22px; }}
  .os-block:last-child ul {{ margin-bottom: 2px; }}
  .stats .passed {{ color: #2E7D32; font-weight: 700; }}
  .stats .failed {{ color: #C62828; font-weight: 700; }}
  td.passed {{ color: #2E7D32; font-weight: 700; }}
  td.failed {{ color: #C62828; font-weight: 700; }}
  .per-family th {{ text-align: right; }}
  .per-family th:first-child {{ text-align: left; }}
  .per-family td {{ text-align: right; }}
  .per-family td:first-child {{ text-align: left; }}
  .conclusion {{ margin-top: 4px; text-align: center; font-size: 27px; font-weight: 700; letter-spacing: 1px; padding: 20px 16px; background: #E8F5E9; border: 2px solid #81C784; color: #2E7D32; }}
  .conclusion.not-promotable {{ background: #FBE9E7; border-color: #E57373; color: #C62828; }}
  .open-issues .col-key {{ width: 9%; }}
  .open-issues .col-summary {{ width: 25%; }}
  .open-issues .col-affected {{ width: 11%; }}
  .open-issues .col-days {{ width: 8%; text-align: right; }}
  .read-note {{ margin: 8px 0; }}
  a {{ color: #1F4E9C; }}
  @media print {{ .page {{ max-width: none; }} }}
</style>
</head>
<body>
<div class="page">
  <div class="report-header">
    <h1>{title}</h1>
    <span class="report-date">{date}</span>
  </div>
  <div class="content">
    {sanitize}
    <h2 class="section">Build Summary</h2>
    <table class="build-summary">
      <tbody>
        <tr><td class="label">Build ID</td><td>{build_id}</td></tr>
        <tr><td class="label">Commit</td><td>{commit}</td></tr>
        <tr><td class="label">Report Date</td><td>{date}</td></tr>
        <tr><td class="label">Branch</td><td>{branch}</td></tr>
        <tr><td class="label">OS</td><td>{os_cell}</td></tr>
        <tr><td class="label">Product Family</td><td>{families}</td></tr>
        <tr><td class="label">Executed / Passed / Failed</td><td class="stats">{executed} / <span class="passed">{passed}</span> / <span class="failed">{failed}</span></td></tr>
      </tbody>
    </table>
    <h2 class="section">Promotion Conclusion</h2>
    <div class="{conclusion_cls}">{conclusion}</div>
    <h2 class="section">Per-Product Family Results</h2>
    <table class="per-family">
      <thead><tr><th>Product Family</th><th>Executed</th><th>Passed</th><th>Failed</th></tr></thead>
      <tbody>{family_rows}</tbody>
    </table>
    <h2 class="section">Open Issue List</h2>
    <table class="open-issues">{open_issues}</table>
    <h2 class="section">Reading This Report</h2>
    <div class="read-notes">{note_html}</div>
  </div>
</div>
</body>
</html>
""".format(
        title=esc(title),
        date=esc(report_date),
        sanitize=sanitize,
        build_id=esc(cell(build.get("build_id"))),
        commit=commit,
        branch=esc(cell(build.get("branch"))),
        os_cell=render_os_cell(scope),
        families=esc(" / ".join(product_families)) if product_families else "-",
        executed=esc(totals["executed"]),
        passed=esc(totals["passed"]),
        failed=esc(totals["failed"]),
        conclusion_cls=conclusion_cls,
        conclusion=esc(computed["conclusion"]),
        family_rows=family_rows,
        open_issues=render_open_issues(open_issues, columns),
        note_html=note_html,
    )


def print_summary(data, computed, title, out_path, expected_result):
    build = data.get("build") or {}
    print("== Report ==")
    print("Title: %s" % title)
    print("Build: %s (%s, %s)" % (
        build.get("build_id", "-"), fmt_date(build.get("report_date")), build.get("branch", "-")))
    print()
    print("== Statistics ==")
    t = computed["totals"]
    print("Totals: executed=%d passed=%d failed=%d" % (t["executed"], t["passed"], t["failed"]))
    for w in computed["warnings"]:
        print("WARNING: %s" % w)
    print()
    print("== Failure -> Open Issue matching ==")
    for e in computed["evidence"]:
        print("%-4s %-14s -> %-10s [%s]" % (e["id"], e["test_case"], e["keys"], e["status"]))
    print()
    print("== Promotion conclusion ==")
    if computed["blocking"]:
        print("Blocking failures:")
        for b in computed["blocking"]:
            print("  - %s" % b)
    else:
        print("Blocking failures: none")
    print("Conclusion: %s" % computed["conclusion"])
    print()
    if expected_result is not None:
        ok, lines = expected_result
        print("== Expected check (%s) ==" % ("PASS" if ok else "FAIL"))
        for line in lines:
            print(line)
        print()
    print("== Output ==")
    print(str(out_path))


def main():
    parser = argparse.ArgumentParser(description="Render the Linux DKMS Staging Daily Test Report HTML.")
    parser.add_argument("input", help="input JSON path (Reporting Agent Sample Input Data schema)")
    parser.add_argument("-o", "--output", help="output HTML path (default: <input>.report.html)")
    parser.add_argument("--title", help="override report title")
    args = parser.parse_args()

    in_path = Path(args.input)
    try:
        data = json.loads(in_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print("ERROR: cannot read input JSON: %s" % exc, file=sys.stderr)
        return 1

    if not isinstance(data, dict):
        print("ERROR: input JSON must be an object", file=sys.stderr)
        return 2
    for key in ("build", "test_scope", "test_results"):
        if key not in data:
            print("ERROR: missing required section '%s'" % key, file=sys.stderr)
            return 2
    version = data.get("schema_version")
    if version and str(version) != "1.0":
        print("WARNING: unverified schema_version %s (expected 1.0)" % version, file=sys.stderr)

    title = derive_title(data, args.title)
    computed = compute(data)
    expected_result = check_expected(data, computed)

    page = render_html(data, computed, title)
    out_path = Path(args.output) if args.output else in_path.with_suffix(".report.html")
    try:
        out_path.write_text(page, encoding="utf-8")
    except OSError as exc:
        print("ERROR: cannot write output: %s" % exc, file=sys.stderr)
        return 1

    print_summary(data, computed, title, out_path, expected_result)

    if expected_result is not None and not expected_result[0]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
