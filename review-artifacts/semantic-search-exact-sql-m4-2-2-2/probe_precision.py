#!/usr/bin/env python3
"""Probe: how far apart are the legacy score and the exact SQL score?

The JSONB column holds the *float64* numbers the embedding service
produced; the typed column holds the same numbers as *float32* (that is
what pgvector stores).  The legacy path computes the cosine similarity
in float64 (Python), the exact path computes it in float32 (pgvector).
This probe measures the difference on random vectors of realistic
dimension, and how often it is large enough to change the *order* of
two rows whose scores are nearly equal.
"""

from __future__ import annotations

import math
import os
import random
import statistics
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("SECRET_KEY", "stageb-probe-secret-key-0123456789")
os.environ.setdefault("APP_ENV", "test")

from sqlalchemy import create_engine


def float32(values: list[float]) -> list[float]:
    """Round every value to the nearest float32, the way pgvector stores it."""
    import struct

    return [struct.unpack("f", struct.pack("f", v))[0] for v in values]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def pgvector_cosine(conn, query: list[float], stored: list[float]) -> float:
    """The distance pgvector computes, and the score the route publishes."""
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT 1.0 - (CAST(%s AS vector) <=> CAST(%s AS vector))",
            (
                "[" + ",".join(repr(v) for v in query) + "]",
                "[" + ",".join(repr(v) for v in stored) + "]",
            ),
        )
        return cursor.fetchone()[0]


def main() -> None:
    url = os.environ["PROBE_DATABASE_URL"]
    engine = create_engine(url)
    conn = engine.raw_connection()

    dim = 768
    rows = 400
    trials = 5
    diffs: list[float] = []
    rounded_mismatches = 0
    comparisons = 0
    order_flips = 0

    rng = random.Random(20261209)
    for trial in range(trials):
        query = [rng.gauss(0.0, 1.0) for _ in range(dim)]
        vectors = [[rng.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(rows)]

        legacy_scores = [cosine(query, v) for v in vectors]
        exact_scores = [pgvector_cosine(conn, query, v) for v in vectors]

        for legacy, exact in zip(legacy_scores, exact_scores, strict=True):
            diffs.append(abs(legacy - exact))
            comparisons += 1
            if round(legacy, 4) != round(exact, 4):
                rounded_mismatches += 1

        # How often does the difference change the *order* of the two
        # paths?  Only a pair whose scores are within the difference can
        # be flipped.
        legacy_order = sorted(range(rows), key=lambda i: (-legacy_scores[i], i))
        exact_order = sorted(range(rows), key=lambda i: (-exact_scores[i], i))
        if legacy_order != exact_order:
            for position, (a, b) in enumerate(zip(legacy_order, exact_order, strict=True)):
                if a != b:
                    order_flips += 1
                    gap = abs(legacy_scores[a] - legacy_scores[b])
                    if trial == 0 and position < 3:
                        print(
                            f"    first difference at position {position}: "
                            f"legacy score gap {gap:.3e}"
                        )
                    break

    print(f"comparisons            : {comparisons}")
    print(f"max |legacy - exact|   : {max(diffs):.3e}")
    print(f"p99 |legacy - exact|   : {sorted(diffs)[int(len(diffs) * 0.99)]:.3e}")
    print(f"mean |legacy - exact|  : {statistics.fmean(diffs):.3e}")
    print(f"rounded-to-4 mismatch  : {rounded_mismatches} / {comparisons}")
    print(f"trials whose order differed: {order_flips} / {trials}")

    engine.dispose()


if __name__ == "__main__":
    main()
