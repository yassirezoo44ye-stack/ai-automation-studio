"""Video Factory tables. Every row carries organization_id; every read filters
by it AND by the owning user, so projects are private to their creator inside
an org (404, never 403, for anything else)."""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS video_projects (
    id               UUID PRIMARY KEY,
    organization_id  UUID NOT NULL,
    user_id          UUID NOT NULL,
    title            TEXT NOT NULL,
    idea             TEXT NOT NULL DEFAULT '',
    format           TEXT NOT NULL DEFAULT 'cinematic',
    aspect           TEXT NOT NULL DEFAULT '9:16',
    language         TEXT NOT NULL DEFAULT 'ar',
    stage            TEXT NOT NULL DEFAULT 'idea',
    status           TEXT NOT NULL DEFAULT 'draft',
    budget_usd       NUMERIC(12,4) NOT NULL DEFAULT 0,
    spent_usd        NUMERIC(12,4) NOT NULL DEFAULT 0,
    storyboard       JSONB,
    storyboard_rev   INT NOT NULL DEFAULT 0,
    last_error       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS video_projects_owner
    ON video_projects(organization_id, user_id, updated_at DESC);

-- One private, durable normalized recording per scene. Disabling keeps the
-- recording for reuse; replacing it is an explicit upload by its owner.
CREATE TABLE IF NOT EXISTS video_voice_recordings (
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    user_id          UUID NOT NULL,
    scene_id         TEXT NOT NULL,
    narration_sha    TEXT NOT NULL,
    audio            BYTEA NOT NULL CHECK (octet_length(audio) BETWEEN 44 AND 650000),
    duration_ms      INT NOT NULL CHECK (duration_ms BETWEEN 200 AND 20000),
    enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, scene_id)
);

CREATE TABLE IF NOT EXISTS video_assets (
    id               UUID PRIMARY KEY,
    organization_id  UUID NOT NULL,
    user_id          UUID NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('character','plate')),
    name             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    file_name        TEXT NOT NULL,
    sha256           TEXT NOT NULL,
    bytes            INT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, user_id, kind, name)
);

CREATE TABLE IF NOT EXISTS video_scenes (
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    scene_id         TEXT NOT NULL,
    position         INT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending',
    provider_id      TEXT,
    attempts         INT NOT NULL DEFAULT 0,
    cache_key        TEXT,
    clip_file        TEXT,
    qa               JSONB,
    cost_usd         NUMERIC(12,4) NOT NULL DEFAULT 0,
    last_error       TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, scene_id)
);

CREATE TABLE IF NOT EXISTS video_jobs (
    id               UUID PRIMARY KEY,
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    user_id          UUID NOT NULL,
    quality          TEXT NOT NULL DEFAULT 'final',
    status           TEXT NOT NULL DEFAULT 'queued',
    stage            TEXT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    log              JSONB NOT NULL DEFAULT '[]'::jsonb,
    error            TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS video_jobs_project ON video_jobs(project_id, created_at DESC);
-- At most one active render per project.
CREATE UNIQUE INDEX IF NOT EXISTS video_jobs_one_active
    ON video_jobs(project_id) WHERE status IN ('queued','running');

CREATE TABLE IF NOT EXISTS video_approvals (
    id               UUID PRIMARY KEY,
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    kind             TEXT NOT NULL,             -- 'spend' | 'publish'
    amount_usd       NUMERIC(12,4) NOT NULL DEFAULT 0,
    detail           JSONB NOT NULL DEFAULT '{}'::jsonb,
    status           TEXT NOT NULL DEFAULT 'pending',
    decided_by       UUID,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at       TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS video_versions (
    id               UUID PRIMARY KEY,
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    version          INT NOT NULL,
    file_name        TEXT NOT NULL,
    sha256           TEXT NOT NULL,
    seconds          NUMERIC(8,3) NOT NULL,
    bytes            BIGINT NOT NULL,
    quality          TEXT NOT NULL,
    cost_usd         NUMERIC(12,4) NOT NULL DEFAULT 0,
    report           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (project_id, version)
);

CREATE TABLE IF NOT EXISTS video_cost_ledger (
    id               BIGSERIAL PRIMARY KEY,
    project_id       UUID NOT NULL REFERENCES video_projects(id) ON DELETE CASCADE,
    organization_id  UUID NOT NULL,
    job_id           UUID,
    scene_id         TEXT,
    provider_id      TEXT NOT NULL,
    item             TEXT NOT NULL,              -- 'scene_render' | 'voice' | 'script' | 'cache_hit'
    seconds          NUMERIC(8,3) NOT NULL DEFAULT 0,
    cost_usd         NUMERIC(12,4) NOT NULL DEFAULT 0,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

RLS_TABLES = (
    ("video_projects", "organization_id"),
    ("video_voice_recordings", "organization_id"),
    ("video_assets", "organization_id"),
    ("video_scenes", "organization_id"),
    ("video_jobs", "organization_id"),
    ("video_approvals", "organization_id"),
    ("video_versions", "organization_id"),
    ("video_cost_ledger", "organization_id"),
)


async def init_schema(conn) -> None:
    await conn.execute(SCHEMA)
