# Flow App Builder recovery review

This review branch combines the New Project approval and recovery work, private HTML snapshot persistence, and guarded ZIP download. It is not a production release. Its branch-specific Vercel setting disables automatic Git deployment while the environment is unverified. The normal Vercel API rewrite still targets production; do not build a hosted preview from this branch's default configuration.

An isolated preview requires a separately verified Render service, its own PostgreSQL database, and a staging-only Vercel routing configuration. On that service only, set the Docker command to `python -m app.preview_boot`. Set `FLOW_PREVIEW_SERVICE_ID`, `FLOW_PREVIEW_BACKEND_ORIGIN`, `FLOW_PREVIEW_DB_HOST`, and `FLOW_PREVIEW_DB_NAME` independently from the confirmed preview resources. Point `DATABASE_URL` at that database without sharing its value. Use an independent preview session secret and preview frontend URL; leave production integrations disconnected. Never use this command or settings on production.

Before promoting any subsequent candidate, verify the preview's actual network target, approval-before-build, idempotent creation, snapshot survival after restart, second-account isolation, and exact ZIP revision. A successful local test is not a production certification.
