#!/usr/bin/env python3
"""Test Case Lint - deterministic linter for manual test case suites (CSV/TSV).

Same rules as the Agensi "Test Case Lint" skill v1.1 (scripts/tc_lint.py).
Used by app/routers/qa_lint.py and runnable as a CLI.

Reads one exported test case file, checks every case against fixed rules and
writes a Markdown report and a JSON report next to it (or into --out).
Standard library only. Reads only the input file, writes only the two reports,
makes no network calls.

Usage:
  python -m app.qa.test_case_lint cases.csv [--out DIR] [--near 0.85]
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import unicodedata
from datetime import datetime

VERSION = "1.1"

# Header aliases (lowercased, spaces/underscores/dashes removed before lookup).
ALIASES = {
    "id": ["id", "tcid", "testcaseid", "caseid", "no", "no.", "number", "key", "رقم", "المعرف"],
    "title": ["title", "testobjective", "objective", "summary", "name", "testcase", "scenario", "العنوان", "الهدف"],
    "precondition": ["precondition", "preconditions", "prerequisite", "prerequisites", "setup", "الشروطالمسبقة"],
    "data": ["testdata", "data", "inputdata", "input", "بياناتالاختبار"],
    "steps": ["steps", "teststeps", "procedure", "actions", "stepstoreproduce", "الخطوات"],
    "expected": ["expected", "expectedresult", "expectedresults", "expectedoutcome", "result", "النتيجةالمتوقعة"],
    "priority": ["priority", "severity", "p", "الأولوية"],
    "type": ["type", "category", "testtype", "النوع"],
}

VAGUE = [
    "works correctly", "work correctly", "works fine", "works properly", "working fine",
    "as expected", "should work", "is correct", "correctly", "properly", "successfully",
    "no errors", "no issues", "looks good", "looks ok", "is ok", "behaves normally",
    "user-friendly", "fast enough", "appropriate", "valid result", "proper message",
    "يعمل بشكل صحيح", "بشكل صحيح", "كما هو متوقع", "بدون مشاكل", "بشكل سليم", "ينجح",
]
PLACEHOLDER = re.compile(r"\b(tbd|tbc|todo|fixme|xxx|lorem ipsum|n/?a)\b|\?\?\?|<[^<>]{0,30}>", re.I)
INPUT_VERBS = re.compile(r"\b(enter|type|input|fill|upload|paste|select|choose)\b|أدخل|اكتب|ارفع|اختر", re.I)
CONCRETE = re.compile(r"\"[^\"]+\"|'[^']+'|“[^”]+”|«[^»]+»|\d")
MULTI_ACTION = re.compile(r"\b(and then|then|after that|and also)\b|ثم|وبعدها", re.I)
STEP_SPLIT = re.compile(r"(?:^|\n|<br\s*/?>)\s*(?:\d+[.)]|[-*•])\s*", re.I)

RULES = {
    "TC01": ("error", "Required field empty (title, steps or expected result)"),
    "TC02": ("error", "Duplicate test case ID"),
    "TC03": ("error", "Exact duplicate case (same steps and expected result)"),
    "TC04": ("error", "Expected result is vague and cannot be verified"),
    "TC05": ("warn", "Expected result bundles too many checks (more than 3)"),
    "TC06": ("warn", "Step contains several actions"),
    "TC07": ("warn", "Input step without concrete test data"),
    "TC08": ("warn", "Placeholder or unfinished text"),
    "TC09": ("warn", "Near-duplicate of another case"),
    "TC10": ("info", "Priority or type missing"),
}
WEIGHT = {"error": 10, "warn": 4, "info": 1}


def norm_header(h):
    h = unicodedata.normalize("NFKC", (h or "")).strip().lower().lstrip("﻿")
    return re.sub(r"[\s_\-/]+", "", h)


def map_columns(headers):
    found = {}
    normed = [norm_header(h) for h in headers]
    for field, names in ALIASES.items():
        for i, h in enumerate(normed):
            if h in names and i not in found.values():
                found[field] = i
                break
    return found


def read_rows(path):
    with open(path, "rb") as f:
        raw = f.read()
    return parse_text(raw.decode("utf-8-sig", errors="replace"))


def parse_text(text):
    """Parse CSV/TSV text into (header, rows, error)."""
    text = (text or "").lstrip("\ufeff")
    if not text.strip():
        return None, [], "empty file"
    sample = text[:4096]
    first = sample.splitlines()[0]
    delim = max(",;\t|", key=first.count) if any(d in first for d in ",;\t|") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return None, [], "no rows"
    return rows[0], rows[1:], None


NUMBERING = re.compile(r"(?:^|\n|<br\s*/?>)\s*\d+[.)]\s*", re.I)


def has_concrete(s):
    return bool(CONCRETE.search(NUMBERING.sub(" ", s or "")))


def tokens(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    return set(re.findall(r"\w+", s, re.UNICODE))


def split_steps(s):
    parts = [p.strip() for p in STEP_SPLIT.split(s or "") if p.strip()]
    if len(parts) <= 1:
        parts = [p.strip() for p in re.split(r"\n|;", s or "") if p.strip()]
    return parts


def count_checks(s):
    parts = [p for p in re.split(r"\n|;|•|<br\s*/?>|\.\s+(?=[A-Z؀-ۿ])", s or "") if p.strip()]
    return len(parts)


def vague_hit(exp):
    e = " " + unicodedata.normalize("NFKC", exp).lower() + " "
    hits = [v for v in VAGUE if v in e]
    if not hits:
        return None
    # Vague only when nothing observable is stated (no quote, number, or named UI element).
    if has_concrete(exp):
        return None
    return hits[0]


def lint(header, body, near):
    cols = map_columns(header)
    missing_cols = [c for c in ("title", "steps", "expected") if c not in cols]
    skipped = set()
    if "expected" not in cols:
        skipped.update({"TC04", "TC05"})
    if "steps" not in cols:
        skipped.update({"TC06", "TC07"})
    if "priority" not in cols and "type" not in cols:
        skipped.add("TC10")
    if "id" not in cols:
        skipped.add("TC02")

    def get(r, f):
        i = cols.get(f)
        return (r[i] if i is not None and i < len(r) else "").strip()

    cases = []
    for n, r in enumerate(body, start=2):
        cid = get(r, "id") or f"row{n}"
        cases.append({"row": n, "id": cid, **{f: get(r, f) for f in ALIASES if f != "id"}, "findings": []})

    def add(c, rule, detail):
        c["findings"].append({"rule": rule, "severity": RULES[rule][0], "detail": detail})

    seen_ids, seen_exact = {}, {}
    for c in cases:
        empty = [f for f in ("title", "steps", "expected") if f in cols and not c[f]]
        if empty:
            add(c, "TC01", "empty: " + ", ".join(empty))
        if "TC02" not in skipped and c["id"]:
            if c["id"] in seen_ids:
                add(c, "TC02", f"same ID as row {seen_ids[c['id']]}")
            else:
                seen_ids[c["id"]] = c["row"]
        key = (" ".join(sorted(tokens(c["steps"]))), " ".join(sorted(tokens(c["expected"]))))
        if any(key) and (c["steps"] or c["expected"]):
            if key in seen_exact:
                add(c, "TC03", f"same steps and expected result as {seen_exact[key]}")
            else:
                seen_exact[key] = c["id"]
        if "TC04" not in skipped and c["expected"]:
            v = vague_hit(c["expected"])
            if v:
                add(c, "TC04", f'"{v}" with no observable value (message text, number, state)')
        if "TC05" not in skipped and c["expected"]:
            k = count_checks(c["expected"])
            if k > 3:
                add(c, "TC05", f"{k} checks in one expected result; split the case")
        if "TC06" not in skipped and c["steps"]:
            bad = [i + 1 for i, s in enumerate(split_steps(c["steps"])) if MULTI_ACTION.search(s)]
            if bad:
                add(c, "TC06", "steps " + ", ".join(map(str, bad)))
        if "TC07" not in skipped and c["steps"] and INPUT_VERBS.search(c["steps"]):
            if not c["data"] and not has_concrete(c["steps"]):
                add(c, "TC07", "steps ask for input but no value is given in steps or test data")
        blob = " ".join(c[f] for f in ("title", "precondition", "data", "steps", "expected"))
        m = PLACEHOLDER.search(blob)
        if m:
            add(c, "TC08", f'found "{m.group(0)}"')
        if "TC10" not in skipped and not c["priority"] and not c["type"]:
            add(c, "TC10", "set a priority or type")

    # Near duplicates (skip pairs already exact duplicates).
    toks = [tokens(c["title"] + " " + c["steps"] + " " + c["expected"]) for c in cases]
    for i in range(len(cases)):
        if len(toks[i]) < 4:
            continue
        for j in range(i):
            if len(toks[j]) < 4:
                continue
            inter = len(toks[i] & toks[j])
            sim = inter / len(toks[i] | toks[j])
            if near <= sim < 1.0 and not any(f["rule"] == "TC03" for f in cases[i]["findings"]):
                add(cases[i], "TC09", f"{sim:.0%} similar to {cases[j]['id']}")
                break

    for c in cases:
        sev = {f["severity"] for f in c["findings"]}
        c["status"] = "FAIL" if "error" in sev else "WARN" if "warn" in sev else "PASS"

    penalty = sum(WEIGHT[f["severity"]] for c in cases for f in c["findings"])
    score = max(0, round(100 - penalty / max(len(cases), 1) * 2)) if cases else 0
    return {
        "columns_found": {k: header[v] for k, v in cols.items()},
        "missing_columns": missing_cols,
        "partial": bool({"expected", "steps"} & set(missing_cols)),
        "skipped_rules": sorted(skipped),
        "cases": cases,
        "summary": {
            "total": len(cases),
            "pass": sum(c["status"] == "PASS" for c in cases),
            "warn": sum(c["status"] == "WARN" for c in cases),
            "fail": sum(c["status"] == "FAIL" for c in cases),
            "score": score,
            "by_rule": {r: sum(f["rule"] == r for c in cases for f in c["findings"]) for r in RULES},
        },
    }


def verdict(s, partial=False):
    if s["total"] == 0:
        return "NO CASES"
    if s["fail"] == 0 and s["score"] >= 85:
        # A suite cannot be READY when the expected result or steps were never checked.
        return "PARTIAL CHECK" if partial else "READY"
    if s["fail"] <= max(1, s["total"] // 10):
        return "FIX FIRST"
    return "NOT READY"


def to_md(res, src):
    s = res["summary"]
    L = [f"# Test Case Lint report: {os.path.basename(src)}", "",
         f"Generated {datetime.now():%Y-%m-%d %H:%M} by tc_lint {VERSION}", "",
         f"**Verdict: {verdict(s, res['partial'])}**  ·  Score {s['score']}/100  ·  "
         f"{s['total']} cases: {s['pass']} pass, {s['warn']} warn, {s['fail']} fail", ""]
    if res["missing_columns"]:
        L += [f"> Missing columns: {', '.join(res['missing_columns'])}. "
              f"Rules skipped: {', '.join(res['skipped_rules']) or 'none'}.", ""]
    elif res["skipped_rules"]:
        L += [f"> Rules skipped (column not present): {', '.join(res['skipped_rules'])}.", ""]
    L += ["## Findings by rule", "", "| Rule | Severity | What it means | Count |", "|---|---|---|---|"]
    for r, (sev, desc) in RULES.items():
        if s["by_rule"][r]:
            L.append(f"| {r} | {sev} | {desc} | {s['by_rule'][r]} |")
    L += ["", "## Cases to fix", "", "| Case | Row | Status | Rule | Detail |", "|---|---|---|---|---|"]
    order = {"FAIL": 0, "WARN": 1, "PASS": 2}
    for c in sorted(res["cases"], key=lambda c: (order[c["status"]], c["row"])):
        for f in c["findings"]:
            d = f["detail"].replace("|", "\\|")
            L.append(f"| {c['id']} | {c['row']} | {c['status']} | {f['rule']} | {d} |")
    if not any(c["findings"] for c in res["cases"]):
        L.append("| - | - | - | - | No findings |")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lint a manual test case CSV/TSV file.")
    ap.add_argument("file")
    ap.add_argument("--out", default=None, help="output folder (default: tc-lint-report/ beside the input)")
    ap.add_argument("--near", type=float, default=0.85, help="near-duplicate threshold 0-1 (default 0.85)")
    a = ap.parse_args(argv)
    if not os.path.isfile(a.file):
        print(f"ERROR: file not found: {a.file}", file=sys.stderr)
        return 2
    if a.file.lower().endswith((".xlsx", ".xls")):
        print("ERROR: export the sheet to CSV first (File > Save as > CSV UTF-8).", file=sys.stderr)
        return 2
    if not 0.5 <= a.near <= 0.99:
        print("ERROR: --near must be between 0.5 and 0.99", file=sys.stderr)
        return 2
    header, body, err = read_rows(a.file)
    if err:
        print(f"ERROR: {err}: {a.file}", file=sys.stderr)
        return 3
    cols = map_columns(header)
    if not {"steps", "expected", "title"} & set(cols):
        print("ERROR: no recognisable columns. Found headers: " + " | ".join(header), file=sys.stderr)
        print("Expected at least one of: Title, Steps, Expected result.", file=sys.stderr)
        return 4
    res = lint(header, body, a.near)
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.file)), "tc-lint-report")
    os.makedirs(out, exist_ok=True)
    stem = os.path.splitext(os.path.basename(a.file))[0]
    md_p, js_p = os.path.join(out, stem + ".lint.md"), os.path.join(out, stem + ".lint.json")
    with open(md_p, "w", encoding="utf-8") as f:
        f.write(to_md(res, a.file))
    with open(js_p, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    s = res["summary"]
    print(f"VERDICT {verdict(s, res['partial'])} | score {s['score']} | total {s['total']} pass {s['pass']} warn {s['warn']} fail {s['fail']}")
    if res["missing_columns"]:
        print("MISSING_COLUMNS " + ",".join(res["missing_columns"]))
    if res["skipped_rules"]:
        print("SKIPPED_RULES " + ",".join(res["skipped_rules"]))
    print("FAIL_CASES " + (",".join(c["id"] for c in res["cases"] if c["status"] == "FAIL") or "none"))
    print(f"REPORT {md_p}")
    print(f"JSON {js_p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
