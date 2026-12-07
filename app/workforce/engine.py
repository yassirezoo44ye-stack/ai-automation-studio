"""Deterministic products; no external platform calls or inferred eligibility."""

import csv
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Question(Model):
    prompt: str = Field(min_length=3, max_length=500)
    options: list[str] = Field(min_length=2, max_length=4)
    correct: StrictInt = Field(ge=0, le=3)
    evidence: str = Field(min_length=3, max_length=1000)

    @model_validator(mode="after")
    def check(self):
        if self.correct >= len(self.options) or any(
            not x.strip() or len(x) > 500 for x in self.options
        ):
            raise ValueError("Provide valid choices and a correct answer")
        if len(set(x.strip().casefold() for x in self.options)) != len(self.options):
            raise ValueError("Choices must be distinct")
        return self


class ReadyInput(Model):
    source: str = Field(min_length=20, max_length=20000)
    questions: list[Question] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def evidence_in_source(self):
        if any(q.evidence not in self.source for q in self.questions):
            raise ValueError(
                "Each answer needs an exact supporting passage from the instructions"
            )
        return self


class MatchInput(Model):
    skills: list[str] = Field(min_length=1, max_length=30)
    location: str = Field(min_length=1, max_length=120)
    starts_at: str = Field(max_length=40)
    ends_at: str = Field(max_length=40)
    candidates_csv: str = Field(min_length=1, max_length=80000)


class AuditInput(Model):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    shifts_csv: str = Field(min_length=1, max_length=80000)


def timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed
    except ValueError:
        raise ValueError(
            "Use ISO dates with a timezone, e.g. 2026-12-02T09:00:00+03:00"
        ) from None


def interval(start: str, end: str, max_hours: int = 24):
    a, b = timestamp(start), timestamp(end)
    if b <= a or (b - a).total_seconds() > max_hours * 3600:
        raise ValueError("Each interval must be positive and at most 24 hours")
    return a, b


def records(text: str, headers: list[str]):
    if len(text.encode("utf-8")) > 80000:
        raise ValueError("CSV must not exceed 80 KB")
    try:
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
        if reader.fieldnames != headers:
            raise ValueError("CSV headers must be: " + ",".join(headers))
        rows = []
        for row in reader:
            if len(rows) >= 100:
                raise ValueError("At most 100 CSV rows are supported")
            if None in row or any(value is None for value in row.values()):
                raise ValueError("CSV columns do not match the header")
            row = {k: v.strip() for k, v in row.items()}
            if any(len(v) > 2000 for v in row.values()):
                raise ValueError("CSV cells must not exceed 2000 characters")
            rows.append(row)
        if not rows:
            raise ValueError("CSV must contain at least one row")
        return rows
    except csv.Error:
        raise ValueError("Invalid CSV format") from None


def training(data: ReadyInput):
    sections = [p.strip() for p in re.split(r"\n\s*\n", data.source) if p.strip()]
    return {
        "sections": sections,
        "questions": [
            {"prompt": q.prompt, "options": q.options} for q in data.questions
        ],
        "basis": "author_supplied_instructions_and_answers",
    }


def grade(data: ReadyInput, answers: list[int]):
    if len(answers) != len(data.questions):
        raise ValueError("Answer every question exactly once")
    checks = []
    for q, answer in zip(data.questions, answers):
        if answer < 0 or answer >= len(q.options):
            raise ValueError("Invalid answer choice")
        checks.append(
            {
                "prompt": q.prompt,
                "correct": answer == q.correct,
                "answer": q.options[q.correct],
                "evidence": q.evidence,
            }
        )
    return {
        "score": round(100 * sum(c["correct"] for c in checks) / len(checks)),
        "checks": checks,
        "certified": False,
    }


def keywords(values):
    return {x.strip().casefold() for x in values if x.strip()}


def matching(data: MatchInput):
    start, end = interval(data.starts_at, data.ends_at)
    required = keywords(data.skills)
    if not required or any(len(x) > 100 for x in required):
        raise ValueError("Provide nonblank skill keywords of at most 100 characters")
    rows = records(
        data.candidates_csv,
        [
            "candidate_id",
            "name",
            "skills",
            "location",
            "available_from",
            "available_to",
            "eligibility",
        ],
    )
    seen, result = set(), []
    for row in rows:
        cid = row["candidate_id"]
        if not cid or cid in seen or not row["name"]:
            raise ValueError(
                "Candidate IDs must be nonblank and unique; names are required"
            )
        seen.add(cid)
        eligibility = row["eligibility"]
        if eligibility not in ("confirmed", "unknown", "unconfirmed"):
            raise ValueError("Eligibility must be confirmed, unknown or unconfirmed")
        if bool(row["available_from"]) != bool(row["available_to"]):
            raise ValueError("Provide both availability dates or leave both blank")
        availability = "unknown"
        if row["available_from"]:
            a, b = interval(
                row["available_from"], row["available_to"], max_hours=24 * 366
            )
            availability = "covers_shift" if a <= start and b >= end else "conflict"
        have = keywords(row["skills"].split(";"))
        matched, missing = sorted(required & have), sorted(required - have)
        location = (
            "unknown"
            if not row["location"]
            else "matches"
            if row["location"].casefold() == data.location.casefold()
            else "differs"
        )
        status = "review"
        if (
            eligibility == "unconfirmed"
            or availability == "conflict"
            or location == "differs"
        ):
            status = "conflict"
        elif (
            not missing
            and eligibility == "confirmed"
            and availability == "covers_shift"
            and location == "matches"
        ):
            status = "matches_supplied_requirements"
        result.append(
            {
                "candidate_id": cid,
                "name": row["name"],
                "score": round(100 * len(matched) / len(required)),
                "matched_skills": matched,
                "missing_skills": missing,
                "availability": availability,
                "location": location,
                "eligibility": eligibility,
                "status": status,
            }
        )
    order = {"matches_supplied_requirements": 0, "review": 1, "conflict": 2}
    result.sort(key=lambda r: (order[r["status"]], -r["score"], r["candidate_id"]))
    return {
        "candidates": result,
        "basis": "exact_case_insensitive_keywords_and_supplied_facts",
        "decision": "human_review_required",
    }


def number(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def audit(data: AuditInput):
    rows = records(
        data.shifts_csv,
        [
            "shift_id",
            "worker_id",
            "planned_start",
            "planned_end",
            "actual_start",
            "actual_end",
            "hourly_rate",
        ],
    )
    seen, result, actual_intervals = set(), [], {}
    for row in rows:
        key = row["shift_id"], row["worker_id"]
        if not all(key) or key in seen:
            raise ValueError("Each worker/shift pair must be nonblank and unique")
        seen.add(key)
        a, b = interval(row["planned_start"], row["planned_end"])
        planned = Decimal(str((b - a).total_seconds())) / 3600
        try:
            rate = Decimal(row["hourly_rate"])
            if (
                not rate.is_finite()
                or rate < 0
                or rate > 100000
                or rate.as_tuple().exponent < -2
            ):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError(
                "Hourly rate must be a nonnegative amount with at most 2 decimals"
            ) from None
        if bool(row["actual_start"]) != bool(row["actual_end"]):
            raise ValueError("Provide both attendance dates or leave both blank")
        entry = {
            "shift_id": key[0],
            "worker_id": key[1],
            "planned_hours": number(planned),
            "actual_hours": None,
            "difference_hours": None,
            "amount": None,
            "currency": data.currency,
            "flags": [],
        }
        if not row["actual_start"]:
            entry["flags"].append("missing_attendance")
        else:
            c, d = interval(row["actual_start"], row["actual_end"])
            hours = Decimal(str((d - c).total_seconds())) / 3600
            entry.update(
                actual_hours=number(hours),
                difference_hours=number(hours - planned),
                amount=number(hours * rate),
            )
            if c != a or d != b:
                entry["flags"].append("attendance_differs")
            if hours != planned:
                entry["flags"].append("hours_differ")
            for other_start, other_end, other_entry in actual_intervals.get(key[1], []):
                if c < other_end and d > other_start:
                    if "overlap" not in other_entry["flags"]:
                        other_entry["flags"].append("overlap")
                    if "overlap" not in entry["flags"]:
                        entry["flags"].append("overlap")
            actual_intervals.setdefault(key[1], []).append((c, d, entry))
        result.append(entry)
    return {
        "shifts": result,
        "currency": data.currency,
        "basis": "elapsed_attendance_times_supplied_rate",
        "payroll_approved": False,
    }


def csv_export(output: dict, kind: Literal["ready", "match", "audit"]) -> str:
    rows = output.get("candidates" if kind == "match" else "shifts", [])
    if kind == "ready":
        rows = [
            {"section": i + 1, "instructions": text}
            for i, text in enumerate(output["sections"])
        ]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else [])
    writer.writeheader()
    for row in rows:
        safe = {}
        for key, value in row.items():
            if isinstance(value, list):
                value = "; ".join(str(x) for x in value)
            text = "" if value is None else str(value)
            if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(
                ("\t", "\r", "\n")
            ):
                text = "'" + text
            safe[key] = text
        writer.writerow(safe)
    return "\ufeff" + stream.getvalue()
