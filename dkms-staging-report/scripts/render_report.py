#!/usr/bin/env python3
"""Render the Linux DKMS Staging Daily Test Report as a single HTML file.

Input: JSON following the data contract in references/data.schema.json
(see references/input-schema.md), validated with the same schema + semantic +
cross-field pipeline as offline-report-html. Code computes statistics,
failure -> open issue matching and the promotion conclusion; the HTML is
rendered with the shared Jinja2 template assets/template.html (template
v3.0.0, kept in sync with the offline-report-html skill).

Exit codes: 0 ok; 1 input read/parse error; 2 validation failed;
3 output rendered but `expected` check mismatched.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from jsonschema import Draft202012Validator

SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = SKILL_ROOT / "assets" / "template.html"
SCHEMA_PATH = SKILL_ROOT / "references" / "data.schema.json"
TEMPLATE_VERSION = "3.0.0"

REPORT_TITLES = {
    "dkms_staging_daily_test": "Linux DKMS Staging Daily Test Report",
}

OS_VENDOR_LABELS = {"ubuntu": "Ubuntu", "rhel": "RHEL", "debian": "Debian", "sles": "SLES"}

DEFAULT_ISSUE_COLUMNS = [
    "Key", "Summary", "Affected Test Cases", "ASIC", "Priority",
    "Triage Assignment", "Assignee", "Reporter", "Open Days",
]

ISSUE_COLUMN_TYPES = {
    "Key": "text",
    "Summary": "text",
    "Affected Test Cases": "text",
    "ASIC": "text",
    "Priority": "text",
    "Triage Assignment": "text",
    "Assignee": "text",
    "Reporter": "text",
    "Open Days": "num",
}


def int_fmt(value):
    return f"{value:,.0f}"


def pct(value, digits=1):
    return f"{value:.{digits}f}%"


def canonical_json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def data_digest(data):
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()


def built_at_text():
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    stamp = datetime.fromtimestamp(int(epoch)) if epoch else datetime.now()
    return stamp.strftime("%Y-%m-%d %H:%M")


def expand_asic_tokens(value):
    """Expand shorthand ASIC strings such as 'Navi2x/3x/4x' into full tokens."""
    parts = [part.strip() for part in value.split("/")]
    if any(not part for part in parts):
        raise ValueError("ASIC string contains an empty segment")
    match = re.match(r"^([A-Za-z]+)", parts[0])
    prefix = match.group(1) if match else ""
    tokens = []
    for index, part in enumerate(parts):
        if index > 0 and re.match(r"^\d", part):
            if not prefix:
                raise ValueError(
                    "cannot expand ASIC shorthand segment '%s' without an alphabetic prefix" % part
                )
            part = prefix + part
        tokens.append(part)
    return tokens


def vendor_label(key):
    return OS_VENDOR_LABELS.get(key, key[:1].upper() + key[1:])


@dataclass(frozen=True)
class Diagnostic:
    """A validation problem tied to a data path (empty for document-level)."""

    path: str
    message: str


def _path_text(parts):
    loc = ""
    for part in parts:
        loc += f"[{part}]" if isinstance(part, int) else (f".{part}" if loc else str(part))
    return loc


def _schema_diagnostics(data):
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Unable to load JSON Schema %s: %s" % (SCHEMA_PATH, exc)) from exc
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: [str(p) for p in e.absolute_path])
    return [Diagnostic(_path_text(err.absolute_path), err.message) for err in errors]


def _semantic_diagnostics(data):
    errors = []
    for i, issue in enumerate(data["open_issues"]):
        base = "open_issues[%d]" % i
        try:
            expand_asic_tokens(issue["asic"])
        except ValueError as exc:
            errors.append(Diagnostic("%s.asic" % base, str(exc)))
        created = issue["created"]
        try:
            dt.date.fromisoformat(created)
        except ValueError:
            errors.append(Diagnostic("%s.created" % base, "is not a valid calendar date: %s" % created))
    return errors


def _cross_diagnostics(data):
    """Cross-field consistency checks, each tied to the field that should change."""
    errors = []

    def add(path, message):
        errors.append(Diagnostic(path, message))

    families = data["test_results"]["per_product_family"]
    failed_cases = data["test_results"]["failed_cases"]
    scope_names = data["test_scope"]["product_families"]
    result_names = [fam["product_family"] for fam in families]

    for i, fam in enumerate(families):
        if fam["passed"] + fam["failed"] != fam["executed"]:
            add(
                "test_results.per_product_family[%d].passed" % i,
                "Inconsistent counts: %s passed %s + failed %s != executed %s" % (
                    fam["product_family"], fam["passed"], fam["failed"], fam["executed"]),
            )

    dup_families = sorted({n for n in result_names if result_names.count(n) > 1})
    if dup_families:
        add(
            "test_results.per_product_family",
            "Duplicate product families in test_results.per_product_family: " + ", ".join(dup_families),
        )
    missing_results = [n for n in scope_names if n not in result_names]
    extra_results = [n for n in result_names if n not in scope_names]
    if missing_results or extra_results:
        parts = []
        if missing_results:
            parts.append("missing results for " + ", ".join(missing_results))
        if extra_results:
            parts.append("results not in test_scope " + ", ".join(extra_results))
        add("test_results.per_product_family", "Product family scope mismatch: " + "; ".join(parts))

    failed_ids = [fc["id"] for fc in failed_cases]
    dup_failed = sorted({i for i in failed_ids if failed_ids.count(i) > 1})
    if dup_failed:
        add("test_results.failed_cases", "Duplicate failed case ids: " + ", ".join(dup_failed))
    unknown_failed_families = sorted(
        {fc["product_family"] for fc in failed_cases} - set(scope_names)
    )
    if unknown_failed_families:
        add(
            "test_results.failed_cases",
            "failed_cases references product family not in test_scope: "
            + ", ".join(unknown_failed_families),
        )

    failed_counts = Counter(fc["product_family"] for fc in failed_cases)
    for i, fam in enumerate(families):
        actual = failed_counts.get(fam["product_family"], 0)
        if actual != fam["failed"]:
            add(
                "test_results.per_product_family[%d].failed" % i,
                "Failed case count mismatch: %s lists %d failed case(s) "
                "but per_product_family.failed is %s" % (fam["product_family"], actual, fam["failed"]),
            )
    total_failed_cases = len(failed_cases)
    total_failed_reported = sum(fam["failed"] for fam in families)
    if total_failed_cases != total_failed_reported:
        add(
            "test_results.failed_cases",
            "Failed case count mismatch: failed_cases has %d entry(ies) "
            "but product families total %d failed" % (total_failed_cases, total_failed_reported),
        )

    issue_keys = [issue["key"] for issue in data["open_issues"]]
    dup_keys = sorted({k for k in issue_keys if issue_keys.count(k) > 1})
    if dup_keys:
        add("open_issues", "Duplicate issue keys: " + ", ".join(dup_keys))
    known_issue_keys = set(issue_keys)

    expected = data["expected"]
    total_executed = sum(f["executed"] for f in families)
    total_passed = sum(f["passed"] for f in families)
    total_failed = sum(f["failed"] for f in families)
    computed_totals = {
        "executed": total_executed,
        "passed": total_passed,
        "failed": total_failed,
    }
    for key in ("executed", "passed", "failed"):
        got = expected["totals"][key]
        if got != computed_totals[key]:
            add(
                "expected.totals.%s" % key,
                "Expected totals mismatch: expected.totals.%s is %s but computed %s" % (
                    key, got, computed_totals[key]),
            )

    mapping = expected["failure_issue_mapping"]
    failed_id_set = set(failed_ids)
    unknown_case_refs = sorted(set(mapping) - failed_id_set)
    if unknown_case_refs:
        add(
            "expected.failure_issue_mapping",
            "failure_issue_mapping references unknown failed case(s): " + ", ".join(unknown_case_refs),
        )
    unknown_issue_refs = sorted({v for v in mapping.values() if v not in known_issue_keys})
    if unknown_issue_refs:
        add(
            "expected.failure_issue_mapping",
            "failure_issue_mapping references unknown open issue(s): " + ", ".join(unknown_issue_refs),
        )

    rules = data["report_config"]["promotion_rules"]
    conclusion = expected["promotion_conclusion"]
    unmatched = sorted(failed_id_set - set(mapping))
    if unmatched and rules["unmatched_failure_requires_review"] and conclusion == "PROMOTABLE":
        add(
            "expected.promotion_conclusion",
            "Unmatched failures require review per promotion_rules, so "
            "expected.promotion_conclusion cannot be PROMOTABLE: " + ", ".join(unmatched),
        )
    if rules["known_issue_is_blocking"] and mapping and conclusion == "PROMOTABLE":
        add(
            "expected.promotion_conclusion",
            "Known issues are blocking per promotion_rules, so "
            "expected.promotion_conclusion cannot be PROMOTABLE",
        )
    return errors


def validate_report_data(data):
    """Return every structural, semantic, and cross-field problem with a value."""
    schema_errors = _schema_diagnostics(data)
    if schema_errors:
        return schema_errors
    diagnostics = _semantic_diagnostics(data)
    diagnostics.extend(_cross_diagnostics(data))
    return diagnostics


def safe_url(url):
    if not url:
        return ""
    url = str(url).strip()
    if re.match(r"^https?://", url, re.I):
        return url
    return ""


def split_test_cases(value):
    if not value:
        return []
    return [t for t in re.split(r"[,;/]+", str(value)) if t.strip()]


def text(value):
    if value is None:
        return "-"
    value = str(value).strip()
    return value if value else "-"


def count(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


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


def _mapping_from_issues(issues, raw_failed):
    """Fallback when `expected` is absent: match failures by affected test cases."""
    mapping = {}
    for fc in raw_failed:
        fc = fc if isinstance(fc, dict) else {}
        case_id = text(fc.get("id"))
        tc = str(fc.get("test_case", "")).strip()
        if not tc:
            continue
        for issue in issues:
            if tc in split_test_cases(issue["affected_test_cases"]):
                mapping[case_id] = issue["key"]
                break
    return mapping


def build_context(data, computed, title, digest, built_at):
    """Build the template context shared with the offline-report-html template."""
    build_raw = data.get("build") if isinstance(data.get("build"), dict) else {}
    build = {
        "build_id": text(build_raw.get("build_id")),
        "commit": text(build_raw.get("commit")),
        "commit_url": safe_url(build_raw.get("commit_url")),
        "report_date": text(build_raw.get("report_date")),
        "branch": text(build_raw.get("branch")),
        "jenkins_job_url": safe_url(build_raw.get("jenkins_job_url")),
    }

    scope = data.get("test_scope") if isinstance(data.get("test_scope"), dict) else {}
    standard_os = scope.get("standard_os") if isinstance(scope.get("standard_os"), dict) else {}
    os_standard = [
        {"vendor": vendor_label(str(key)), "versions": [str(v) for v in (versions or [])]}
        for key, versions in standard_os.items()
    ]
    os_customer = [str(v) for v in (scope.get("customer_os") or [])]
    product_family_names = [str(v) for v in (scope.get("product_families") or [])]

    results = data.get("test_results") if isinstance(data.get("test_results"), dict) else {}
    families = []
    for fam in results.get("per_product_family") or []:
        fam = fam if isinstance(fam, dict) else {}
        executed = count(fam.get("executed"))
        passed = count(fam.get("passed"))
        failed = count(fam.get("failed"))
        families.append({
            "product_family": text(fam.get("product_family")),
            "executed": executed,
            "passed": passed,
            "failed": failed,
            "pass_rate": passed / executed * 100 if executed else 0.0,
        })

    totals = computed["totals"]
    total_executed = totals["executed"]
    total_passed = totals["passed"]
    total_failed = totals["failed"]
    pass_rate = total_passed / total_executed * 100 if total_executed else 0.0

    issues = []
    for issue in data.get("open_issues") or []:
        issue = issue if isinstance(issue, dict) else {}
        asic_raw = text(issue.get("asic"))
        try:
            asic_tokens = expand_asic_tokens(asic_raw) if asic_raw != "-" else []
        except ValueError:
            asic_tokens = [asic_raw] if asic_raw != "-" else []
        triage_raw = issue.get("triage_assignment")
        triage_text = str(triage_raw) if triage_raw is not None and str(triage_raw).strip() else "-"
        key = text(issue.get("key"))
        tracker = text(issue.get("tracker"))
        summary = text(issue.get("summary"))
        affected = text(issue.get("affected_test_cases"))
        priority = text(issue.get("priority"))
        assignee = text(issue.get("assignee"))
        reporter = text(issue.get("reporter"))
        created = text(issue.get("created"))
        open_days = count(issue.get("open_days"))
        search_parts = [
            key, tracker, summary, affected, asic_raw, *asic_tokens,
            priority, triage_text,
            *(["unassigned"] if triage_raw is None else []),
            assignee, reporter, created,
        ]
        if open_days >= 90:
            aging = "age-critical"
        elif open_days >= 30:
            aging = "age-warn"
        else:
            aging = ""
        issues.append({
            "key": key,
            "url": safe_url(issue.get("url")),
            "summary": summary,
            "affected_test_cases": affected,
            "asic_tokens": asic_tokens,
            "asic_text": "/".join(asic_tokens) or "-",
            "priority": priority,
            "triage_text": triage_text,
            "assignee": assignee,
            "reporter": reporter,
            "open_days": open_days,
            "aging": aging,
            "search_text": " ".join(search_parts).lower(),
        })

    issue_count = len(issues)
    long_open_count = sum(1 for it in issues if it["open_days"] >= 90)

    aging_defs = [
        ("0-7d", 0, 7, "#2bb39a"),
        ("8-30d", 8, 30, "#2f6fed"),
        ("31-89d", 31, 89, "#f0a92e"),
        ("90d+", 90, None, "#d92d20"),
    ]
    aging_buckets = [
        {
            "label": label,
            "color": color,
            "value": sum(
                1 for it in issues
                if it["open_days"] >= lo and (hi is None or it["open_days"] <= hi)
            ),
        }
        for label, lo, hi, color in aging_defs
    ]

    priorities = sorted({it["priority"] for it in issues})
    asic_options = []
    for it in issues:
        for token in it["asic_tokens"]:
            if token not in asic_options:
                asic_options.append(token)

    expected = data.get("expected") if isinstance(data.get("expected"), dict) else {}
    mapping = expected.get("failure_issue_mapping")
    raw_failed = results.get("failed_cases") or []
    if not isinstance(mapping, dict):
        mapping = _mapping_from_issues(issues, raw_failed)
    url_by_key = {it["key"]: it["url"] for it in issues}
    failed_cases = []
    for fc in raw_failed:
        fc = fc if isinstance(fc, dict) else {}
        case_id = text(fc.get("id"))
        issue_key = str(mapping.get(case_id, "") or "")
        failed_cases.append({
            "id": case_id,
            "test_case": text(fc.get("test_case")),
            "product_family": text(fc.get("product_family")),
            "asic": text(fc.get("asic")),
            "os": text(fc.get("os")),
            "error_summary": text(fc.get("error_summary")),
            "log_url": safe_url(fc.get("log_url")),
            "issue_key": issue_key,
            "issue_url": url_by_key.get(issue_key, ""),
            "mapped": bool(issue_key),
        })

    config = data.get("report_config") if isinstance(data.get("report_config"), dict) else {}
    rules_raw = config.get("promotion_rules") if isinstance(config.get("promotion_rules"), dict) else {}
    rules = {
        "known_issue_is_blocking": bool(rules_raw.get("known_issue_is_blocking", False)),
        "unmatched_failure_requires_review": bool(
            rules_raw.get("unmatched_failure_requires_review", True)
        ),
        "blocking_conditions": [str(c) for c in (rules_raw.get("blocking_conditions") or [])],
    }
    rule_parts = [
        "Known issues are blocking" if rules["known_issue_is_blocking"]
        else "Known issues are not blocking",
        "Unmatched failures require review" if rules["unmatched_failure_requires_review"]
        else "Unmatched failures do not require review",
    ]
    promotion_rules_text = "; ".join(rule_parts) + "."
    if rules["blocking_conditions"]:
        promotion_rules_text += (
            " Blocking conditions: " + "; ".join(rules["blocking_conditions"]) + "."
        )

    configured_columns = config.get("open_issue_columns") or DEFAULT_ISSUE_COLUMNS
    issue_columns = []
    unknown_columns = []
    for name in configured_columns:
        if name in ISSUE_COLUMN_TYPES:
            issue_columns.append({"name": name, "type": ISSUE_COLUMN_TYPES[name]})
        else:
            unknown_columns.append(str(name))
    if unknown_columns:
        computed["warnings"].append(
            "unsupported open_issue_columns ignored: " + ", ".join(unknown_columns)
        )

    conclusion = computed["conclusion"]
    promotion = {
        "conclusion": conclusion,
        "status": "promotable" if conclusion == "PROMOTABLE" else "blocked",
    }

    notes = [str(n) for n in (config.get("notes") or [])]
    contact = config.get("contact")
    if contact is None:
        contact = ""

    return {
        "report_title": title,
        "notice": str(data.get("sanitization_note") or ""),
        "build": build,
        "os_standard": os_standard,
        "os_customer": os_customer,
        "families": families,
        "product_family_names": product_family_names,
        "total_executed": total_executed,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "pass_rate": pass_rate,
        "promotion": promotion,
        "promotion_rules_text": promotion_rules_text,
        "failed_cases": failed_cases,
        "failed_case_count": len(failed_cases),
        "issues": issues,
        "issue_count": issue_count,
        "long_open_count": long_open_count,
        "issue_columns": issue_columns,
        "aging_buckets": aging_buckets,
        "priorities": priorities,
        "asic_options": asic_options,
        "footer_notes": notes,
        "contact": str(contact),
        "template_version": TEMPLATE_VERSION,
        "data_digest": digest,
        "built_at": built_at,
    }


def render_html(data, computed, title):
    if not TEMPLATE_PATH.is_file():
        raise FileNotFoundError("Template not found: %s" % TEMPLATE_PATH)
    digest = data_digest(data)
    stamp = built_at_text()
    context = build_context(data, computed, title, digest, stamp)
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_PATH.parent)),
        undefined=StrictUndefined,
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(int_fmt=int_fmt, pct=pct)
    html = env.get_template(TEMPLATE_PATH.name).render(**context)
    header = "<!-- build: template v%s | data sha256:%s | %s -->\n" % (
        TEMPLATE_VERSION, digest[:10], stamp,
    )
    return header + html


def print_summary(data, computed, title, out_path, expected_result):
    build = data.get("build") or {}
    print("== Report ==")
    print("Title: %s" % title)
    print("Build: %s (%s, %s)" % (
        build.get("build_id", "-"), build.get("report_date", "-"), build.get("branch", "-")))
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

    try:
        diagnostics = validate_report_data(data)
    except RuntimeError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1
    if diagnostics:
        print("ERROR: schema validation failed:", file=sys.stderr)
        for d in diagnostics:
            print("  - %s: %s" % (d.path or "<root>", d.message), file=sys.stderr)
        return 2

    title = derive_title(data, args.title)
    computed = compute(data)
    expected_result = check_expected(data, computed)

    try:
        page = render_html(data, computed, title)
    except Exception as exc:
        print("ERROR: cannot render report: %s" % exc, file=sys.stderr)
        return 1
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
