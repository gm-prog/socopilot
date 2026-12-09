#!/usr/bin/env python3
"""Probe: does PostgreSQL's uuid order match the hexadecimal string order?

The exact path breaks a tie by the alert id, and the legacy path breaks
it by ``str(alert_id)``.  The two orders have to be the same, otherwise
the two paths would disagree on the order of two rows with the very same
distance.

The claim in ``app/vector/exact.py`` is that PostgreSQL's byte-wise uuid
comparison is the same order as the comparison of the hexadecimal text
form.  This probe checks it on random pairs -- including pairs that
differ only in the last byte, and pairs that straddle the byte/dash
boundaries of the text form.
"""

from __future__ import annotations

import os
import random
import sys
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("SECRET_KEY", "stageb-probe-secret-key-0123456789")
os.environ.setdefault("APP_ENV", "test")

from sqlalchemy import create_engine, text


def main() -> None:
    url = os.environ["PROBE_DATABASE_URL"]
    engine = create_engine(url)

    rng = random.Random(20261209)
    pairs = 4000

    ids = [uuid.uuid4() for _ in range(pairs)]
    # Pairs that differ only in the last byte -- the case where the byte
    # order and the text order could disagree.
    for _ in range(pairs // 2):
        base = uuid.uuid4()
        other = uuid.UUID(int=int(base) ^ rng.getrandbits(8))
        ids.append(base)
        ids.append(other)

    with engine.begin() as conn:
        conn.execute(
            text("SELECT id FROM unnest(CAST(:ids AS uuid[])) AS id"),
            {"ids": "{" + ",".join(str(i) for i in ids) + "}"},
        ).fetchall()

    # The database's own ordering of the very same set.
    with engine.begin() as conn:
        ordered = [
            row[0]
            for row in conn.execute(
                text("SELECT id FROM unnest(CAST(:ids AS uuid[])) AS id ORDER BY id"),
                {"ids": "{" + ",".join(str(i) for i in ids) + "}"},
            ).fetchall()
        ]

    by_text = sorted(ids, key=str)
    by_bytes = sorted(ids, key=lambda u: u.bytes)

    print(f"ids                    : {len(ids)}")
    print(f"database order == text order : {ordered == by_text}")
    print(f"database order == byte order : {ordered == by_bytes}")
    print(f"text order == byte order      : {by_text == by_bytes}")

    if ordered != by_text:
        for index, (a, b) in enumerate(zip(ordered, by_text, strict=True)):
            if a != b:
                print(f"  first difference at {index}: {a} vs {b}")
                break
        raise SystemExit(1)

    engine.dispose()


if __name__ == "__main__":
    main()
