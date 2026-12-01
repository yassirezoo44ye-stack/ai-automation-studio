"""Workforce rules, request validation and private ownership checks."""

import csv
import io
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from pydantic import ValidationError

from app.workforce.engine import (
    AuditInput,
    MatchInput,
    ReadyInput,
    audit,
    csv_export,
    grade,
    matching,
    records,
    training,
)
from app.routers import workforce as routes
from app.core.rate_limit import rl_store
from app.tenancy.context import OrgContext

SOURCE = "تحقق من اسم المنتج قبل تسليمه.\n\nسجّل أي فرق في المخزون لدى المشرف."
READY = {
    "source": SOURCE,
    "questions": [
        {
            "prompt": "ماذا تفعل قبل التسليم؟",
            "options": ["أتحقق من اسم المنتج", "أتجاهل الاسم"],
            "correct": 0,
            "evidence": "تحقق من اسم المنتج قبل تسليمه.",
        }
    ],
}
MATCH_HEADERS = (
    "candidate_id,name,skills,location,available_from,available_to,eligibility\n"
)
AUDIT_HEADERS = (
    "shift_id,worker_id,planned_start,planned_end,actual_start,actual_end,hourly_rate\n"
)
MATCH = {
    "skills": ["Sales", "English"],
    "location": "Riyadh",
    "starts_at": "2026-12-02T09:00:00+03:00",
    "ends_at": "2026-12-02T17:00:00+03:00",
}
CTX = OrgContext(str(uuid.uuid4()), str(uuid.uuid4()), "owner@example.test", "member")


def test_ready_sections_and_authored_evidence():
    data = ReadyInput.model_validate(READY)
    output = training(data)
    assert output["sections"] == SOURCE.split("\n\n")
    assert "correct" not in output["questions"][0]
    result = grade(data, [1])
    assert result["score"] == 0 and result["certified"] is False
    assert result["checks"][0]["evidence"] in SOURCE
    assert grade(data, [0])["score"] == 100


@pytest.mark.parametrize("answers", [[], [2], [-1], [0, 0]])
def test_invalid_attempts_rejected(answers):
    with pytest.raises(ValueError):
        grade(ReadyInput.model_validate(READY), answers)


def test_training_requires_grounded_answer_and_distinct_options():
    with pytest.raises(ValidationError):
        ReadyInput.model_validate(
            {**READY, "source": "تعليمات أخرى لا تتضمن إجابة الاختبار المدخلة."}
        )
    with pytest.raises(ValidationError):
        ReadyInput.model_validate(
            {
                **READY,
                "questions": [{**READY["questions"][0], "options": ["نعم", "نعم"]}],
            }
        )


def test_match_rank_keeps_unknowns_and_eligibility_separate_from_skill_score():
    candidates = (
        MATCH_HEADERS
        + "a,A,sales;english,Riyadh,2026-12-02T09:00:00+03:00,2026-12-02T17:00:00+03:00,unknown\n"
        + "b,B,sales;english,Riyadh,2026-12-01T09:00:00+03:00,2026-12-05T17:00:00+03:00,confirmed\n"
        + "c,C,sales;english,Riyadh,2026-12-02T10:00:00+03:00,2026-12-02T17:00:00+03:00,confirmed\n"
    )
    output = matching(MatchInput(**MATCH, candidates_csv=candidates))
    assert [row["candidate_id"] for row in output["candidates"]] == ["b", "a", "c"]
    assert output["candidates"][1]["score"] == 100
    assert output["candidates"][1]["status"] == "review"
    assert output["candidates"][2]["availability"] == "conflict"
    assert output["decision"] == "human_review_required"


def test_missing_availability_or_skills_never_becomes_confirmed_fit():
    row = matching(
        MatchInput(
            **MATCH, candidates_csv=MATCH_HEADERS + "a,A,sales,Riyadh,,,confirmed\n"
        )
    )["candidates"][0]
    assert row["availability"] == "unknown" and row["missing_skills"] == ["english"]
    assert row["score"] == 50 and row["status"] == "review"


@pytest.mark.parametrize(
    "values",
    [
        {"starts_at": "2026-12-02T09:00:00"},
        {"ends_at": "2026-12-02T08:00:00+03:00"},
        {"skills": ["   "]},
    ],
)
def test_bad_requirements_rejected(values):
    with pytest.raises(ValueError):
        matching(
            MatchInput(
                **(MATCH | values),
                candidates_csv=MATCH_HEADERS + "a,A,sales,Riyadh,,,unknown\n",
            )
        )


def test_duplicate_candidate_and_bad_eligibility_rejected():
    for rows in [
        "a,A,sales,Riyadh,,,unknown\na,A,sales,Riyadh,,,unknown\n",
        "a,A,sales,Riyadh,,,probably\n",
    ]:
        with pytest.raises(ValueError):
            matching(MatchInput(**MATCH, candidates_csv=MATCH_HEADERS + rows))


def test_audit_missing_attendance_is_unknown_and_decimal_amounts_are_exact():
    rows = (
        AUDIT_HEADERS
        + "s1,w1,2026-12-02T09:00:00+03:00,2026-12-02T17:00:00+03:00,2026-12-02T09:00:00+03:00,2026-12-02T15:00:00+03:00,12.35\n"
        + "s2,w2,2026-12-02T09:00:00+03:00,2026-12-02T17:00:00+03:00,,,12.35\n"
    )
    output = audit(AuditInput(currency="SAR", shifts_csv=rows))
    assert output["shifts"][0]["amount"] == "74.10"
    assert output["shifts"][0]["difference_hours"] == "-2.00"
    assert (
        output["shifts"][1]["actual_hours"] is None
        and output["shifts"][1]["amount"] is None
    )
    assert output["payroll_approved"] is False


def test_overnight_and_timezone_equivalence():
    row = (
        AUDIT_HEADERS
        + "s1,w1,2026-12-02T22:00:00+03:00,2026-12-03T06:00:00+03:00,2026-12-02T19:00:00Z,2026-12-03T03:00:00Z,10\n"
    )
    output = audit(AuditInput(currency="AED", shifts_csv=row))["shifts"][0]
    assert output["amount"] == "80.00" and output["flags"] == []


def test_overlapping_attendance_flags_both_rows_without_approving_payroll():
    rows = (
        AUDIT_HEADERS
        + "s1,w1,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,10\n"
        + "s2,w1,2026-12-02T16:00:00Z,2026-12-02T18:00:00Z,2026-12-02T16:00:00Z,2026-12-02T18:00:00Z,10\n"
    )
    output = audit(AuditInput(currency="SAR", shifts_csv=rows))
    assert all("overlap" in row["flags"] for row in output["shifts"])


@pytest.mark.parametrize("rate", ["NaN", "Infinity", "-1", "100001", "10.001", ""])
def test_invalid_rates_rejected(rate):
    rows = AUDIT_HEADERS + f"s1,w1,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,,,{rate}\n"
    with pytest.raises(ValueError):
        audit(AuditInput(currency="SAR", shifts_csv=rows))


def test_csv_bounds_and_column_errors():
    for text in [
        "wrong\na\n",
        MATCH_HEADERS,
        MATCH_HEADERS + "a,A\n",
        MATCH_HEADERS + "a,A,sales,Riyadh,,,unknown,extra\n",
    ]:
        with pytest.raises(ValueError):
            records(text, MATCH_HEADERS.strip().split(","))
    with pytest.raises(ValueError):
        records("id\n" + "x\n" * 101, ["id"])


def test_csv_export_neutralizes_formula_injection():
    text = csv_export(
        {"candidates": [{"name": '  =HYPERLINK("evil")', "skills": ["@SUM(1)"]}]},
        "match",
    )
    row = next(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    assert row["name"].startswith("'") and row["skills"].startswith("'")


@pytest.fixture
def api(monkeypatch):
    rl_store.clear()
    conn = AsyncMock()

    @asynccontextmanager
    async def acquire():
        yield conn

    class Pool:
        pass

    pool = Pool()
    pool.acquire = acquire
    monkeypatch.setattr(routes, "get_pool", lambda: pool)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.org_context] = lambda: CTX
    return app, conn


@pytest.mark.asyncio
async def test_create_run_persists_owner_and_replay_reuses_same_record(api):
    app, conn = api
    now = datetime.now(timezone.utc)
    rid = uuid.uuid4()
    row = {
        "id": rid,
        "kind": "ready",
        "title": "Training",
        "input": READY,
        "output": training(ReadyInput.model_validate(READY)),
        "fingerprint": "hash",
        "created_at": now,
    }

    async def insert(sql, *args):
        return row | {"fingerprint": args[5]}

    conn.fetchrow.side_effect = insert
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/workforce/ready",
            json={"request_id": str(uuid.uuid4()), "title": "Training", "data": READY},
        )
    assert response.status_code == 200 and response.json()["id"] == str(rid)
    sql, *args = conn.fetchrow.await_args.args
    assert args[:2] == [CTX.org_id, CTX.user_id]
    assert "ON CONFLICT (organization_id,user_id,request_id)" in sql


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,method",
    [
        ("/api/workforce/runs", "GET"),
        (f"/api/workforce/runs/{uuid.uuid4()}/export", "GET"),
        ("/api/workforce/ready", "POST"),
    ],
)
async def test_anonymous_requests_fail_before_database(monkeypatch, path, method):
    app = FastAPI()
    app.include_router(routes.router)

    async def denied():
        raise HTTPException(401, "No session")

    app.dependency_overrides[routes.org_context] = denied
    pool = AsyncMock()
    monkeypatch.setattr(routes, "get_pool", pool)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.request(
            method,
            path,
            json={"request_id": str(uuid.uuid4()), "title": "Training", "data": READY}
            if method == "POST"
            else None,
        )
    assert response.status_code == 401
    pool.assert_not_called()


@pytest.mark.asyncio
async def test_foreign_record_returns_404_and_export_does_not_leak(api):
    app, conn = api
    conn.fetchrow.return_value = None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get(f"/api/workforce/runs/{uuid.uuid4()}/export")
    assert response.status_code == 404
    sql, *args = conn.fetchrow.await_args.args
    assert "organization_id=$2" in sql and "user_id=$3" in sql
    assert args[1:] == [CTX.org_id, CTX.user_id]


@pytest.mark.asyncio
async def test_request_id_cannot_replace_different_input(api):
    app, conn = api
    conn.fetchrow.side_effect = [None, {"fingerprint": "different"}]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/workforce/ready",
            json={"request_id": str(uuid.uuid4()), "title": "Training", "data": READY},
        )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_invalid_payload_rejected_before_persistence(api):
    app, conn = api
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/workforce/ready",
            json={
                "request_id": str(uuid.uuid4()),
                "title": "Training",
                "data": {**READY, "source": "unsupported"},
            },
        )
    assert response.status_code == 422
    conn.fetchrow.assert_not_awaited()


def test_csv_byte_limit_includes_non_ascii_input():
    with pytest.raises(ValueError, match="80 KB"):
        records("id\n" + "ع" * 40000, ["id"])


def test_multiple_questions_are_graded_against_their_own_saved_answer_keys():
    data = ReadyInput.model_validate(
        {
            **READY,
            "questions": [
                READY["questions"][0],
                {
                    **READY["questions"][0],
                    "prompt": "هل نتحقق من اسم المنتج؟",
                    "options": ["لا", "نعم"],
                    "correct": 1,
                },
            ],
        }
    )
    result = grade(data, [0, 0])
    assert result["score"] == 50
    assert [row["correct"] for row in result["checks"]] == [True, False]
    assert result["checks"][1]["answer"] == "نعم"
