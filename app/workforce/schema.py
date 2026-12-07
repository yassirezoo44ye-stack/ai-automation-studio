SQL = """
CREATE TABLE IF NOT EXISTS workforce_runs (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), organization_id UUID NOT NULL,
 user_id UUID NOT NULL, request_id UUID NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('ready','match','audit')),
 title VARCHAR(160) NOT NULL, fingerprint TEXT NOT NULL, input JSONB NOT NULL,
 output JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(organization_id,user_id,request_id)
);
CREATE INDEX IF NOT EXISTS workforce_runs_owner ON workforce_runs(organization_id,user_id,created_at DESC);
CREATE TABLE IF NOT EXISTS workforce_attempts (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(), organization_id UUID NOT NULL,
 user_id UUID NOT NULL, run_id UUID NOT NULL REFERENCES workforce_runs(id) ON DELETE CASCADE,
 request_id UUID NOT NULL, answers JSONB NOT NULL, result JSONB NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE(organization_id,user_id,run_id,request_id)
);
"""


async def init_workforce_schema(conn):
    await conn.execute(SQL)
