#!/usr/bin/env python3
"""The negative controls of Stage B.

A test that cannot fail proves nothing.  Each control below breaks
**one** rule of the implementation and shows that the corresponding test
of the Stage B suite fails.  The implementation is restored after every
control, and the control fails loudly if its patch does not apply.

Usage::

    python negative_controls.py

It needs the disposable PostgreSQL of the sandbox (``TEST_DATABASE_URL``
and friends) and the Stage B suite.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXACT = REPO / "backend" / "app" / "vector" / "exact.py"
BACKEND = REPO / "backend"
OUT = Path(__file__).resolve().parent / "negative-controls"

#: Every control: a name, the (old, new) pair that breaks one rule, the
#: test that has to fail, and what the defect is.
CONTROLS = [
    (
        "NC-B1-the-tenant-fence",
        (
            """                NormalizedAlert.id == AlertEmbedding.alert_id,
                NormalizedAlert.tenant_id == AlertEmbedding.tenant_id,""",
            """                NormalizedAlert.id == AlertEmbedding.alert_id,""",
        ),
        "test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot",
        "the cross-tenant row leaks into the answer",
    ),
    (
        "NC-B2-the-rollout-rule",
        (
            "    if readiness.requires_legacy_path:",
            "    if False and readiness.requires_legacy_path:",
        ),
        "test_a_partially_converted_tenant_is_served_by_the_legacy_path",
        "the unconverted row disappears from the answer",
    ),
    (
        "NC-B3-the-zero-vector-rule",
        (
            """            AlertEmbedding.embedding_v
            == cast(bindparam("zero_vector", value=zero_vector, type_=Vector()), Vector()),
            literal(1.0),
        ),""",
            """            False,
        ),""",
        ),
        "test_a_zero_vector_scores_zero_and_ranks_above_a_negative_score",
        "the zero vector sorts below the negative scores",
    ),
    (
        "NC-B4-the-tie-break",
        # The tie-break is *reversed*.  Dropping it altogether would not
        # be a reliable control: "ORDER BY distance" alone leaves the
        # order of the equal rows undefined, so the test could pass by
        # accident.  A reversed tie-break is a deterministic defect.
        (
            "        .order_by(inner.c.distance, inner.c.alert_id)",
            "        .order_by(inner.c.distance, inner.c.alert_id.desc())",
        ),
        "test_equal_distances_are_ordered_by_the_alert_id",
        "the tied rows come back in the reversed order",
    ),
    (
        "NC-B5-the-dimension-rule",
        (
            """            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )""",
            """            AlertEmbedding.embedding_v.is_not(None),
        )""",
        ),
        "test_a_stored_vector_of_another_dimension_is_not_scored",
        "pgvector refuses the comparison of two dimensions",
    ),
    (
        "NC-B6-the-join-before-the-limit",
        (
            """    return (
        select(
            inner.c.alert_id,
            inner.c.title,
            (literal(1.0) - inner.c.distance).label("score"),
        )
        .order_by(inner.c.distance, inner.c.alert_id)
        .limit(bindparam("limit", value=limit))
    )""",
            """    # The control ranks the embeddings alone and joins the alerts
    # afterwards: a cross-tenant row can then consume one of the K
    # slots, exactly the defect the join-before-limit rule prevents.
    ranked = (
        select(
            AlertEmbedding.alert_id.label("alert_id"),
            distance.label("distance"),
        )
        .select_from(AlertEmbedding)
        .where(
            AlertEmbedding.tenant_id
            == bindparam("tenant_id", value=tenant_id, type_=AlertEmbedding.tenant_id.type),
            AlertEmbedding.model_name
            == bindparam("profile_id", value=profile_id, type_=AlertEmbedding.model_name.type),
            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )
        .order_by(distance)
        .limit(bindparam("limit", value=limit))
    ).subquery()

    return (
        select(
            ranked.c.alert_id,
            NormalizedAlert.title.label("title"),
            (literal(1.0) - ranked.c.distance).label("score"),
        )
        .select_from(ranked)
        .join(
            NormalizedAlert,
            NormalizedAlert.id == ranked.c.alert_id,
        )
        .order_by(ranked.c.distance, ranked.c.alert_id)
    )""",
        ),
        "test_a_cross_tenant_row_neither_leaks_nor_takes_a_slot",
        "the cross-tenant row consumes the first slot",
    ),
]


def reset_database() -> None:
    """A controlled population: the schema is dropped and migrated again."""
    from sqlalchemy import create_engine, text

    url = os.environ["TEST_DATABASE_URL"]
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        check=True,
        env={**os.environ},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )


def run_test(selector: str) -> tuple[int, str]:
    """Run one test of the Stage B suite and report its exit code."""
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", selector],
        cwd=BACKEND,
        check=False,
        env={**os.environ},
        capture_output=True,
        text=True,
    )
    return completed.returncode, completed.stdout + completed.stderr


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    original = EXACT.read_text()
    failures = 0

    try:
        for name, (old, new), test, defect in CONTROLS:
            print(f"=== {name} ===", flush=True)

            if old not in original:
                print(
                    f"  RESULT: INCONCLUSIVE -- the original text of the rule "
                    f"was not found in {EXACT.name}"
                )
                failures += 1
                continue

            EXACT.write_text(original.replace(old, new, 1))
            reset_database()
            code, output = run_test(
                f"tests/test_semantic_search_exact_db.py::{test}"
            )
            (OUT / f"{name}.txt").write_text(output)

            if code == 0:
                print(
                    f"  RESULT: FAILED -- the control did NOT detect the "
                    f"defect ({defect})"
                )
                failures += 1
            else:
                print(f"  RESULT: ok -- the defect was detected ({defect})")
    finally:
        EXACT.write_text(original)

    print()
    if failures:
        print(f"{failures} control(s) were inconclusive or did not detect their defect.")
        raise SystemExit(1)
    print(f"All {len(CONTROLS)} negative controls detected their defect.")


if __name__ == "__main__":
    main()
