"""Replace the tables of §7 of ``EVIDENCE.md`` with the rendered ones.

The tables of the evidence document are **never** written by hand: they
are rendered from ``benchmark-results.json`` by
``render_evidence_tables.py``, and this script splices that rendered
text into the document, between the ``### Table 1`` heading and the
``### 7.1`` heading.

The script is idempotent: when the block is already there it is
replaced, and when it is absent it is inserted before the anchor.

Usage::

    python apply_evidence_tables.py [benchmark-results.json] [EVIDENCE.md]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

START = "### Table 1 —"
END = "### 7.1 What the benchmark shows"


def render(results: Path) -> str:
    completed = subprocess.run(
        [sys.executable, str(HERE / "render_evidence_tables.py"), str(results)],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.rstrip("\n")


def main() -> None:
    results = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "benchmark-results.json")
    document = Path(sys.argv[2] if len(sys.argv) > 2 else HERE / "EVIDENCE.md")

    text = document.read_text()
    tables = render(results)
    end = text.index(END)

    if START in text:
        start = text.index(START)
        text = text[:start] + tables + "\n\n" + text[end:]
    else:
        text = text[:end] + tables + "\n\n" + text[end:]

    document.write_text(text)
    print(f"the tables of {document.name} were replaced from {results.name}")


if __name__ == "__main__":
    main()
