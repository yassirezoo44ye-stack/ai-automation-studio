# Flow workforce products — first working version

Open `/workforce` after signing in and selecting an organization. The workspace
is also available under More and in the command palette. Arabic and English
labels, retained form drafts, explicit cancellation and error recovery are included.
No product is connected to Marn, As3a or Wardiyyat APIs. Operators can use records
they are authorized to enter, then export reports for their existing processes.

## Ready

Paste approved instructions, separating sections with a blank line. Author a
question with 2–4 distinct options, its correct choice and an exact supporting
passage from those instructions. The UI and API accept up to ten questions per pack. Removing a question
retains the other question drafts. Flow structures the source into reading sections and grades
submitted answers against the saved author-supplied answer key. It does not invent
questions, record learner identity or certify professional competence.

Every pack is immutable and has a SHA-256 fingerprint. Practice results are saved
against that pack. Reopening a pack and its JSON export include its latest saved
practice result. This first version is private to its creator's account within
its organization: public learner links, cross-user assignments and team dashboards
are not implemented. CSV exports contain instruction sections; JSON includes the
source, authored answer key and latest result. Share exports only intentionally.

## Match

Use `examples/workforce/candidates.csv` as an explicitly fictional format example.
Set skills `sales,english`, location `Riyadh`, start
`2026-12-02T09:00:00+03:00`, and end `2026-12-02T17:00:00+03:00`.
The first candidate covers the supplied requirements. The second retains unknown
availability/eligibility and missing English. The third has an availability conflict.

Skill scores measure exact case-insensitive keyword coverage, not probability of
acceptance. No names, demographics or inferred legal status enter the score.
Supplied eligibility is an operator assertion, not independently verified status.
Matching uses one availability window per candidate and one shift per request.
The final decision remains with a human. Nothing is submitted to a staffing site.

## Shift Audit

Use `examples/workforce/shifts.csv`, explicitly selecting currency `SAR`.
The first row has 8 planned and 6 recorded hours, a difference of -2 hours and
an amount of 74.10 at the entered rate of 12.35. The second row has no attendance;
its actual hours and amount remain unknown rather than zero. No amount is approved
for payment. Overlapping attendance for the same worker is flagged on both rows.
No aggregate payroll total is shown because overlaps require human resolution.

Dates require explicit timezone offsets. Overnight shifts are supported; individual
shift/attendance intervals are capped at 24 hours. Attendance amounts use elapsed
time, Decimal arithmetic and two-decimal rounding, without inferred breaks,
overtime premiums, currency conversion or legal payroll advice.

## Persistence and boundaries

- `POST /api/workforce/ready`, `/match`, `/audit`: validate, compute and save.
- `GET /api/workforce/runs`: last 50 private report summaries.
- `GET /api/workforce/runs/{id}`: the private immutable report.
- `GET /api/workforce/runs/{id}/export?format=json|csv`: authenticated downloads.
- `POST /api/workforce/runs/{id}/attempts`: save an authored training evaluation.
- `DELETE /api/workforce/runs/{id}`: delete an owned report and linked attempts.

The CSV format disclosure offers a blank header-only template for each CSV product.
Deleting a report waits for an evaluation already holding a row lock; the committed
attempt is then removed by the foreign-key cascade. An evaluation started after
deletion returns 404. List, detail and export responses disable browser caching.

All routes resolve authenticated organization membership using the existing
`org_context`, then scope every read/write to both organization and user.
Identities cannot be supplied in request bodies. A repeated request UUID with
identical content returns the existing record; changed content returns 409.
Concurrent duplicate requests are serialized by PostgreSQL uniqueness constraints.
Attempt requests use the same rule. The startup schema is additive and idempotent.
Owners can delete a report after explicit confirmation; linked training attempts
are deleted by the same database operation. There is no automatic retention
scheduler. CSV formula prefixes are escaped.
Uploads are UTF-8 CSV with exact headers, at most 100 rows/80 KB. Use pseudonymous
worker/candidate IDs where names are not required.

## Verification

`tests/test_workforce.py` covers rules, malformed inputs, ownership query scopes,
authentication failure, request conflicts and CSV formula protection.
`tests/test_workforce_postgres.py` runs actual HTTP/SQL journeys in a disposable
schema when `WORKFORCE_TEST_DATABASE_URL` is set to an isolated database. It covers
all three products, stored practice results, exports, concurrent replay and access
from another organization or user. Never point this variable at production.

Frontend tests cover creation and evaluation, retry IDs, retained drafts,
organization switching, shift inputs and history restoration. Navigation regression
coverage includes the direct route. Production deployment, browser/mobile visual
verification and external-platform integration remain separate checks.

## Acceptance evidence for this revision

- Ready: two authored questions with one correct response produce 50%, with each
  explanation tied to that question's saved answer key and source passage.
- Match: 100% skill coverage with unknown eligibility remains `review`; a fully
  supplied fit ranks ahead of it, and conflicting availability is explicit.
- Audit: 8 scheduled hours versus 6 recorded at 12.35 yields -2 hours and 74.10;
  missing attendance keeps actual hours and amount null rather than zero.
- Deletion: a different user cannot delete the report. Owner deletion removes
  linked practice attempts, preserves other reports and makes future reads,
  exports and evaluations return 404. An evaluation already holding its pack
  lock commits first, then deletion cascades through it. This is exercised on
  real PostgreSQL with concurrent HTTP requests.

These are verified functional outcomes on controlled inputs, not evidence of
customer demand, legal eligibility, payroll approval or staffing-platform access.
