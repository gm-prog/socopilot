# GitHub Support ticket — purge cached pull-request refs (paste-ready)

> **How to file:** open <https://support.github.com/request> (or the owner
> account's "Contact GitHub Support" from the repo page), pick *Account or
> repository → Other*, and paste the text below as-is. Only a repository
> owner can file it. This cannot be done via the API — GitHub's cached PR
> refs are not exposed to any REST/GraphQL mutation.

---

**Subject:** History rewrite completed (second purge) — please purge cached `refs/pull/*` and closed-PR views for `gm-prog/socopilot`

**Body:**

Hello,

We completed two `git filter-repo` history rewrites on `gm-prog/socopilot` to
remove a leaked credential (expired JWT) from every branch.

**First purge (2026-09-22):** `git filter-repo --invert-paths --path frontend/public/token.txt`
removed that one path. It left the same blob reachable at `.soc_token` because
the check was path-based. Verification by path claimed "main is clean" but
verification by blob SHA showed the secret survived.

**Second purge (2026-09-23):** `git filter-repo --strip-blobs-with-ids /tmp/strip-blobs.txt --force`
where `/tmp/strip-blobs.txt` contained the leaked blob SHA
`b848f4c67b2635dcfd23b0107072eba560b7aeb4` plus three repomix-output blobs that
embedded the same JWT (`37e1584a99e3e91989a4462842ff8b4eee95bb5d`,
`810cb38876477b74799de8b41970c077689aa86b`,
`bee9402d46abc32296fd645f84d1664bbbcdd137`). The strip was by blob ID, not by
path, so all occurrences were removed regardless of filename.

After the second purge:

- `main` is verified clean by blob SHA:
  `git rev-list --objects origin/main | grep b848f4c67b2635dcfd23b0107072eba560b7aeb4` → no output
  `git rev-list --objects origin/main | grep -c 'frontend/public/token.txt'` → 0
  `git rev-list --objects origin/main | grep -c '\.soc_token'` → 0
- All branch refs were rewritten, including `alerts-page-store-migration`
  (previously retained, now also purged). Heads after rewrite:
  `main` → `506a60c`, `alerts-page-store-migration` → `e2e488b`,
  `arena/01a0ccea-socopilot` → `b9da463`.
- The five commits that carried `.soc_token` in the pre-second-purge history
  were: `a161257` (ancestor named in earlier ticket draft for
  `alerts-page-store-migration`), `2f23782` (cached head of `refs/pull/2`,
  titled "fix: security hardening — remove leaked JWT" — it removed
  `frontend/public/token.txt` while leaving the same secret as `.soc_token`),
  `14e6b4f`, `4e3b465`, `fa20c00`. All are now rewritten/pruned (commit count
  on `main` went 43 → 42, total across all branch refs 60 → 43, with one empty
  commit pruned).

What remains on GitHub's side is outside API reach, so we need your help
purging:

1. The cached pull-request head refs `refs/pull/1/head` … `refs/pull/8/head`
   for this repository. These still point at pre-second-purge commits that
   contain the removed blob and are still fetchable even though the
   corresponding PRs (#1–#8) are closed. Attempts to delete them via
   `git push --mirror` are rejected with `deny updating a hidden ref` on all
   eight, which is expected — only Support can clear them.
2. Any cached views/diffs/patches of the closed pull requests #1–#8
   (e.g. `github.com/gm-prog/socopilot/pull/2/files`) that may render content
   from the pre-rewrite commits.

Please clear these caches / unlink the cached refs so the old commits are no
longer served. We understand GC of orphaned objects happens on GitHub's side
after refs are released — the ask is specifically about the `refs/pull/*`
refs and PR-page caches, which historically require a Support intervention
after a history rewrite.

The repository owner can provide any verification you need.

Thank you.

---

**Reference data (fill in if Support asks):**
- Repository: `gm-prog/socopilot`
- First purge: 2026-09-22 (`git filter-repo --invert-paths --path frontend/public/token.txt`) — incomplete, left `.soc_token`
- Second purge: 2026-09-23 (`git filter-repo --strip-blobs-with-ids`) — complete, by blob SHA
- Leaked blob SHA (same content at two paths): `b848f4c67b2635dcfd23b0107072eba560b7aeb4`
- Surviving path after first purge: `.soc_token` (same blob as `frontend/public/token.txt`)
- Additional blobs purged in second run (repomix outputs embedding the JWT):
  `37e1584a99e3e91989a4462842ff8b4eee95bb5d` (`frontend/repomix-output.xml`),
  `810cb38876477b74799de8b41970c077689aa86b` (`repomix-output.xml`),
  `bee9402d46abc32296fd645f84d1664bbbcdd137` (`repomix-output.xml`)
- Five commits carrying `.soc_token` before second purge: `a161257`, `2f23782`, `14e6b4f`, `4e3b465`, `fa20c00`
- Branch refs after second purge (force-pushed): `main` → `506a60c` (42 commits, verified 0 objects contain blob), `alerts-page-store-migration` → `e2e488b`, `arena/01a0ccea-socopilot` → `b9da463`
- Branch refs deleted in first purge: `master`, `devin/1780897696-add-unit-tests`, `devin/1780897699-improve-error-handling`, `devin/1780897707-refactor-shared-utilities`, `devin/1780897712-security-hardening`
- Closed PRs whose cached heads predate the second rewrite: #1, #2, #3, #4, #5, #6, #7, #8
- Cached head SHAs observed after second purge (still serving old history): `refs/pull/1` → `620c671`, `refs/pull/2` → `2f23782`, `refs/pull/3` → `785085a`, `refs/pull/4` → `68ff070`, `refs/pull/5` → `353faef`, `refs/pull/6` → `2897045`, `refs/pull/7` → `d45d538`, `refs/pull/8` → `ce68c90`
- Verification used: blob-SHA search (`git rev-list --objects origin/main | grep <sha>`), not path-based

---

## Follow-up — re-verified 2026-09-29 (ticket #4784750, still open)

**Status: NOT yet purged.** Re-verified from a fresh, non-shallow clone six days
after the ticket was filed. Same results as before the ticket.

> **Re-check anytime in one command:** `./scripts/verify-github-purge.sh`.
> **[2026-10-22 note]** the script was revised after the run recorded below:
> it now separates the authenticated ref inventory from credential-isolated
> anonymous probes and exits `0` FULLY_PURGED, `1`
> CONTAINED_BUT_PURGE_INCOMPLETE (branches/tags clean, historical refs still
> exposing, anonymous access denied), `2` BRANCH_REGRESSION, `3`
> SCAN_FAILURE, `4` EXPOSED, `5` INCONCLUSIVE. An invalid control can no
> longer produce a confirmed verdict. The commands below are what the
> 2026-09-29 version ran.
> **[2026-10-23 note — current precedence; supersedes any earlier implied
> ordering]** `4` EXPOSED > `2` BRANCH_REGRESSION > `3` SCAN_FAILURE > `5`
> INCONCLUSIVE > `1` CONTAINED_BUT_PURGE_INCOMPLETE > `0` FULLY_PURGED.
> Confirmed anonymous access outranks everything because the data is currently
> accessible (the most urgent demonstrated impact); a confirmed branch/tag
> regression is an adverse repository-state finding that must not be obscured
> by a separate verification failure; a failed, shallow, or partial scan
> cannot support a successful purge claim and blocks a clean verdict without
> by itself proving exposure; `5` INCONCLUSIVE means the evidence and control
> probes are insufficient or unusable to decide safely; `1`
> CONTAINED_BUT_PURGE_INCOMPLETE means exposure is not currently confirmed but
> purge requirements remain incomplete; `0` FULLY_PURGED requires the
> complete, non-shallow inventory and required controls with no
> higher-priority finding. Confirmed lower-priority findings are still printed
> alongside the primary verdict (the same statement is in
> docs/SECURITY_RUNBOOK.md §4).

### Verification run on 2026-09-29

```bash
git ls-remote origin 'refs/pull/*'
# 620c67196df0e8a16783fd858ad1a0d9d6c7fad4  refs/pull/1/head
# 2f23782d925e14d773deba0d153cf672183f2734  refs/pull/2/head
# 785085a52c892896b87af5c87f21ebf2a19fb542  refs/pull/3/head
# 68ff070467fd32f230077bde8a7b5ff1e90e0ecd  refs/pull/4/head
# 353faef5e540b99ebed9d31825589ea307051f31  refs/pull/5/head
# 2897045dadcd37131e1036f9c0fd0d1e41843280  refs/pull/6/head
# d45d5381c0866dfde61d1b6767b643369de384ce  refs/pull/7/head
# ce68c900c888d6b99a4cbe64b95424b0dde15a57  refs/pull/8/head
# -> byte-for-byte identical to the pre-ticket listing; nothing has changed.

# 1. Secret still fetchable over the git protocol
git init probe && git remote add origin https://github.com/gm-prog/socopilot.git
git fetch origin refs/pull/1/head
git cat-file blob b848f4c67b2635dcfd23b0107072eba560b7aeb4
# -> returns the full 276-byte token

# 2. Secret still served over the plain HTTPS REST API (no git, no auth needed)
curl -s https://api.github.com/repos/gm-prog/socopilot/git/blobs/b848f4c67b2635dcfd23b0107072eba560b7aeb4
curl -s 'https://api.github.com/repos/gm-prog/socopilot/contents/.soc_token?ref=620c67196df0e8a16783fd858ad1a0d9d6c7fad4'
# -> both 200 OK
```

### What this confirms

- **Branches are clean.** In a full (non-shallow) mirror, none of the four leaked
  blobs is reachable from `main` (43 commits), `alerts-page-store-migration`,
  `arena/01a0ccea-socopilot`, or `arena/01a0cd1d-socopilot`. The second purge
  worked; only `refs/pull/*` still serves the old history.
- **All eight PR refs expose all four blobs.** No single PR is the culprit:
  `b848f4c`, `37e1584`, `810cb38`, `bee9402` are each reachable from
  `refs/pull/1` … `refs/pull/8`.
- **Exposure is public.** The repository is public, so anyone on the internet can
  retrieve the token with either method above.
- **No forks (fork count: 0)**, so no unreachable copies exist outside this repo.

### Blast radius of the still-exposed credential

The only secret in those blobs is one JWT. Decoded header/claims:

```
alg  HS256
typ  JWT
sub        5c4a1098-509b-4197-abc8-5b9df03d3f17
tenant_id  c7144923-151b-48c7-a800-6d4d4f2f2d13
role       admin
type       access
exp        1779978242  ->  2026-05-28T14:24:02Z   (EXPIRED ~4 months ago)
```

- No `ghp_`, `gho_`, `ghu_`, `ghs_`, `github_pat_`, `AKIA…`, or
  `-----BEGIN … PRIVATE KEY-----` strings exist in any object reachable from the
  PR refs — a full content scan of all 650 blobs found only this JWT.
- The token is expired, so it cannot be replayed against a backend that validates
  `exp`. Residual risk: disclosure of `sub` / `tenant_id` / `role`, and an
  offline attack on the HS256 signing key using the signature. Rotating the JWT
  signing key on the real deployment is still recommended
  (`docs/SECURITY_RUNBOOK.md`), but this is **not** an active-credential incident.
  > **[2026-10-22 note]** "Cannot be replayed" above is inference from the `exp`
  > claim, not a verified behaviour of the deployed verifier; deployed rejection
  > remains to be confirmed. The same caveat applies to the paste-ready draft
  > below ("no active-credential risk"). And rotating the JWT signing key does
  > NOT purge historical refs, stop anonymous reads, or retract data already
  > downloaded — those need GitHub Support cleanup and the access-control fix
  > respectively. See *Blast radius (recomputed 2026-10-22)* below for the
  > current, bounded wording. The 2026-09-29 observation is preserved as
  > written.

### Paste-ready reply to ticket #4784750

> **Subject:** Re: History rewrite completed (second purge) — please purge cached
> `refs/pull/*` and closed-PR views for `gm-prog/socopilot` (#4784750)
>
> Hello — following up on this ticket. I re-verified today (2026-09-29) and the
> cached refs are unchanged, so nothing has been purged yet:
>
> - `git ls-remote origin 'refs/pull/*'` still returns the same eight heads
>   (`620c671`, `2f23782`, `785085a`, `68ff070`, `353faef`, `2897045`, `d45d538`,
>   `ce68c90`) — identical to the listing in my original request.
> - `git fetch origin refs/pull/1/head` followed by
>   `git cat-file blob b848f4c67b2635dcfd23b0107072eba560b7aeb4` still returns
>   the full 276-byte token.
> - `GET /repos/gm-prog/socopilot/git/blobs/b848f4c67b2635dcfd23b0107072eba560b7aeb4`
>   and `GET /repos/gm-prog/socopilot/contents/.soc_token?ref=620c6719…` both
>   still return 200 over plain HTTPS.
> - All four leaked blobs (`b848f4c`, `37e1584`, `810cb38`, `bee9402`) are
>   reachable from **every** one of refs/pull/1..8.
> - Branch refs are confirmed clean — the purge itself succeeded; only the PR
>   refs remain. The repository is public and has zero forks.
>
> Could you confirm the ticket is still queued, and escalate if it needs a
> different team? Please purge `refs/pull/1/head` … `refs/pull/8/head` and the
> cached views/diffs/patches for PRs #1–#8. Happy to provide any further
> verification you need.
>
> Note: the exposed credential is a JWT that expired 2026-05-28, so there is no
> active-credential risk — but I would still like the history fully purged.

### Going private does not take effect instantly (measured 2026-09-29)

The repo was switched to private at ~09:52 UTC. Measured behaviour since:

| Path | Anonymous result |
|---|---|
| `https://github.com/gm-prog/socopilot` (web) | **404** within ~5 min — flipped correctly |
| `GET /repos/gm-prog/socopilot` (REST) | **200** — still served, still ~7 min later |
| `GET /repos/…/git/blobs/b848f4c…` (REST) | **200** — the token itself still downloadable |
| `git ls-remote` / `git fetch refs/pull/1/head` | **succeeds anonymously** — full ref list, token retrievable |

Control for the last row: `git ls-remote https://github.com/github/private-www.git`
(known private) is correctly refused with "Repository not found", so the
socopilot result is genuine public access, not a leaked credential on the test
machine. Conclusion (2026-09-29): flipping the repo private stops new exposure on the
web UI within minutes, but the git and REST read paths kept serving the old
public data for at least 20 minutes afterwards.

> **Correction 2026-10-22 — this conclusion did not hold.** The lag was not
> transient. Re-measured 23 days later, every row above is unchanged: the
> anonymous git read still succeeds and the blob still returns HTTP 200 with
> no credentials. See the 2026-10-22 section at the end of this file. Do not
> treat "we made it private" as having contained this.

### Interim mitigation (owner, browser)

GitHub cannot be made to drop PR refs from the API. Making the repository
private (**Settings → General → Danger Zone → Change repository visibility →
Make private**) is still worth doing and is fully reversible, but it must not
be relied on as containment:

- It is already done — the repo reports `"private": true`.
- It did **not** stop anonymous access. Measured 2026-10-22, 23 days after the
  flip, the anonymous git read and the unauthenticated REST blob fetch both
  still succeed (details in the next section).

The only credential-side action available to the owner without GitHub Support
is **rotating `SECRET_KEY`** (`docs/SECURITY_RUNBOOK.md` §1). It invalidates
the leaked token at every verifier that actually loads the new key — and does
nothing to the downloadable artifact, the surviving refs, or data already
fetched. Treat the visibility flag as hygiene, not as a fix.

The sandbox token here is a bot integration with `metadata=read` only, so it
cannot change visibility or read the Support ticket — the owner must do both.

---

## Re-verified 2026-10-22 — purge VERIFIED INCOMPLETE; anonymous access VERIFIED EXPOSED

**Purge status: VERIFIED INCOMPLETE.** Branch refs are clean; `refs/pull/*` is not,
and the leaked blobs remain retrievable with no credentials at all.

**Anonymous exposure: VERIFIED EXPOSED at 2026-10-22T09:55Z, re-confirmed
unchanged at 2026-10-22T10:24Z**, in a stripped environment (`env -i`, no
tokens, no Git config, no credential helpers) so the result cannot be an
accidental authenticated fetch. Controls: known-public
repo answered 200, known-private repo answered 404, nonexistent repo answered
404, and anonymous `git ls-remote` of both controls returned
"Repository not found". Against this repository the same probes returned 200
for repo metadata (twice), 200 with a 690-byte transfer for the leaked blob
(length recorded, contents never read), and a successful anonymous
`git ls-remote` listing `refs/pull/1/head` as `620c671` — while authenticated
metadata separately reports `"private": true`. Full sanitized log:
`security-ci-logs/23-anonymous-exposure-recheck.txt` (working-notes copy; the
durable copy lives in this document).

**Ticket #4784750 status: UNABLE TO VERIFY.** GitHub Support has no REST or
GraphQL API. The token available here is an integration token with `metadata=read`
only, so it can neither read the ticket nor change repository settings. Only a
repository owner can confirm the ticket state. Nothing below should be read as
confirming that Support has acted.

### What was run

```bash
./scripts/verify-github-purge.sh          # exit 1 = branch refs clean, PR refs still exposing (pre-revision semantics; see the [2026-10-22 note] above)
```

The anonymous probes were additionally run with credential sources removed
(`env -i PATH=... HOME=<empty dir>`, `GIT_CONFIG_GLOBAL=/dev/null`,
`GIT_CONFIG_SYSTEM=/dev/null`, `credential.helper=` disabled), and the blob
was requested with status code and byte length recorded only — its contents
were not printed, stored, or opened during these 2026-10-22 runs. (Earlier
incident work in 2026-09 had retrieved and displayed the token; that
retrieval is part of the dated 2026-09-29 record above and was not repeated.)

### Results

| Check | Result |
|---|---|
| Branch refs (`main`, `alerts-page-store-migration`, `arena/01a0ccea-socopilot`, `arena/01a0cd1d-socopilot`, `ci/frontend-typecheck-build-gate`) | ✅ all 5 CLEAN — no leaked blob reachable from any branch |
| `refs/pull/1..8/head` | ❌ all 8 present: `620c671`, `2f23782`, `785085a`, `68ff070`, `353faef`, `2897045`, `d45d538`, `ce68c90` — byte-identical to the pre-ticket listing |
| Blobs reachable from those refs | ❌ all four (`b848f4c`, `37e1584`, `810cb38`, `bee9402`) from every one of refs/pull/1..8 |
| `GET /repos/gm-prog/socopilot/git/blobs/b848f4c…` unauthenticated | ❌ HTTP 200, `size: 276`, content returned |
| `GET /repos/gm-prog/socopilot` unauthenticated | ❌ HTTP 200 |
| Anonymous `git ls-remote https://github.com/gm-prog/socopilot.git` | ❌ succeeds; `refs/pull/1/head` = `620c67196df0e8a16783fd858ad1a0d9d6c7fad4` |
| Authenticated repo metadata | `"private": true`, `"visibility": "private"`, `forks: 0` |

### Control — the method does discriminate

| Target | Anonymous git | Unauthenticated REST |
|---|---|---|
| `github/private-www` (known private) | `Repository not found` | `404` |
| `gm-prog/definitely-not-a-real-repo-xyz123` (nonexistent) | `Repository not found` | `404` |
| `gm-prog/socopilot` | **succeeds** | **200** |

Because the two controls are correctly refused, the socopilot result is genuine
anonymous access and not a leaked credential on the machine running the check.

### What changed since 2026-09-29

Nothing. The eight cached heads are byte-for-byte the same, and the four blobs
are served by the same two paths. The repository was flipped to private in
between; that did not change any of it.

### Blast radius (recomputed 2026-10-22)

The only secret in those blobs is one JWT. Decoded claims:

```
alg  HS256
sub        5c4a1098-509b-4197-abc8-5b9df03d3f17
tenant_id  c7144923-151b-48c7-a800-6d4d4f2f2d13
role       admin
type       access
exp        1779978242  ->  2026-05-28T14:24:02Z   (expired ~5 months ago)
```

The `exp` timestamp is in the past, so a verifier that correctly enforces
expiry should reject the token — that is inference from the claim, not a
verified property of the deployed system; deployed rejection remains to be
confirmed, and the token must not be retrieved or printed to test it.
Regardless of expiry, what remains is: disclosure of `sub` / `tenant_id` /
`role`; an offline attack surface on the HS256 signing key; and the fact
that the artefact is **anonymously downloadable right now**. Rotating the
JWT signing key invalidates old-key tokens only where every verifier loads
the new key; it does not purge `refs/pull/*`, stop anonymous reads, or
retract bytes already downloaded — those need GitHub Support and the
access-control fix respectively.

### Paste-ready reply to ticket #4784750 (2026-10-22 update)

> **Subject:** Re: History rewrite completed (second purge) — please purge cached
> `refs/pull/*` and closed-PR views for `gm-prog/socopilot` (#4784750)
>
> Following up again. I re-verified today (2026-10-22, 23 days after my last
> check) — twice, the second time from a stripped environment with no
> credentials, Git config, or credential helpers, against control
> repositories (a known-private repo and a nonexistent repo both correctly
> refused) — and nothing has changed. I also found a second problem.
>
> 1. **The refs are still there.** `git ls-remote origin 'refs/pull/*'` returns the
>    same eight heads (`620c671`, `2f23782`, `785085a`, `68ff070`, `353faef`,
>    `2897045`, `d45d538`, `ce68c90`), identical to my original request. All four
>    blobs (`b848f4c`, `37e1584`, `810cb38`, `bee9402`) remain reachable from every
>    one of refs/pull/1..8.
>
> 2. **The repository is private but is still served anonymously.** It reports
>    `"private": true` in the API, yet:
>    - `curl https://api.github.com/repos/gm-prog/socopilot` returns **200** with
>      no Authorization header;
>    - `curl https://api.github.com/repos/gm-prog/socopilot/git/blobs/b848f4c67b2635dcfd23b0107072eba560b7aeb4`
>      returns **200** with the full blob;
>    - `git ls-remote https://github.com/gm-prog/socopilot.git` succeeds
>      anonymously.
>    I controlled for my own test method: the same commands against
>    `github/private-www` (known private) correctly return 404 / "Repository not
>    found", so this is genuine anonymous access to socopilot.
>
> Could you please (a) purge `refs/pull/1/head` … `refs/pull/8/head` and the cached
> views/diffs/patches for PRs #1–#8, and (b) tell me why a repository flagged
> private is still readable over the anonymous git and REST read paths? The second
> point may be the more urgent of the two.
>
> The exposed credential is a JWT whose exp timestamp passed on 2026-05-28, so
> a verifier enforcing expiry should already reject it — we have not confirmed
> deployed rejection, and will rotate the signing key on our side regardless.
> I would like both issues resolved.
