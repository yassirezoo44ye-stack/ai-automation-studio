"""Tests for the QA test case lint module and POST /api/qa/test-case-lint."""
import asyncio
import os

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.qa import test_case_lint as tcl
from app.routers import qa_lint

NORMAL = '''ID,Title,Test data,Steps,Expected result,Priority
TC-01,Login valid,"email: qa@example.com","1. Open /login
2. Click ""Sign in""","Header shows ""Hi, QA""",P1
TC-02,Login wrong password,"pass: wrong","1. Open /login
2. Click ""Sign in""",Login works correctly,P1
TC-03,Empty email,,"1. Open /login
2. Enter password and then click ""Sign in""","Error ""Email is required""",P2
TC-04,Long password,,"1. Open /login
2. Type a password",TBD,P2
TC-01,Login valid again,"email: qa@example.com","1. Open /login
2. Click ""Sign in""","Header shows ""Hi, QA""",P1
'''


def _rules(res, case_id):
    return {f["rule"] for c in res["cases"] if c["id"] == case_id for f in c["findings"]}


def _lint(text, near=0.85):
    header, body, err = tcl.parse_text(text)
    assert err is None
    res = tcl.lint(header, body, near)
    return res, tcl.verdict(res["summary"], res["partial"])


# ── Module: normal, missing data, edge cases ─────────────────────────────────

def test_normal_suite_findings():
    res, verdict = _lint(NORMAL)
    assert verdict == "NOT READY"
    assert "TC04" in _rules(res, "TC-02")          # vague expected result
    assert "TC06" in _rules(res, "TC-03")          # multi-action step
    assert {"TC07", "TC08"} <= _rules(res, "TC-04")  # no test data + TBD
    dup = [c for c in res["cases"] if c["row"] == 6][0]
    assert {"TC02", "TC03"} <= {f["rule"] for f in dup["findings"]}
    assert res["cases"][0]["status"] == "PASS"


def test_missing_expected_column_is_partial_not_ready():
    text = "ID;Summary;Steps\nA1;Open settings;\"1. Open app\n2. Tap Settings\"\nA2;;\n"
    res, verdict = _lint(text)
    assert res["missing_columns"] == ["expected"]
    assert {"TC04", "TC05"} <= set(res["skipped_rules"])
    assert "TC01" in _rules(res, "A2")
    assert verdict in {"PARTIAL CHECK", "FIX FIRST"}
    # A clean suite without an expected column must never be READY.
    _, v2 = _lint("ID,Title,Steps\nB1,Open,1. Open app\n")
    assert v2 == "PARTIAL CHECK"


def test_arabic_tsv_and_bom():
    text = ("﻿رقم\tالعنوان\tالخطوات\tالنتيجة المتوقعة\tالأولوية\n"
            "ع1\tدخول\t1. أدخل البريد ثم اضغط دخول\tيعمل بشكل صحيح\tعالية\n"
            "ع2\tدخول\t1. أدخل البريد ثم اضغط دخول\tيعمل بشكل صحيح\tعالية\n")
    res, verdict = _lint(text)
    assert verdict == "NOT READY"
    assert {"TC04", "TC06"} <= _rules(res, "ع1")
    assert "TC03" in _rules(res, "ع2")


def test_edge_empty_and_header_only():
    assert tcl.parse_text("   \n")[2] == "empty file"
    res, verdict = _lint("ID,Title,Steps,Expected result\n")
    assert verdict == "NO CASES" and res["summary"]["total"] == 0


def test_numbering_is_not_test_data():
    res, _ = _lint("ID,Title,Steps,Expected result,Priority\nX1,t,\"1. Open\n2. Type a name\",\"Shows \"\"Saved\"\"\",P1\n")
    assert "TC07" in _rules(res, "X1")


# ── API ──────────────────────────────────────────────────────────────────────

def _post(payload, app=None):
    if app is None:
        app = FastAPI()
        app.include_router(qa_lint.router)

    async def _run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/api/qa/test-case-lint", json=payload)

    return asyncio.run(_run())


def test_api_returns_verdict_and_markdown():
    r = _post({"content": NORMAL, "filename": "login.csv"})
    assert r.status_code == 200
    body = r.json()
    assert body["verdict"] == "NOT READY"
    assert body["summary"]["total"] == 5
    assert body["report_markdown"].startswith("# Test Case Lint report: login.csv")
    assert body["version"] == tcl.VERSION


def test_api_rejects_unknown_columns_and_bad_input():
    r = _post({"content": "Foo,Bar\n1,2\n"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_columns"
    assert _post({"content": ""}).status_code == 422
    assert _post({"content": NORMAL, "near": 2}).status_code == 422


def test_api_rejects_too_many_cases():
    rows = "\n".join(f"C{i},t{i},1. step,\"ok {i}\"" for i in range(qa_lint.MAX_CASES + 1))
    r = _post({"content": "ID,Title,Steps,Expected result\n" + rows})
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_many_cases"


def test_api_requires_auth_in_real_app():
    os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
    os.environ.setdefault("SESSION_SECRET", "test-secret-for-unit-tests-do-not-use-in-prod")
    from app.factory import create_app
    r = _post({"content": NORMAL}, app=create_app())
    assert r.status_code == 401
