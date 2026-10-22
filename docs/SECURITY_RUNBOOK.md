# Secret Rotation Runbook — SOCoPilot

Operational procedures for rotating every secret this repository has ever
exposed, plus the history-purge status. **Read this fully before rotating in
production.** No secret values belong in this file or in chat — generate them
at the target machine.

---

## 1. Rotate `SECRET_KEY` (JWT signing key)

**Why:** pre-2026-06-08 git history contained a real access token
(`frontend/public/token.txt` and `.soc_token`, same blob `b848f4c`, since purged
from all branches via two `filter-repo` runs — see §4) and two hardcoded seed
passwords. Any deployment that used a `SECRET_KEY` from before that date must
rotate so old artifacts are provably useless.

**Generate (on the target host, never in chat/tickets):**

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

**Apply:**

1. Set `SECRET_KEY=<new value>` in the deployment `.env` (docker compose reads
   `docker/.env` for the api/worker `env_file`; keep it out of git).
2. Restart API **and** all Celery workers (they also call
   `create_access_token`):

   ```bash
   docker compose -f docker/docker-compose.yml up -d --force-recreate api worker-ingest worker-processing worker-enrichment
   ```

**Effect:** every outstanding access token and refresh cookie is immediately
invalid (signature check fails). All users must log in again. No data loss.

**Verify (shows where the key came from, never the value):**

```bash
docker compose -f docker/docker-compose.yml exec api python -c \
  "from app.core.config import get_settings; print(get_settings().secret_key_source)"
# expect: environment   (or env_file)
```

Also confirm production can never run on the dev default: the settings layer
rejects `insecure-dev-only-secret-key-change-me-0001` and any known placeholder
whenever `APP_ENV` is not `development`/`test` (startup fails fast with a
remediation message).

---

## 2. Rotate the seeded admin passwords

The historical pairs for `admin@test.com` / `admin@example.com` (values visible
in old commits) must be treated as burned on any real deployment.

**Option A — re-seed a fresh database** (passwords via env, random fallback):

```bash
export SEED_ADMIN_PASSWORD='<new value>'      # admin@test.com
export SEED_ADMIN2_PASSWORD='<new value>'     # admin@example.com
python backend/scripts/seed_admin.py
```

`scripts/dev.ps1` now generates a random `SECRET_KEY` automatically when it
bootstraps `.env`; supply seed passwords explicitly per environment.

**Option B — rotate an existing user in place** (generates the bcrypt hash
without echoing the password into shell history):

```bash
docker compose -f docker/docker-compose.yml exec api python - <<'PY'
from app.core.security import get_password_hash
from getpass import getpass
email = input("email: ")
new = getpass("new password: ")
print("UPDATE users SET hashed_password =",
      repr(get_password_hash(new)), "WHERE email =", repr(email), ";")
PY
# then run the printed UPDATE against Postgres, e.g.:
# docker compose -f docker/docker-compose.yml exec postgres psql -U socopilot -d socopilot
```

**Verify:** old password is rejected (`POST /api/v1/auth/login` → 401), new one
succeeds.

---

## 3. Threat-intel / third-party keys

`ABUSEIPDB_API_KEY`, `VIRUSTOTAL_API_KEY`, `GREYNOISE_API_KEY`,
`SHODAN_API_KEY` were **never committed** (env-only, empty in `.env.example`).
No rotation required for leak reasons; rotate per your normal provider
practice if usage patterns look wrong.

---

## 4. Git-history purge status (2026-09-23 — second purge)

Two purges were required because the first was path-based.

**First purge (2026-09-22):** `git filter-repo --invert-paths --path frontend/public/token.txt`
removed that one path. The same blob `b848f4c67b2635dcfd23b0107072eba560b7aeb4`
survived at `.soc_token` in five commits (`a161257`, `2f23782`, `14e6b4f`,
`4e3b465`, `fa20c00`). Verification by path claimed clean; verification by
blob SHA proved otherwise.

**Second purge (2026-09-23):** `git filter-repo --strip-blobs-with-ids`
with blob IDs:
- `b848f4c67b2635dcfd23b0107072eba560b7aeb4` (`.soc_token` and `frontend/public/token.txt` — same content)
- `37e1584a99e3e91989a4462842ff8b4eee95bb5d` (`frontend/repomix-output.xml`)
- `810cb38876477b74799de8b41970c077689aa86b` (`repomix-output.xml`)
- `bee9402d46abc32296fd645f84d1664bbbcdd137` (`repomix-output.xml`)

All branch refs were rewritten, including `alerts-page-store-migration`.

| Location | Status |
|---|---|
| `main` (default branch) | ✅ **purged (second run)** — blob `b848f4c` removed from all commits via `--strip-blobs-with-ids`; verified by SHA: `git rev-list --objects origin/main \| grep b848f4c` → no output, `main` now 42 commits |
| `alerts-page-store-migration` | ✅ **purged (second run)** — rewritten `e2e488b`, verified clean |
| `arena/01a0ccea-socopilot` | ✅ **purged (second run)** — rewritten `b9da463`, verified clean |
| `master` branch | ✅ deleted in first purge |
| Cached PR refs `refs/pull/1..8` (GitHub-side) | ❌ **VERIFIED STILL EXPOSING on 2026-10-22** — all 8 refs present, each still serving all 4 blobs, reachable with **no credentials**. Not purgeable via API (`git push --mirror` is rejected with `deny updating a hidden ref`); needs GitHub Support — see the dated re-verification below and `docs/GITHUB_SUPPORT_TICKET.md` |
| Any existing local clones | ⚠️ re-clone after the second rewrite: `git fetch --prune` will show forced updates on all three branches; `rm -rf` and clone fresh is safest |

### Re-verified 2026-10-22 — VERIFIED INCOMPLETE, and worse than recorded above

Method: `./scripts/verify-github-purge.sh` (re-runnable in one command; exit 1
= branch refs clean, PR refs still exposing).

| Check | Result 2026-10-22 |
|---|---|
| Branch refs (5: `main`, `alerts-page-store-migration`, `arena/01a0ccea-socopilot`, `arena/01a0cd1d-socopilot`, `ci/frontend-typecheck-build-gate`) | ✅ CLEAN — none of the four blobs reachable |
| `refs/pull/1..8/head` | ❌ all 8 still present, each still serving all 4 blobs |
| Unauthenticated REST `GET /repos/gm-prog/socopilot/git/blobs/b848f4c…` | ❌ **HTTP 200**, `size: 276`, content returned — no credentials required |
| Unauthenticated REST `GET /repos/gm-prog/socopilot` | ❌ **HTTP 200** |
| Anonymous `git ls-remote` / fetch of `refs/pull/1/head` | ❌ succeeds |

**The repository is flagged private and is still readable anonymously.**
Authenticated metadata reports `"private": true, "visibility": private`, yet
every unauthenticated probe above succeeds. This is not propagation lag: the
visibility flip was made 2026-09-29, 23 days before this check.

*Control, so this is not a measurement artefact.* The identical anonymous
probes were run against a known-private repository:

| Target | Anonymous git | Unauthenticated REST |
|---|---|---|
| `github/private-www` (known private) | `Repository not found` | `404` |
| `gm-prog/definitely-not-a-real-repo-xyz123` (does not exist) | `Repository not found` | `404` |
| `gm-prog/socopilot` | **succeeds** | **200** |

The method does discriminate private from public, so socopilot is behaving
like a public repository on both read paths despite the private flag.

**Corrected severity.** The paragraph this replaced called the residual
exposure "hygiene, not active incident". That was defensible while the blob
was merely *cached*; it is not correct now that anyone can retrieve it with no
credentials at all. Mitigating facts that still hold: the credential is a JWT
whose `exp` claim is **2026-05-28T14:24:02Z** (decoded from `exp 1779978242` —
this corrects the "~2026-06-28" date the previous text claimed), so it cannot
be replayed against a backend that validates `exp`, and §1 rotation
invalidates every JWT it signed. Residual risk is therefore disclosure of the
`sub` / `tenant_id` / `role` claims plus an offline attack on the HS256 key.
But **"expired" is now the only thing standing between this and a usable
credential**, and the exposure is active and unauthenticated. Treat as an open
incident until §1 is done and Support clears the refs.

**Ticket #4784750 status: UNABLE TO VERIFY.** GitHub Support exposes no REST
or GraphQL API and the available token is an integration token with
`metadata=read` only, so the ticket state cannot be read from here. Only a
repository owner can check it at <https://support.github.com/request>. Nothing
in this document should be read as confirming that Support has acted.

**Owner actions still outstanding (none of these can be done by a pull request):**

1. Rotate `SECRET_KEY` per §1 — the step that makes the leaked token worthless
   whether or not the refs are ever cleared.
2. Re-rotate the seeded admin passwords per §2 if that has not been done yet.
3. Chase GitHub Support ticket **#4784750** to delete `refs/pull/1..8`.
4. Raise *in the same ticket* that a repository flagged private is still served
   over the anonymous git and REST read paths. That is a second, independent
   problem from the ref purge and is arguably the higher-priority one.

**Verification checklist (use blob SHA, not path):**
```bash
git rev-list --objects origin/main | grep b848f4c67b2635dcfd23b0107072eba560b7aeb4  # expect: nothing
git rev-list --objects origin/main | grep -c 'frontend/public/token.txt'          # expect: 0
git rev-list --objects origin/main | grep -c '\.soc_token'                        # expect: 0
git rev-list --objects --all | grep b848f4c67b2635dcfd23b0107072eba560b7aeb4       # expect: hits only in refs/pull/* (needs Support)
```

---

## 5. Ongoing hygiene rules

- Never put real secrets in `.env.example`, scripts, or code — env vars only.
- `.env*` is gitignored (except `.env.example`); keep it that way.
- The dev default `SECRET_KEY` exists only so tests/local boot work; production
  boot refuses it. If you see the startup error, generate a real key (§1).
- `soc.ps1` / `scripts/test-phase1.ps1` take credentials via parameters and
  store tokens only in gitignored `.soc_token`. Never re-add a
  `frontend/public/` token file — anything there ships to browsers.

---

## 6. Branch protection and required status checks

### Current state — verified 2026-10-22

| Question | Answer | How it was established |
|---|---|---|
| Is `main` protected? | **No.** | `gh api repos/gm-prog/socopilot/branches/main --jq '.protected'` → `false` (this endpoint is readable with the available token) |
| Are the CI checks *present*? | Yes — `.github/workflows/ci.yml` defines two jobs. | workflow file |
| Are those checks *required*? | **No.** Nothing is required because no protection rule exists. | follows from the row above |
| Can this be fixed from a pull request? | **No.** | see blocker below |

> **Checks being present and checks being required are different things.** A
> workflow file alone never blocks a merge. Until a protection rule selects
> these checks, a red CI is advisory only.

### Why it could not be configured here

| Attempt | Result |
|---|---|
| `gh api repos/gm-prog/socopilot/branches/main/protection` | `403 Resource not accessible by integration` |
| `gh api repos/gm-prog/socopilot/rulesets` | `403 Upgrade to GitHub Pro or make this repository public to enable this feature` |
| GraphQL `repository.branchProtectionRules` | `403 Resource not accessible by integration` |

Two separate blockers, and the owner should expect both:

1. The available credential is an **integration (GitHub App) token**; it cannot
   read or write branch-protection settings regardless of plan.
2. The repository is **private**, and rulesets report that they need **GitHub
   Pro** or above. Check the plan before assuming a rule can be created at all —
   classic branch protection may be unavailable on the current plan too.

**Nothing in this section should be read as branch protection having been
enabled.** It has not. Only a repository owner (or an org admin with a
personal access token) can do it.

### Exact check names to require

These come from the `name:` fields in `.github/workflows/ci.yml`. Copy them
verbatim — GitHub matches required checks by exact string.

| Job id | Check name as it appears in GitHub |
|---|---|
| `frontend` | `Frontend lint, typecheck, test & build` |
| `backend` (matrix over `python-version: [3.12]`) | `Backend tests (3.12)` |

Because `backend` uses a matrix, GitHub appends the matrix value. If the matrix
is ever widened, the required-check list must be updated to match, or the new
legs will be unrequired.

### Operator checklist (owner, GitHub UI)

Settings → Branches → **Add classic branch protection rule** → Branch name
pattern: `main`.

Required, and cheap to adopt for a small team:

- [x] **Require a pull request before merging** — blocks direct pushes to `main`.
- [x] **Require approvals** — 1 is enough while the team is small; raise it if
      more reviewers join. Consider *dismiss stale pull request approvals when
      new commits are pushed* so an approval cannot ride along on later changes.
- [x] **Require status checks to pass** — add **both**
      `Frontend lint, typecheck, test & build` **and** `Backend tests (3.12)`.
- [x] **Require branches to be up to date before merging** — otherwise a PR can
      pass CI against a stale base and then break `main`.
- [x] **Block force pushes** — `main` has already been rewritten twice by
      `filter-repo`; force-push rights widened the blast radius of a mistake.
- [x] **Prevent branch deletion**.

Worth deciding, but a judgement call for the team:

- [ ] **Require conversation resolution before merging** — useful if review
      comments are the norm; low value if the team merges on a quick skim.
- [ ] **Require review from Code Owners** — needs a `CODEOWNERS` file, and only
      earns its keep once there are people who own distinct areas.
- [ ] **Include administrators** — strongly recommended given this repo has an
      admin-driven history rewrite and an open secret-exposure incident, but it
      does mean an admin cannot self-merge in an emergency.

### Verifying it afterwards

```bash
# Should report protected: true (readable with a normal user token)
gh api repos/gm-prog/socopilot/branches/main --jq '.protected'

# Should list the two required checks (needs a token with repo admin scope)
gh api repos/gm-prog/socopilot/branches/main/protection \
   --jq '.required_status_checks.contexts'
```

Then confirm behaviourally: open a throwaway PR with a deliberately failing
test and check that GitHub refuses to merge it. A protection rule that is
configured but selects the wrong check name looks identical to a working one in
the settings page.

---

## 7. Retiring the `master` branch (after the fix PR merges)

`main` and `master` were unrelated histories carrying parallel copies of the
project; `master` also preserves the pre-purge history. Once the fix PR is
merged into `main`:

1. Confirm nothing is missing: `git diff origin/master..origin/main --stat`
   should show only the *fix* deltas flowing one way (main ⊇ master content).
2. Delete the branch (GitHub UI → Branches, or
   `gh api -X DELETE repos/gm-prog/socopilot/git/refs/heads/master`).
3. Re-clone locally; old clones keep the burned history in their object store.
4. Then file the GitHub Support request from §4 to clear cached PR refs.

Deleting `master` is the step that finally orphans the old token blob on the
remote (beyond GitHub's internal caches, which Support must clear).
