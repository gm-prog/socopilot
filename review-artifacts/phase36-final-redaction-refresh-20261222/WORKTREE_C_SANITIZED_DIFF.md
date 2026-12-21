# Worktree C — Build v1 redaction — Sanitized Diff Review Rendering

| Field | Value |
|---|---|
| Branch | `review/phase36-build-v1-redaction-20261221` |
| Branch HEAD (diff base) | `bad505144aaf277247c53b9923597470bc5ee071` |
| Changed files | 3 |
| Staged files | 0 |
| Untracked files | 0 |
| Rendering type | review rendering of the working-tree diff; **not** an applicable patch |
| Redacted lines in this rendering | 11 |
| Intended remote destination | `review/phase36-build-v1` |

Branch state: uncommitted and unpublished. This rendering exists only for review.

## Sanitization legend

Every added, removed and context line that contained host-specific data is replaced by a whole-line marker:

- `[REDACTED LINE: host identity]` — a user or machine account name.
- `[REDACTED LINE: host identity (domain-qualified account)]` — a domain-qualified account name.
- `[REDACTED LINE: host-specific SID]` — a user or capability security identifier.
- `[REDACTED LINE: host-derived SID component]` — a machine-derived SID component.
- `[REDACTED LINE: host-specific user profile path]` — an absolute path inside a user profile.
- `[REDACTED LINE: host-specific UNC path]` — a network or WSL path that named the host.
- `[REDACTED LINE: inventory fingerprint]` — a capability inventory or sorted SID-set digest.

Retained by design: the `<username>` and `<your-user>` placeholders already present in the working tree,
well-known Windows group and integrity SIDs, generic Windows system paths, ordinary file digests,
and the transcript structure and test results.

## Redaction summary for this artifact

| File | Redacted lines |
|---|---|
| `README.md` | 1 |
| `docker/docker-compose.yml` | 1 |
| `review-artifacts/phase36-build-v1/REVIEW.md` | 9 |

| Category | Redacted lines |
|---|---|
| host identity | 11 |

## Diff

````diff
diff --git a/README.md b/README.md
index 804c971..f4b37a4 100644
--- a/README.md
+++ b/README.md
@@ -50,7 +50,7 @@ This repository is linked to GitHub:
 ### 1. Prepare environment
 
 ```powershell
-[REDACTED LINE: host identity]
+cd c:\Users\<username>\OneDrive\Documents\socopilot
 copy .env.example .env
 ```
 
@@ -73,6 +73,31 @@ Where to set it depends on how the backend runs:
   example `CORS_ORIGINS=["https://your-frontend.example.com"]`) or inject it
   into the containers explicitly through your deployment platform.
 
+### Ollama data directory
+
+The Compose file has no fixed host path for Ollama model data. Set
+`OLLAMA_DATA_DIR` in your local `.env` (created from `.env.example`) before
+you run the Compose stack:
+
+```dotenv
+OLLAMA_DATA_DIR=/absolute/path/to/ollama-data
+```
+
+- Use an absolute path to an existing Ollama data directory.
+- On Docker Desktop with WSL, use the WSL-mounted form of that directory,
+  for example `/mnt/c/Users/<your-user>/path/to/ollama-data`.
+- Compose stops with a clear error when the variable is missing or empty, so
+  it never mounts the wrong directory without a message.
+- The container path stays `/root/.ollama`.
+- Never commit the local `.env`.
+
+If you run Compose from the repository root, point Compose at the root
+directory and the root `.env`:
+
+```powershell
+docker compose --project-directory . --env-file .env -f docker/docker-compose.yml config
+```
+
 ### 2. Start the stack
 
 ```powershell
diff --git a/docker/docker-compose.yml b/docker/docker-compose.yml
index 2da59be..fe7da44 100644
--- a/docker/docker-compose.yml
+++ b/docker/docker-compose.yml
@@ -46,7 +46,7 @@ services:
     ports:
     - 127.0.0.1:11434:11434
     volumes:
-[REDACTED LINE: host identity]
+    - ${OLLAMA_DATA_DIR:?Set OLLAMA_DATA_DIR in your local .env file}:/root/.ollama
     restart: unless-stopped
 
   api:
diff --git a/review-artifacts/phase36-build-v1/REVIEW.md b/review-artifacts/phase36-build-v1/REVIEW.md
index dc70186..1cdcb73 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -4,15 +4,15 @@
 
 | File | Description |
 |------|-------------|
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
-[REDACTED LINE: host identity]
+| `/home/<username>/socopilot-phase36-build-v1/manifest.json` | 154-record manifest, PID-ordered, canonical JSON lines |
+| `/home/<username>/socopilot-phase36-build-v1/manifest.sha256` | Canonical digest and canonicalization method |
+| `/home/<username>/socopilot-phase36-build-v1/interop.cs` | C# P/Invoke declarations and safe buffer-parsing helpers |
+| `/home/<username>/socopilot-phase36-build-v1/child-source.ps1` | Per-batch child inspection script |
+| `/home/<username>/socopilot-phase36-build-v1/parent-source.ps1` | Parent orchestration and output-validation implementation |
+| `/home/<username>/socopilot-phase36-build-v1/launcher.ps1` | Final self-contained compressed launcher with integrity guard |
+| `/home/<username>/socopilot-phase36-build-v1/build.ps1` | Deterministic packaging procedure |
+| `/home/<username>/socopilot-phase36-build-v1/tests/` | Synthetic validation harness and test inputs |
+| `/home/<username>/socopilot-phase36-build-v1/REVIEW.md` | This document |
 
 ## 2. Exact manifest reconciliation and digest methodology
 
````
