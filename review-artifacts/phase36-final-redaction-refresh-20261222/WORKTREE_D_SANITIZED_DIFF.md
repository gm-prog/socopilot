# Worktree D — Build v1 Fix redaction — Sanitized Diff Review Rendering

| Field | Value |
|---|---|
| Branch | `review/phase36-build-v1-fix-redaction-20261221` |
| Branch HEAD (diff base) | `32e55a2b34341fd59f199f0b929fd6c094e0f808` |
| Changed files | 3 |
| Staged files | 0 |
| Untracked files | 0 |
| Rendering type | review rendering of the working-tree diff; **not** an applicable patch |
| Redacted lines in this rendering | 4 |
| Intended remote destination | `review/phase36-build-v1-fix` |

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
| `review-artifacts/phase36-build-v1/REVIEW.md` | 2 |

| Category | Redacted lines |
|---|---|
| host identity | 2 |
| inventory fingerprint | 2 |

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
index a17037d..49b7fce 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -31,8 +31,8 @@ remain NOT RUN. No real target process, token, or host state was inspected.
 
 - Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 - Validates exact keys, value types, cardinalities
-[REDACTED LINE: inventory fingerprint]
-[REDACTED LINE: inventory fingerprint]
+- Raw hash: `[REDACTED: inventory fingerprint]`
+- Sorted SID-set hash: `[REDACTED: inventory fingerprint]`
 - Ordinal string comparison for SID sorting
 - 141 unique SIDs
 
````
