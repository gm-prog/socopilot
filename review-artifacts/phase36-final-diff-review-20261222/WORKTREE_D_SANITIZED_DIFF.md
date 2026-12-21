diff --git a/README.md b/README.md
index 804c971..6b86ab5 100644
--- a/README.md
+++ b/README.md
@@ -50,7 +50,7 @@ This repository is linked to GitHub:
 ### 1. Prepare environment
 
 ```powershell
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 copy .env.example .env
 ```
 
diff --git a/docker/docker-compose.yml b/docker/docker-compose.yml
index 2da59be..22acedb 100644
--- a/docker/docker-compose.yml
+++ b/docker/docker-compose.yml
@@ -46,7 +46,7 @@ services:
     ports:
     - 127.0.0.1:11434:11434
     volumes:
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
     restart: unless-stopped
 
   api:
diff --git a/review-artifacts/phase36-build-v1/REVIEW.md b/review-artifacts/phase36-build-v1/REVIEW.md
index a17037d..49b7fce 100644
--- a/review-artifacts/phase36-build-v1/REVIEW.md
+++ b/review-artifacts/phase36-build-v1/REVIEW.md
@@ -31,8 +31,8 @@ remain NOT RUN. No real target process, token, or host state was inspected.
 
 - Four-field schema: `workspace`, `readonly`, `workspace_by_cwd` (10 entries), `writable_root_by_path` (129 entries)
 - Validates exact keys, value types, cardinalities
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
[REDACTED: host-specific content removed for public review]
 - Ordinal string comparison for SID sorting
 - 141 unique SIDs
 
