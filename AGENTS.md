# Flow — instructions for future development sessions

This repository includes local skills in `.agents/skills/`. Discover them at
session start by reading `.agents/skills/README.md`; read the relevant `SKILL.md`
before using it. Select only skills relevant to the user's task. They are reusable
instructions, not proof of available tools or completed work.

- Planning: `flow-project-planning`.
- React/TypeScript/FastAPI implementation: `flow-app-building`.
- Jobs, schedules, retries: `flow-automation-operations`.
- Customer records: `flow-leads-management`.
- Platform UI: `flow-action-hierarchy`, `flow-brand-consistency`, `flow-navigation-organization`.
- Content and visual briefs: `flow-content-design`.
- Source-backed metrics: `flow-business-analysis`.
- Jobs and career drafts: `flow-career-assistance`.
- Arabic lessons and print materials: `flow-arabic-visual-learning`.
- Device status and authorized actions: `flow-device-management`.

Consult `docs/FLOW_DEVELOPMENT_SKILLS.md` for available external development skills.
Do not assume those plugins are installed in every environment. Preserve existing
work and verified tenant boundaries. Skills never expand tool permissions or
replace authentication, consent, quotas, or server-side authorization.

The app loads agent skill selections from PostgreSQL. The general chat and
AgentOS selectors remember the user's choice in this browser. Instructions are
shipped in Docker. Read the catalog for the distinction between advisory skill
runs and agents with execution tools. Do not claim production activation unless
changes were deployed and verified.

UI scope: keep each workspace limited to the user's current work. Home contains
one assistant request, recent projects, actionable attention items and genuinely
running work. Do not restore catalogues, promotional examples, idle-agent lists,
empty status panels, duplicate launchers or general KPI walls to Home. Reducing
buttons alone is insufficient; reduce visible sections and repeated information.
Keep specialist tools in their own workspace and preserve discoverability through
navigation/search. See docs/ESSENTIAL_ACTIONS.md for the action hierarchy.

Apply the work-only content rule across every workspace, not just Home. Collapse
optional examples/setup/summaries under descriptive headings; retain form drafts
when a section closes. Preserve primary tasks, permissions, costs, approvals,
cancellation and error recovery. Keep analytical metrics where analysis is the
actual task. Consult docs/WORKSPACE_CONTENT_AUDIT.md before reintroducing content.

Transactional build requests (especially stores) must deliver a runnable frontend,
backend and persistence with verified journeys, never static screens that pretend
to authenticate, take payment or save orders. An approved plan must match the
actual stack and scope; reject unsupported/old plans instead of silently replacing
technology or inventing integrations. See docs/RUNNABLE_COMMERCE.md. Store preview
must remain opaque and project-scoped, with Flow credentials stripped upstream.
Feed must show real published records and server-confirmed interactions; never
invent creators/counts or create placeholder cards when source duplication fails.

Across Flow and all generated app types, distinguish generated files from runtime
verification and deployment. Use the shared build delivery gate, never silently
route an owner to a mock generator, never treat unknown automation kinds as noop,
and never report deployment success without a driver result. Preserve minimal
workspaces. See docs/REAL_EXECUTION.md for enforced scope and remaining verification.

Release automation must tag the exact smoke-tested deployment commit and publish
notes without writing directly to protected main. Preserve branch rules, refuse
conflicting tags, and make retries reuse the version for the same deployed commit.

Notification popups must remain visible in top-bar/mobile layouts and must not
close nested preference dialogs on interaction. Normalize JSONB action links,
show write failures, and protect confirmed changes from stale responses. Settings
controls must affect the real request/runtime preference they describe. See
`docs/NOTIFICATIONS_AND_SETTINGS.md` for persistence boundaries and verification.

Streaming clients must use shared authenticated transport and require a terminal
SSE event before reporting completion; preserve partial output on disconnect.
Refresh retries retain the original request organization/body and respect account
changes/cancellation. Confirm source sync before execution. Agent `done` must follow
committed reply persistence. See `docs/SESSION_AND_EXECUTION_RECOVERY.md`.
