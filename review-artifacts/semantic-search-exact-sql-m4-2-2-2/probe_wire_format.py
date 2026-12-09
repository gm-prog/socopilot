"""The wire format of the two vector parameters, before and after the correction.

The correction of §0.3 of ``EVIDENCE.md`` changed the *declared type* of
the two vector parameters: they used to travel as **text** (a text
parameter that the statement cast to ``vector``), and they now travel as
**vectors** (a parameter of the ``vector`` type).

This probe answers the question that the change raises: *did the value
that reaches the database change?*

The two formatters of the code of **before** the correction were:

* the query vector: ``"[" + ",".join(repr(float(v)) for v in vector) + "]"``
* the zero vector: ``"[" + ",".join(["0"] * dimensions) + "]"``

The two formatters of the code of **after** the correction are pgvector's
own bind processor, ``pgvector.vector.Vector._to_db``.

The probe reports, for both parameters:

* whether the **text** is byte for byte the same;
* whether the **vector** is the same -- which is asked of the database
  itself, with ``vector_in`` as the judge.

The answer is not the same for the two parameters, and that is why the
question is asked of both of them.

Run it with::

    DATABASE_URL=postgresql+asyncpg://... python probe_wire_format.py

It writes ``plans/wire-format-probe.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import random
import sys

from pgvector.vector import Vector as PgVector
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "backend"))

from app.vector.exact import build_exact_rank_statement

# --- the formatters of the code of BEFORE the correction ------------------
# (verbatim from git show HEAD:backend/app/vector/exact.py)


def old_query_vector_text(vector) -> str:
    """The old formatter of the query vector."""
    return "[" + ",".join(repr(float(v)) for v in vector) + "]"


def old_zero_vector_text(dimensions: int) -> str:
    """The old formatter of the zero vector."""
    return "[" + ",".join(["0"] * dimensions) + "]"


def _profile() -> dict:
    return {"profile_id": "text-embedding-3-small"}


async def _same_vector(session, left: str, right: str) -> bool:
    """Asks the database whether the two texts are the same vector."""
    result = await session.execute(
        text("SELECT CAST(:left AS VECTOR) = CAST(:right AS VECTOR)"),
        {"left": left, "right": right},
    )
    return result.scalar() is True


def _bound_vectors(vector, dimensions: int) -> tuple[list, list]:
    """The two vector parameters of the statement, as they are bound."""
    statement = build_exact_rank_statement(
        "00000000-0000-0000-0000-000000000000",
        _profile()["profile_id"],
        vector,
        dimensions,
        10,
    )
    compiled = statement.compile(dialect=asyncpg_dialect.dialect())
    bound = [value for value in compiled.params.values() if isinstance(value, list)]
    assert len(bound) == 2, bound
    zero = [value for value in bound if set(value) == {0.0}]
    query = [value for value in bound if set(value) != {0.0}]
    assert len(zero) == 1 and len(query) == 1, bound
    return zero[0], query[0]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="plans/wire-format-probe.json")
    args = parser.parse_args()

    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    report = {
        "question": (
            "did the value that reaches the database change when the two "
            "vector parameters stopped travelling as text?"
        ),
        "before": {
            "query_vector": '"[" + ",".join(repr(float(v)) for v in vector) + "]"',
            "zero_vector": '"[" + ",".join(["0"] * dimensions) + "]"',
        },
        "after": {
            "both": "pgvector.vector.Vector._to_db (the bind processor of the vector type)",
        },
        "cases": [],
    }

    async with SessionLocal() as session:
        # ---- the representative cases --------------------------------
        cases = [
            ("ordinary", [0.1, 1 / 3, -0.0, 1e-8, 0.5, 0.25]),
            ("negative", [-0.5, -1.25, -3.0]),
            ("integral", [1.0, 2.0, 3.0]),
            ("tiny", [1e-30, 5e-324]),
            ("large", [1e30, -1e30]),
            ("one dimension", [0.75]),
        ]
        for name, vector in cases:
            dimensions = len(vector)
            zero, query = _bound_vectors(vector, dimensions)
            old_query = old_query_vector_text(vector)
            new_query = PgVector._to_db([float(v) for v in query])
            old_zero = old_zero_vector_text(dimensions)
            new_zero = PgVector._to_db([float(v) for v in zero])
            report["cases"].append(
                {
                    "case": name,
                    "dimensions": dimensions,
                    "query_vector": {
                        "old_text": old_query,
                        "new_text": new_query,
                        "text_is_identical": old_query == new_query,
                        "same_vector": await _same_vector(session, old_query, new_query),
                    },
                    "zero_vector": {
                        "old_text": old_zero,
                        "new_text": new_zero,
                        "text_is_identical": old_zero == new_zero,
                        "same_vector": await _same_vector(session, old_zero, new_zero),
                    },
                }
            )

        # ---- the random cases ----------------------------------------
        random_case = random.Random(20261209)
        identical = 0
        same_vector = 0
        total = 200
        for _ in range(total):
            dimensions = random_case.choice([3, 8, 16, 32])
            vector = [random_case.uniform(-10.0, 10.0) for _ in range(dimensions)]
            zero, query = _bound_vectors(vector, dimensions)
            old_query = old_query_vector_text(vector)
            new_query = PgVector._to_db([float(v) for v in query])
            if old_query == new_query:
                identical += 1
            if await _same_vector(session, old_query, new_query):
                same_vector += 1
        report["random_query_vectors"] = {
            "samples": total,
            "text_identical": identical,
            "same_vector": same_vector,
        }

    await engine.dispose()

    path = pathlib.Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")

    print("the query vector")
    for case in report["cases"]:
        q = case["query_vector"]
        print(
            f"  {case['case']:<16} text identical: {q['text_is_identical']!s:<5} "
            f"same vector: {q['same_vector']}"
        )
    print("the zero vector")
    for case in report["cases"]:
        z = case["zero_vector"]
        print(
            f"  {case['case']:<16} text identical: {z['text_is_identical']!s:<5} "
            f"same vector: {z['same_vector']}"
        )
    print("200 random query vectors:", report["random_query_vectors"])
    print(f"the raw report was written to {path}")


if __name__ == "__main__":
    asyncio.run(main())
