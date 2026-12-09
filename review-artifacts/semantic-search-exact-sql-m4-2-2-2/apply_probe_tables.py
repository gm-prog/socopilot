"""Splice the rendered probe blocks into ``EVIDENCE.md``.

Two blocks of the evidence document are **never** written by hand:

* the five-form table of §8.2 (the root-cause experiment), rendered
  from ``plans/root-cause-probe.json`` by ``render_root_cause.py``;
* the controlled before/after block of §8.3.1, rendered from
  ``plans/application-plan-probe.json`` by
  ``render_probe_comparison.py``.

This script replaces both with the freshly rendered text.  It is
idempotent: when a block is already there it is replaced, and when it
is absent it is inserted before its anchor.

Usage::

    python apply_probe_tables.py [EVIDENCE.md]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

ROOT_CAUSE_START = "| the two vectors reach the database as | the plan | p50 |"
ROOT_CAUSE_END = "### 8.3 The correction"
COMPARISON_START = "| the form of the statement, through the **database retrieval path**"
COMPARISON_END = "The change is deliberately minimal:"


def render(script: str, report: str) -> str:
    completed = subprocess.run(
        [sys.executable, str(HERE / script), str(HERE / report)],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.rstrip("\n")


def splice(text: str, start_marker: str, end_marker: str, block: str) -> str:
    end = text.index(end_marker)
    if start_marker in text:
        start = text.index(start_marker)
        return text[:start] + block + "\n\n" + text[end:]
    return text[:end] + block + "\n\n" + text[end:]


def main() -> None:
    document = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "EVIDENCE.md")
    text = document.read_text()

    root_cause = render("render_root_cause.py", "plans/root-cause-probe.json")
    text = splice(text, ROOT_CAUSE_START, ROOT_CAUSE_END, root_cause)

    comparison = render(
        "render_probe_comparison.py", "plans/application-plan-probe.json"
    )
    text = splice(text, COMPARISON_START, COMPARISON_END, comparison)

    document.write_text(text)
    print(f"the two probe blocks of {document.name} were replaced from the reports")


if __name__ == "__main__":
    main()
