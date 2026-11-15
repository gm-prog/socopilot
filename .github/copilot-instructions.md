# GitHub Copilot Instructions - SOCoPilot

This repository's authoritative AI-agent instructions live in
[`AGENTS.md`](../AGENTS.md) at the repository root. Read and follow
`AGENTS.md` first; this file only highlights the rules that most often affect
Copilot-generated suggestions. Where the two documents disagree, `AGENTS.md`
wins, and contradictions should be reported rather than silently resolved.

Non-negotiables for every suggestion:

- Never commit credentials, tokens, or real secret values; configuration is
  environment-driven (see `backend/app/core/config.py`).
- Never modify `main`, open pull requests #9, #10 or #11, and never merge or
  auto-create a pull request. Work only on the task's assigned branch.
- Preserve tenant isolation in every data-access path, and derive tenant
  identity from authenticated server-side context only.
- Treat alert payloads, IOC values, and external enrichment responses as
  untrusted input, and AI-generated results as suggestions for analysts, not
  authoritative security decisions.
- Preserve existing retry, idempotency, outbox, and worker-recovery behavior;
  inspect SQLAlchemy models and Alembic migrations before proposing database
  changes.
- Keep patches limited to the files a task authorizes, and report the exact
  commit SHA and changed-file list when done.

Verification commands supported by this repository (see `AGENTS.md` section E
for details and required environment):

- Frontend, from `frontend/`: `npm ci`, `npm run lint`,
  `npx tsc --noEmit -p tsconfig.json`, `npm run test`, `npm run build`.
- Backend, from `backend/`: `pip install -r requirements.txt`, `pytest -q`.
- Database-backed tests require a dedicated disposable PostgreSQL database;
  schema-dependent suites need `python -m alembic upgrade head` first.

Do not claim a test passed unless it was actually executed, and distinguish
local runs, GitHub Actions results, static inspection, and unverified runtime
behavior in everything you write.
