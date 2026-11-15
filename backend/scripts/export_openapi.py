#!/usr/bin/env python3
"""Generate or verify the repository's canonical OpenAPI document."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
DEFAULT_OUTPUT = REPO_ROOT / "openapi.json"

sys.path.insert(0, str(BACKEND_ROOT))

from app.main import app  # noqa: E402


def generate_openapi_bytes() -> bytes:
    """Return deterministic, UTF-8 encoded OpenAPI JSON."""
    schema = app.openapi()
    document = json.dumps(
        schema,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    return (document + "\n").encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output or verification file (default: repository openapi.json)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether the existing file matches the generated document",
    )
    args = parser.parse_args()

    output = args.output
    if not output.is_absolute():
        output = Path.cwd() / output

    generated = generate_openapi_bytes()

    if args.check:
        if not output.is_file():
            print(f"ERROR: OpenAPI document not found: {output}", file=sys.stderr)
            return 1

        existing = output.read_bytes()
        if existing != generated:
            print(
                f"ERROR: {output} is out of date. "
                "Regenerate it with backend/scripts/export_openapi.py.",
                file=sys.stderr,
            )
            return 1

        print(f"OK: {output} matches the generated OpenAPI document.")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_bytes(generated)
    temporary.replace(output)

    print(f"Generated {output} ({len(generated)} bytes, UTF-8).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
