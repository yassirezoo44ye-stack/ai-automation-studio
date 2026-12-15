"""QA test case lint API.

POST /api/qa/test-case-lint   lint a manual test case suite sent as CSV/TSV text

Auth: gated by api_auth_middleware (path starts with /api/). The endpoint is
stateless: nothing is stored, no AI provider is called, no network access.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.qa import test_case_lint as tcl

router = APIRouter(prefix="/api/qa", tags=["qa"])

MAX_CHARS = 2_000_000
MAX_CASES = 3000  # near-duplicate check is O(n^2); 3000 cases ~2s


class LintRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=MAX_CHARS,
                         description="CSV or TSV text exported from Excel, TestRail, Zephyr, etc.")
    filename: str = Field("suite.csv", max_length=200)
    near: float = Field(0.85, ge=0.5, le=0.99)


def _run(req: LintRequest) -> dict:
    header, body, err = tcl.parse_text(req.content)
    if err:
        raise HTTPException(status_code=422, detail={"code": "empty_file", "message": err})
    cols = tcl.map_columns(header)
    if not {"steps", "expected", "title"} & set(cols):
        raise HTTPException(status_code=422, detail={
            "code": "no_columns",
            "message": "Expected at least one of: Title, Steps, Expected result.",
            "headers_found": header[:50],
        })
    if len(body) > MAX_CASES:
        raise HTTPException(status_code=413, detail={
            "code": "too_many_cases",
            "message": f"Split the file: at most {MAX_CASES} cases per request.",
            "cases": len(body),
        })
    res = tcl.lint(header, body, req.near)
    res["verdict"] = tcl.verdict(res["summary"], res["partial"])
    res["report_markdown"] = tcl.to_md(res, req.filename)
    res["version"] = tcl.VERSION
    return res


@router.post("/test-case-lint")
async def lint_test_cases(req: LintRequest):
    return await run_in_threadpool(_run, req)
