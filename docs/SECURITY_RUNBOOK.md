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

**Effect:** every outstanding access token and refresh cookie signed with the
old key becomes invalid **wherever the new key is in use**. This is conditional
on every verifier actually running the rotated key — an API or worker container
that still has the old key loaded (not restarted, or reading a stale secret)
will keep accepting old tokens. That is why the restart in step 2 covers the
API *and* every Celery worker. Rotation invalidates tokens; it does **not**
delete any Git history, purge `refs/pull/*`, or un-disclose anything already
downloaded — those are separate items (see §4).

After restarting, confirm both directions:

```bash
# 1. A token minted before rotation must now be rejected (expect 401):
curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer <pre-rotation-token>" \
  https://<your-api>/api/v1/auth/me
# 2. A fresh login must still work (expect 200 and a new token; never print it):
curl -s -o /dev/null -w '%{http_code}' -X POST https://<your-api>/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"tenant_name":"<tenant>","email":"<user>","password":"<pass>"}'
```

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

### Re-verified 2026-10-22T09:55Z — VERIFIED INCOMPLETE; anonymous access VERIFIED EXPOSED

Method: `./scripts/verify-github-purge.sh` (re-runnable in one command; the
2026-10-22 revision separates the authenticated ref inventory — branches,
tags, `refs/pull/*`, other namespaces — from credential-isolated anonymous
probes; the 2026-10-23 revision adds strict full-input URL validation with a
canonical clone destination, shallow-mirror and ref-enumeration gates, and an
explicit verdict precedence). The six verdicts: `0 FULLY_PURGED` (complete,
non-shallow inventory, every inspected ref clean, anonymous access denied,
controls valid), `1 CONTAINED_BUT_PURGE_INCOMPLETE` (branches/tags clean but
non-branch refs still retain the blobs; anonymous access denied), `2
BRANCH_REGRESSION` (a branch or tag ref reaches a leaked blob — urgent), `3
SCAN_FAILURE` (clone, enumeration, shallow check, or reachability scan
failed or was partial — no purge claim possible), `4 EXPOSED` (validated
anonymous access), `5 INCONCLUSIVE` (invalid controls or unusable probes —
no conclusion either way). A surviving historical ref stays an open Support
task even when anonymous access appears blocked; invalid controls never
produce an exposure or containment verdict.

Verdict precedence (2026-10-23, highest first) — identical in the script, the
tests, and `docs/GITHUB_SUPPORT_TICKET.md`:
`4 EXPOSED` > `2 BRANCH_REGRESSION` > `3 SCAN_FAILURE` > `5 INCONCLUSIVE` >
`1 CONTAINED_BUT_PURGE_INCOMPLETE` > `0 FULLY_PURGED`.
Rationale: confirmed anonymous access means the data is currently accessible —
the most urgent demonstrated impact — so `4 EXPOSED` outranks everything; a
confirmed branch/tag regression is an adverse repository-state finding that
must not be obscured by a separate verification failure; a failed, shallow, or
partial scan cannot support a successful purge claim and blocks a clean
verdict, but it never proves exposure unless exposure is independently
confirmed; `5 INCONCLUSIVE` applies when the evidence and control probes are
insufficient or unusable to decide safely; `1 CONTAINED_BUT_PURGE_INCOMPLETE`
means exposure is not currently confirmed by the verifier's evidence but one
or more purge requirements remain incomplete; `0 FULLY_PURGED` is allowed only
when the complete, non-shallow inventory and required controls support it and
no higher-priority finding exists. Confirmed lower-priority findings are still
printed alongside the primary verdict. A clean branch-ref scan never proves
that GitHub-side cached pull refs are purged.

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

**Isolated re-run, 2026-10-22T09:55Z; re-confirmed unchanged at
2026-10-22T10:24Z.** The probes were repeated in a stripped environment
(`env -i`, no environment tokens, no Git config, no credential helpers), so
the result cannot be an accidental authenticated fetch:

| Probe (unauthenticated) | Result |
|---|---|
| Control: `GET /repos/octocat/Hello-World` (known public) | 200 — method detects public repos |
| Control: `GET /repos/github/private-www` (known private) | 404 |
| Control: `GET /repos/gm-prog/definitely-not-real-xyz` (nonexistent) | 404 |
| Control: anonymous `git ls-remote` of both controls | `Repository not found` |
| Subject: `GET /repos/gm-prog/socopilot` (twice) | **200** |
| Subject: `GET .../git/blobs/b848f4c…` (twice) | **200**, 690 bytes transferred (length recorded, contents never read) |
| Subject: anonymous `git ls-remote` | **succeeds**; `refs/pull/1/head` still `620c671` |
| Authenticated metadata (separate credential) | `private: true` |

**Label: VERIFIED EXPOSED.** Anonymous Git and REST access to the repository —
including the four leaked blobs via `refs/pull/1..8` — succeeds while every
control is correctly denied, and the repository is simultaneously flagged
`private`. Escalate with GitHub Support now (ticket #4784750 — see
`docs/GITHUB_SUPPORT_TICKET.md`); do not wait on the ref purge to also raise
the visibility/anonymous-read discrepancy.

**Four different problems, four different remedies** — do not conflate them:

1. **Credential/token invalidation** — owner rotates `SECRET_KEY` (§1).
   Invalidates the leaked JWT only at verifiers that actually load the new key.
   It does not purge historical refs, stop anonymous repository/blob reads, or
   retract data already downloaded.
2. **Historical Git ref/blob deletion** — only GitHub Support can remove
   `refs/pull/1..8` (ticket #4784750). Rotation does not do this.
3. **Repository access-control / anonymous-read behaviour** — the repo is
   flagged private but still serves anonymous reads; needs GitHub Support or a
   visibility change taking effect. Rotation does not do this either.
4. **Disclosure already incurred** — bytes and identifiers already downloaded
   by others cannot be retracted by any of the above; assume they are retained.

**Corrected severity.** The paragraph this replaced called the residual
exposure "hygiene, not active incident". That was defensible while the blob
was merely *cached*; it is not correct now that anyone can retrieve it with no
credentials at all. On the credential itself: the documented claim is a JWT
whose `exp` timestamp is **2026-05-28T14:24:02Z** (decoded from
`exp 1779978242` — this corrects the "~2026-06-28" date the previous text
claimed). That timestamp is in the past, so a verifier that correctly
enforces expiry should reject the token — but that is INFERENCE from the
claim, not a verified property of the deployed system, and rejection has not
been proven by the expiry claim alone. It has not been tested against a live
verifier from here, and the token must not be retrieved or printed to try;
an owner can validate deployed rejection through a non-logging check if
needed. A verifier with clock skew, a fallback path, or no expiry check
could still accept it, which is why §1 rotation stays recommended: it
invalidates tokens signed with the old key only where every verifier
actually loads the new key. Expiry does NOT purge Git history, remove
`refs/pull/*`, stop anonymous repository/blob reads, or retract anything
already downloaded — those are separate remediations (Support cleanup,
access-control fix). Exposure that holds regardless of expiry: disclosure
of the `sub` / `tenant_id` / `role` claims, an offline attack surface on
the HS256 key, and the fact that the artifact is anonymously downloadable
today. Treat as an open incident until §1 is done, Support clears the
refs, and the anonymous-read behaviour is remediated.

**Ticket #4784750 status: UNABLE TO VERIFY.** GitHub Support exposes no REST
or GraphQL API and the available token is an integration token with
`metadata=read` only, so the ticket state cannot be read from here. Only a
repository owner can check it at <https://support.github.com/request>. Nothing
in this document should be read as confirming that Support has acted.

**Owner actions still outstanding (none of these can be done by a pull request):**

1. Rotate `SECRET_KEY` per §1 — this invalidates the leaked token only at
   verifiers that actually load the new key; it does not purge refs, stop
   anonymous reads, or retract downloaded data.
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

### Current state — verified 2026-10-22T09:50Z, re-checked 2026-10-22T10:23Z

| Question | Answer | How it was established |
|---|---|---|
| Is `main` protected? | **No** — re-checked 2026-10-22T09:50Z and again 2026-10-22T10:23Z. | `gh api repos/gm-prog/socopilot/branches/main --jq '.protected'` → `false` (this endpoint is readable with the available token) |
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

> **Status: NOT CONFIGURED.** `main` is verified UNPROTECTED
> (`branches/main` → `protected: false`; latest check 2026-10-22T10:23Z).
> Every checkbox below is a RECOMMENDATION — none of it is currently enabled,
> and a green CI run does not change that: CI *passing* and checks being
> *required* before merge are different things.

Settings → Branches → **Add classic branch protection rule** → Branch name
pattern: `main`.

Required, and cheap to adopt for a small team:

- [ ] **Require a pull request before merging** — blocks direct pushes to `main`.
- [ ] **Require approvals** — 1 is enough while the team is small; raise it if
      more reviewers join. Consider *dismiss stale pull request approvals when
      new commits are pushed* so an approval cannot ride along on later changes.
- [ ] **Require status checks to pass** — add **both**
      `Frontend lint, typecheck, test & build` **and** `Backend tests (3.12)`.
- [ ] **Require branches to be up to date before merging** — otherwise a PR can
      pass CI against a stale base and then break `main`.
- [ ] **Block force pushes** — `main` has already been rewritten twice by
      `filter-repo`; force-push rights widened the blast radius of a mistake.
- [ ] **Prevent branch deletion**.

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


---

## 8. Reverse proxy, `TRUSTED_PROXY_IPS`, and rate-limit identity

The auth endpoints are rate limited per client identity (register 5/min,
login 10/min, refresh 60/min — see `backend/app/core/rate_limit.py`). How the
identity is derived depends on who connects to the API:

- **Direct connection** (compose publishes `api:8000`): identity is the socket
  peer. Forwarded headers are ignored entirely, so a client cannot rotate its
  identity by rotating `X-Forwarded-For`/`X-Real-IP`.
- **Through a proxy listed in `TRUSTED_PROXY_IPS`**: identity is the
  **rightmost untrusted** entry of the `X-Forwarded-For` chain (proxies append;
  leftmost entries are the ones a client forged). Entries that do not parse as
  IP addresses fail closed and the whole chain is discarded. `X-Real-IP` is
  accepted only from a trusted peer and only if it parses as an address.
- **Anything else**: forwarded headers are ignored; the peer is the identity.

### Operator rules

1. List in `TRUSTED_PROXY_IPS` **only** proxies you control that are the sole
   ingress to the API container (IPs or CIDRs, comma-separated). There is NO
   safe generic default. An earlier revision of this section suggested
   `TRUSTED_PROXY_IPS=172.16.0.0/12` for Compose; that advice is WITHDRAWN —
   it would trust roughly a million private addresses, so any container,
   VPN peer, or LAN host on any overlapping network that can reach the API
   would be treated as a trusted proxy. Work the other way round: observe
   the ONE address FastAPI actually sees nginx connect from (see
   "Verifying the observed peer" below) and trust exactly that address, or
   the /32 addresses of a small dedicated proxy subnet on an isolated
   Compose network. A range is safe only when EVERY peer inside it that can
   reach the API is an intended proxy no untrusted user can control; if you
   cannot prove that for a range, do not use the range. Any example value is
   illustrative only — check it does not overlap your deployment's networks
   before using it.
2. With the default (empty) every client behind the proxy **shares the
   proxy's single bucket** — restrictive, never permissive, but it can
   throttle legitimate users collectively. Configure the variable to get
   per-client buckets.
3. The edge must not forward client-supplied forwarding metadata blindly.
   `docker/nginx/frontend.conf` sets (not appends) `X-Forwarded-For
   $remote_addr` and `X-Real-IP $remote_addr`. That overwrite is correct
   ONLY while nginx is the outermost hop. If a load balancer, CDN, or
   another proxy of ours sits in front of nginx, `$remote_addr` at nginx is
   that hop's address, NOT the user's — do not copy either configuration
   without checking which hop actually observes the client address. In that
   topology nginx must instead append (`$proxy_add_x_forwarded_for`), the
   client IP must arrive from the LB over a mechanism the LB controls
   (Proxy Protocol or an LB-set header the network path protects), and
   `TRUSTED_PROXY_IPS` must list every internal hop. The rightmost-untrusted
   resolver handles appended chains correctly once the trust list matches
   the real hops; it cannot rescue a trust list that names the wrong hops.
4. The limiter stores counters **in process**. Limits do NOT coordinate across
   API replicas and are reset on restart. Single-container deployment only;
   configure `RATELIMIT_STORAGE_URI` (Redis) before scaling out.

### Why trusting the app-side resolution is sound

A client can only write the LEFT part of the chain. The rightmost entry is
appended by the trusted proxy from the actual socket, so a client cannot place
a chosen value (internal, loopback, or someone else's address) there. The
resolver walks right to left, skips only addresses in `TRUSTED_PROXY_IPS`, and
stops at the first untrusted address — the client's real address as observed
by our own proxy. Forged entries further left are never reached.

### Verifying the observed peer and the normalized headers

Do this once per deployment, and after any topology change, BEFORE filling in
`TRUSTED_PROXY_IPS`. The value that belongs in the variable is what the API
actually observes — not a subnet guess and not a remembered default:

1. **Observed socket peer.** Send one request through nginx and read the
   peer address from the API container's access log (uvicorn's access line
   begins with the client address). That exact value is what belongs in
   `TRUSTED_PROXY_IPS` for per-client buckets — as a single `/32` unless the
   proxy genuinely has several stable addresses.
2. **Emitted headers.** Temporarily point nginx at a throwaway listener
   instead of the API and confirm what it emits upstream: with the hardened
   edge, `X-Forwarded-For` must arrive as ONE value equal to the client
   address you sent the test request from, with any forged prefix gone, and
   `X-Real-IP` the same. Generate the test request yourself and log nothing
   beyond those two headers for it — never log arbitrary client headers.
3. **Repeat after changes.** New proxy, LB, or subnet move invalidates the
   recorded value; a stale trust entry either collapses all clients into one
   bucket (too narrow) or trusts a peer that is no longer ours (too broad).

### Manual verification checklist (run against a deployed stack)

The automated regression (`backend/tests/test_auth_rate_limits.py`) injects a
MODELLED proxy peer — the nginx container's expected compose address, set via
httpx `ASGITransport(client=...)` — plus representative forwarding headers,
and exercises the real rate-limit identity-resolution code. It does NOT start
Nginx, open a TCP connection to one, or prove the real network/proxy path; it
is an ASGI-level simulation of the edge's output, with no mocks inside the
identity-resolution logic itself. Real Nginx → FastAPI end-to-end validation
was **NOT RUN**: the authoring environment had no Docker (`docker: command
not found`), no nginx binary (`nginx: command not found`), and no reachable
OS package repository to install one. To verify the real proxy path once:

```bash
# 1. Through nginx — staging only, production settings. Login is limited to
#    10/minute (AUTH_LIMITS["login"] in backend/app/core/rate_limit.py), so
#    the test must send at least 11 requests. Every request comes from the
#    SAME test client while the forged X-Forwarded-For rotates — the edge
#    overwrites XFF with $remote_addr (docker/nginx/frontend.conf), so a
#    client-supplied header must NOT create new rate-limit identities.
#    BEFORE running: start from a clean rate-limit window — restart the
#    staging api container (clears the in-process limiter, rule 4 above) or
#    wait out the 60 s window — and use a test client IP no other traffic
#    shares.
#    Payload hygiene: the ENTIRE block below runs INSIDE A SUBSHELL, so the
#    EXIT/INT/TERM traps it installs can never outlive the block — pasting
#    it into an existing interactive shell leaves no traps behind. The
#    throwaway (intentionally invalid) credentials are written to a FRESH
#    PRIVATE directory: umask 077 is set BEFORE any file is created, the
#    directory comes from mktemp (unpredictable, mode 700), the payload file
#    is written only after creation and chmod 600 succeed (any failure aborts
#    before any request is sent), and the cleanup trap removes exactly the
#    file and directory this block created. Never write credentials to a
#    predictable shared path, never put the JSON itself into command-line
#    arguments, and never reuse a real account's password here. Paste this
#    whole block as one unit. This snippet is documentation: it was NOT
#    executed against a real service, and the values below are placeholders.
# -- payload lifecycle is scoped to this subshell (traps die with it) ------
(
  umask 077
  payload_dir=$(mktemp -d "${TMPDIR:-/tmp}/socopilot-login.XXXXXXXX") || exit 1
  chmod 700 "$payload_dir" || { rmdir -- "$payload_dir"; exit 1; }
  payload_file="$payload_dir/login-payload.json"

  cleanup_payload() {
    rm -f -- "$payload_file"
    rmdir -- "$payload_dir" 2>/dev/null
  }
  trap cleanup_payload EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  printf '%s\n' '{"tenant_name":"<tenant>","email":"<test-user>","password":"<throwaway-password>"}' > "$payload_file" \
    || { cleanup_payload; exit 1; }
  chmod 600 "$payload_file" || { cleanup_payload; exit 1; }

  for i in $(seq 1 12); do
    curl -sS -o /dev/null -w "%{http_code} " -X POST http://localhost:3000/api/v1/auth/login \
      -H 'Content-Type: application/json' \
      -H "X-Forwarded-For: 1.2.3.$((i % 4 + 1))" \
      --data-binary "@$payload_file"
  done; echo
  # 12 requests are sent so the whole expected shape is visible in one line:
  # 401 401 401 401 401 401 401 401 401 401 429 429
  # (A pytest-only override collapses limits to 1000/minute under the test
  # runner; a live staging server shows the real configured limits.)

  # 2. Confirm the hardened edge emits exactly the client address upstream
  #    (no forged prefix survives): on the API container, log
  #    request.headers["x-forwarded-for"] for one proxied request and check it
  #    equals your client address, with no extra comma-separated entries.

  # 3. Direct to the API, bypassing nginx, must ALSO be limited — keyed on the
  #    real client address, reusing the SAME private payload file created above
  #    (no second copy of credentials). Start from a FRESH window (restart the
  #    staging api container or wait out the 60 s window): do not reuse the
  #    bucket step 1 consumed, or this sequence is not independently measurable.
  for i in 1 2 3 4 5 6 7 8 9 10 11; do
    curl -sS -o /dev/null -w "%{http_code} " -X POST http://localhost:8000/api/v1/auth/login \
      -H 'Content-Type: application/json' \
      --data-binary "@$payload_file"
  done; echo
  # expect: 401 x10 then 429 — limits bind without the proxy too.
  # (The subshell now exits; its EXIT trap removes the payload file and the
  # private directory — nothing is left behind, and the shell that received
  # the paste keeps no traps of ours.)
)
```

Interpreting the result (production settings; a fast-exhausting sequence such
as "401 401 401 429" means the instance is running a test-only threshold, not
the documented production limit):

- MORE accepted attempts than the limit ⇒ the trust boundary is broken again —
  re-check `TRUSTED_PROXY_IPS` (rules above) and the nginx XFF overwrite
  before exposing the API further.
- 429 earlier than the 11th request ⇒ the window was not clean or another
  client shared the bucket (per-process limiter, rule 4) — reset and retry.
- Real Nginx → FastAPI end-to-end validation remains **NOT RUN** until an
  operator executes this checklist on a deployed stack; ASGI-level regression
  tests do not substitute for it.
