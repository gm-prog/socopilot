#!/usr/bin/env python3
"""Negative controls for the M4.2.1 semantic-search embedding contract.

Every control removes exactly one guarantee from the implementation, runs
the targeted test that pins that guarantee down, and restores the source
byte-for-byte afterwards.  A control *passes* when the targeted test
**fails**: that is the proof that the test really detects the guarantee
and that the guarantee is load-bearing.

The four controls cover the four product guarantees of M4.2.1:

* **NC-1 -- the Ollama wire contract.**  The request must use the modern
  field ``input``.  The mutation sends the superseded ``prompt`` field
  again.
* **NC-2 -- the model-specific preprocessing.**  The Nomic profile must
  apply the documented ``search_document:`` / ``search_query:`` retrieval
  prefixes.  The mutation drops the prefix.
* **NC-3 -- the compatibility filter.**  A vector of another profile or
  of another dimension must never be scored.  The mutation restores the
  old behaviour of scoring it as ``0.0``.
* **NC-4 -- the non-blocking retrieval.**  The embedding call must not
  run on the event loop.  The mutation calls it directly.

The script restores every modified file byte-for-byte (verified by
SHA-256), including when the targeted run fails.

    python3 review-artifacts/semantic-search-contract-m4-2-1/negative-controls/negative-controls.py

Usage:
    python3 negative-controls.py            # run every control
    python3 negative-controls.py NC-2       # run a single control
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[3]
BACKEND = REPO / "backend"

EMBEDDING_SERVICE = BACKEND / "app/services/embedding.py"
VECTOR_STORE = BACKEND / "app/vector/store.py"
SEARCH_ROUTE = BACKEND / "app/api/v1/search.py"

CONTRACT_SUITE = "tests/test_embedding_contract.py"


class Control:
    """One guarantee that a test has to detect."""

    def __init__(
        self,
        identifier: str,
        guarantee: str,
        edits: list[tuple[pathlib.Path, str, str]],
        test_name: str,
    ) -> None:
        self.identifier = identifier
        self.guarantee = guarantee
        self.edits = edits
        self.test_name = test_name

    @property
    def paths(self) -> list[pathlib.Path]:
        seen: list[pathlib.Path] = []
        for path, _, _ in self.edits:
            if path not in seen:
                seen.append(path)
        return seen

    def apply(self) -> None:
        for path, old, new in self.edits:
            source = path.read_text(encoding="utf-8")
            if source.count(old) != 1:
                raise SystemExit(
                    f"{self.identifier}: the mutation anchor is not unique in "
                    f"{path} ({source.count(old)} matches)"
                )
            path.write_text(source.replace(old, new, 1), encoding="utf-8")

    def restore(self, originals: dict[pathlib.Path, bytes]) -> None:
        for path, original in originals.items():
            path.write_bytes(original)


# ---------------------------------------------------------------------------
# The mutation anchors
# ---------------------------------------------------------------------------

# NC-1: the request field of the modern Ollama embed contract.
MODERN_REQUEST_FIELD = (
    '        payload = {"model": self.profile.model, "input": text}',
    '        payload = {"model": self.profile.model, "prompt": text}',
)

# NC-2: the retrieval prefixes the Nomic model documents.
NOMIC_RETRIEVAL_PREFIXES = (
    """    "nomic-task-prefix-v1": {
        "document": "search_document: ",
        "query": "search_query: ",
    },""",
    """    "nomic-task-prefix-v1": {
        "document": "",
        "query": "",
    },""",
)

# NC-3: the compatibility filter of the scoring.
COMPATIBILITY_FILTER = (
    """        if not is_compatible(vector, row.model_name, query_vector, query_profile_id):
            # A vector of another space: it is not a score, it is not a hit.
            continue""",
    """        if not is_compatible(vector, row.model_name, query_vector, query_profile_id):
            # MUTATION (negative control NC-3): the old behaviour -- an
            # incompatible vector is scored as 0.0 instead of being dropped.
            scored.append((row.alert_id, 0.0))
            continue""",
)

# NC-4: the offloading of the blocking embedding call.
NON_BLOCKING_EMBEDDING = (
    "        result = await run_in_threadpool(embed_query, body.query)",
    "        result = embed_query(body.query)",
)

# NC-5: the profile identity of the query vector.  This is the defect the
# follow-up is about: the result was built with ``list(vector)``, which
# drops the profile the vector carries, so the route could not know which
# vector space the query belonged to.
PROFILE_PROPAGATION = (
    "    return EmbeddingResult(vector=vector, profile=profile, purpose=purpose)",
    "    return EmbeddingResult(vector=list(vector), profile=profile, purpose=purpose)",
)

# NC-6: the compatibility filter of the scoring.  Comparing the
# dimensions only admits the vectors of another model.
PROFILE_FILTER = (
    """    if len(row_vector) != len(query_vector):
        return False
    return row_profile_id == query_profile_id""",
    """    if len(row_vector) != len(query_vector):
        return False
    return True""",
)

# NC-7: the fail-closed guard of the route together with the
# dimension-only downgrade of the store -- the original defect chain: the
# route continues without a known profile and the store compares the
# dimensions only.
FAIL_CLOSED_GUARD = (
    """    if not query_profile_id or vector_profile_id != query_profile_id:
        logger.error(
            "semantic_search_query_profile_unknown "
            "result_profile=%s vector_profile=%s comparison=none",
            query_profile_id,
            vector_profile_id,
        )
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return SemanticSearchResponse(
            results=[],
            message="Embedding service unavailable",
            status="embedding_unavailable",
        )""",
    """    if not query_profile_id or vector_profile_id != query_profile_id:
        # MUTATION (negative control NC-7): warn and continue instead of
        # failing closed.
        logger.warning(
            "semantic_search_query_profile_unknown "
            "result_profile=%s vector_profile=%s comparison=dimension_only",
            query_profile_id,
            vector_profile_id,
        )""",
)

DIMENSION_ONLY_FALLBACK = (
    """    if not query_profile_id:
        # The space of the query is unknown: nothing may be scored.
        return False""",
    """    if not query_profile_id:
        # MUTATION (negative control NC-7): dimension-only comparison.
        return True""",
)

SCORE_WITHOUT_PROFILE = (
    """    if not query_profile_id:
        raise ValueError(
            "the identity of the query's vector space is required to score "
            "stored vectors: a dimension-only comparison would admit the "
            "vectors of another model"
        )""",
    """    if not query_profile_id:
        # MUTATION (negative control NC-7): the profile identity is no
        # longer required for the scoring.
        pass""",
)


CONTROLS: list[Control] = [
    Control(
        "NC-1",
        "the modern Ollama /api/embed request field is `input`, not `prompt`",
        [(EMBEDDING_SERVICE, *MODERN_REQUEST_FIELD)],
        "test_embed_request_uses_the_modern_input_field",
    ),
    Control(
        "NC-2",
        "the Nomic profile applies the documented retrieval prefixes",
        [(EMBEDDING_SERVICE, *NOMIC_RETRIEVAL_PREFIXES)],
        "test_nomic_document_input_uses_the_search_document_prefix",
    ),
    Control(
        "NC-3",
        "a vector of another profile or dimension is never scored",
        [(VECTOR_STORE, *COMPATIBILITY_FILTER)],
        "test_a_vector_of_another_profile_does_not_participate_in_ranking",
    ),
    Control(
        "NC-4",
        "the embedding call does not run on the event loop",
        [(SEARCH_ROUTE, *NON_BLOCKING_EMBEDDING)],
        "test_the_search_does_not_block_the_event_loop",
    ),
    Control(
        "NC-5",
        "the query result keeps the identity of its vector space",
        [(EMBEDDING_SERVICE, *PROFILE_PROPAGATION)],
        "test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query",
    ),
    Control(
        "NC-6",
        "a stored vector of another profile is never scored",
        [(VECTOR_STORE, *PROFILE_FILTER)],
        "test_the_route_scores_only_vectors_of_the_profile_that_generated_the_query",
    ),
    Control(
        "NC-7",
        "the route fails closed when the query profile identity is unknown",
        [
            (SEARCH_ROUTE, *FAIL_CLOSED_GUARD),
            (VECTOR_STORE, *DIMENSION_ONLY_FALLBACK),
            (VECTOR_STORE, *SCORE_WITHOUT_PROFILE),
        ],
        "test_a_query_result_without_a_profile_is_refused",
    ),
]


def run_targeted(test_name: str) -> tuple[bool, str]:
    # The same environment the CI backend job uses: the shared conftest
    # imports the application, which reads the settings at import time.
    env = dict(os.environ)
    env["SECRET_KEY"] = "ci-test-secret-key-0123456789abcdef"
    env["APP_ENV"] = "test"
    with tempfile.NamedTemporaryFile("w+", suffix=".log") as log:
        completed = subprocess.run(
            [
                "/tmp/m421-venv/bin/python",
                "-m",
                "pytest",
                "-q",
                f"{CONTRACT_SUITE}::{test_name}",
                "-p",
                "no:randomly",
            ],
            cwd=BACKEND,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
        log.flush()
        log.seek(0)
        output = log.read()
    return completed.returncode == 0, output


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    selected = sys.argv[1:]
    controls = [c for c in CONTROLS if not selected or c.identifier in selected]
    if not controls:
        print("no control matches", file=sys.stderr)
        return 2

    failures = 0
    for control in controls:
        originals = {path: path.read_bytes() for path in control.paths}
        before = {path: sha256(path) for path in control.paths}
        print(f"\n=== {control.identifier}: {control.guarantee}")
        print(f"    target: {CONTRACT_SUITE} :: {control.test_name}")
        try:
            control.apply()
            passed, output = run_targeted(control.test_name)
        finally:
            control.restore(originals)
        after = {path: sha256(path) for path in control.paths}
        restored = all(before[p] == after[p] for p in before)

        if not restored:
            failures += 1
            print("    RESULT: FAIL -- the source was not restored byte-for-byte")
            continue
        print("    source restored byte-for-byte (sha256 verified)")
        if passed:
            failures += 1
            print(
                "    RESULT: FAIL -- the targeted test still passed, "
                "the guarantee is NOT detected"
            )
        else:
            detail = ""
            for line in output.splitlines():
                if "AssertionError" in line or line.strip().startswith("E "):
                    detail = line.strip()
                    break
            print(f"    RESULT: ok -- the targeted test failed as expected ({detail})")

    print(f"\n{len(controls) - failures}/{len(controls)} controls behaved as expected")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
