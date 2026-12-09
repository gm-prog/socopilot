"""Render the before/after comparison block of ``EVIDENCE.md``.

The block of §8.3.1 of the evidence document is **not** written by
hand: it is rendered from ``plans/application-plan-probe.json``, the
raw report of ``probe_application_plan.py``, so that the numbers of the
document and the numbers of the probe cannot disagree.

Usage::

    python render_probe_comparison.py [plans/application-plan-probe.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

FORMS = (
    ("after", "**after** the correction (the vectors as vectors)"),
    ("before", "**before** the correction (the vectors as text)"),
)


def _ms(value) -> str:
    if value is None:
        return "–"
    return f"{value:.3f} ms"


def main() -> None:
    path = Path(
        sys.argv[1] if len(sys.argv) > 1 else "plans/application-plan-probe.json"
    )
    data = json.loads(path.read_text())
    comparison = data["before_after_comparison"]
    forms = comparison["forms"]

    print(
        "| the form of the statement, through the **database retrieval path**, "
        "10 000 rows | p50 | p95 | min | max | samples | plan state | "
        "statements per execution |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for key, label in FORMS:
        form = forms[key]
        print(
            f"| {label} | **{_ms(form['p50_ms'])}** | {_ms(form['p95_ms'])} | "
            f"{_ms(form['min_ms'])} | {_ms(form['max_ms'])} | {form['samples']} | "
            f"{form['plan_state']} "
            f"({form['generic_plans_during_measurement']}G/"
            f"{form['custom_plans_during_measurement']}C during the measured "
            f"executions) | {form['statements_per_execution']} |"
        )

    ratio = forms["before"]["p50_ms"] / forms["after"]["p50_ms"]
    print()
    print(f"The ratio of the two p50 is **{ratio:.2f}**.")
    print()
    print(
        "Both forms were measured with the **same** database, the same tenant, the "
        "same statistics and the same warm cache, on **one connection** and in "
        f"**one session**, with **{comparison['warmup_executions']} warm-ups** and "
        f"**{comparison['measured_executions']} measured executions** each, "
        "**interleaved** (one execution of each form per round) so that the "
        "drift of the machine cannot be mistaken for a difference between the "
        "forms.  The plan counters of ``pg_prepared_statements`` show that both "
        "prepared statements ran the measured executions with the **generic** "
        f"plan ({forms['after']['generic_plans_during_measurement']} generic and "
        f"{forms['after']['custom_plans_during_measurement']} custom plans during "
        f"the measured executions for the form of after the correction, and "
        f"{forms['before']['generic_plans_during_measurement']} generic and "
        f"{forms['before']['custom_plans_during_measurement']} custom for the form "
        "of before it).  The raw samples are in the report."
    )


if __name__ == "__main__":
    main()
