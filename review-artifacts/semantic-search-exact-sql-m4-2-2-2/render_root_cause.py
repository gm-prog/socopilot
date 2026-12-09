"""Render the five-form table of §8.2 of ``EVIDENCE.md``.

The table of the root-cause experiment is **not** written by hand: it
is rendered from ``plans/root-cause-probe.json``, the raw report of
``probe_root_cause.py``, so that the table and the report cannot
disagree.

Usage::

    python render_root_cause.py [plans/root-cause-probe.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROWS = (
    (
        "both vectors as text parameters (the form of before the correction)",
        "two **text parameters**, cast per row (the form of before the correction)",
    ),
    (
        "only the query vector as a text parameter",
        "the query vector as a text parameter, the zero vector as a literal",
    ),
    (
        "only the zero vector as a text parameter",
        "the query vector as a literal, the zero vector as a text parameter",
    ),
    ("both vectors as literals", "two **literals**"),
    (
        "both vectors as vector parameters (the production form)",
        "two **`vector` parameters** (the production form)",
    ),
)


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "plans/root-cause-probe.json")
    data = json.loads(path.read_text())
    forms = data["forms"]

    print("| the two vectors reach the database as | the plan | p50 |")
    print("|---|---|---|")
    for key, label in ROWS:
        form = forms[key]
        print(f"| {label} | {form['plan_state']} | **{form['p50_ms']:.3f} ms** |")

    both_text = forms[ROWS[0][0]]["p50_ms"]
    query_text = forms[ROWS[1][0]]["p50_ms"]
    zero_text = forms[ROWS[2][0]]["p50_ms"]
    literals = forms[ROWS[3][0]]["p50_ms"]
    vectors = forms[ROWS[4][0]]["p50_ms"]
    query_cost = both_text - zero_text
    zero_cost = both_text - query_text

    print()
    print("The table isolates the cause exactly:")
    print()
    print(
        f"* the **query vector** costs **{query_cost:.0f} ms** of the "
        f"{both_text:.0f} ms — its text is about 10 kB and it was parsed "
        "once for every row of the tenant;"
    )
    print(
        f"* the **zero vector** costs **{zero_cost:.0f} ms** of the "
        f"{both_text:.0f} ms — it is a short text, but it was parsed once "
        "per row as well;"
    )
    print(
        f"* together the two casts cost **{query_cost + zero_cost:.0f} ms** of "
        f"the {both_text:.0f} ms."
    )
    print()
    print(
        "And the production form — the two vectors bound as `vector` — is "
        f"**as fast as inlining them as literals** ({vectors:.1f} ms against "
        f"{literals:.1f} ms)."
    )


if __name__ == "__main__":
    main()
