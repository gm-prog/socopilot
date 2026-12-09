"""Render the evidence tables of ``EVIDENCE.md`` from the result file.

The tables of the evidence document are **not** written by hand: they
are rendered from ``benchmark-results.json``, so that a table and the
result file can never disagree.

Usage::

    python render_evidence_tables.py [benchmark-results.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _ms(value) -> str:
    if value is None:
        return "–"
    if value >= 1000:
        return f"{value / 1000:.2f} s"
    return f"{value:.0f} ms"


def _mib(value) -> str:
    if value is None:
        return "–"
    if value == 0:
        return "**0 B**"
    return f"{value / (1024 * 1024):.1f} MiB"


def _plan_state(block) -> str:
    plans = block.get("prepared_plans") or {}
    state = plans.get("plan_state", "–")
    if state == "unknown":
        # The route took the legacy path, so the ranking statement was
        # never prepared on that connection.
        return "no ranking statement (the legacy path)"
    return f"{state} ({plans.get('generic_plans', 0)}G/{plans.get('custom_plans', 0)}C)"


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "benchmark-results.json")
    data = json.loads(path.read_text())

    print("### Table 1 — the skewed scenario, the database retrieval path\n")
    print(
        "| rows | limit | path | p50 | p95 | min | max | "
        "samples | plan state | path stmts | path RSS growth |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for scenario in data["scenarios"]:
        if scenario["scenario"] != "skewed":
            continue
        for measurement in scenario["measurements"]:
            route = measurement["route"]
            path_taken = (route.get("result") or {}).get("path", "–")
            print(
                f"| {scenario['scale']:,} | {measurement['limit']} | `{path_taken}` | "
                f"{_ms(route['p50_ms'])} | {_ms(route['p95_ms'])} | "
                f"{_ms(route['min_ms'])} | {_ms(route['max_ms'])} | "
                f"{route['samples']} | {_plan_state(route)} | "
                f"{route['statements']} | {_mib(route['rss_growth_bytes'])} |"
            )

    print("\n### Table 2 — the skewed scenario, the helpers next to the retrieval path\n")
    print(
        "| rows | limit | legacy p50 | exact p50 | exact p95 | exact min | exact max | "
        "exact samples | legacy stmts | exact stmts | legacy RSS growth | exact RSS growth |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for scenario in data["scenarios"]:
        if scenario["scenario"] != "skewed":
            continue
        for measurement in scenario["measurements"]:
            legacy = measurement.get("legacy")
            exact = measurement["exact"]
            legacy_p50 = _ms(legacy["p50_ms"]) if legacy else "not measured"
            legacy_stmts = legacy["statements"] if legacy else "–"
            legacy_rss = _mib(legacy["rss_growth_bytes"]) if legacy else "–"
            print(
                f"| {scenario['scale']:,} | {measurement['limit']} | {legacy_p50} | "
                f"{_ms(exact['p50_ms'])} | {_ms(exact['p95_ms'])} | "
                f"{_ms(exact['min_ms'])} | {_ms(exact['max_ms'])} | "
                f"{exact['samples']} | {legacy_stmts} | {exact['statements']} | "
                f"{legacy_rss} | {_mib(exact['rss_growth_bytes'])} |"
            )

    print("\n### Table 3 — the plan states, measured separately\n")
    print(
        "| rows | scenario | limit | retrieval-path p50 (the plan the connection chose) | "
        "retrieval-path p50 (custom plan) | ranking-helper p50 (the plan the connection chose) | "
        "ranking-helper p50 (custom plan) |"
    )
    print("|---|---|---|---|---|---|---|")
    for scenario in data["scenarios"]:
        for measurement in scenario["measurements"]:
            route = measurement["route"]
            exact = measurement["exact"]
            route_custom = measurement.get("route_custom_plan") or {}
            exact_custom = measurement.get("exact_custom_plan") or {}
            print(
                f"| {scenario['scale']:,} | {scenario['scenario']} | "
                f"{measurement['limit']} | "
                f"{_ms(route['p50_ms'])} ({_plan_state(route)}) | "
                f"{_ms(route_custom.get('p50_ms'))} ({_plan_state(route_custom)}) | "
                f"{_ms(exact['p50_ms'])} ({_plan_state(exact)}) | "
                f"{_ms(exact_custom.get('p50_ms'))} ({_plan_state(exact_custom)}) |"
            )

    print("\n### Table 4 — the other scenarios\n")
    print(
        "| rows | scenario | limit | path | p50 | p95 | samples | "
        "path stmts | path RSS growth | legacy p50 | ranking-helper p50 | the "
        "retrieval path's answer == the answer of the path it chose |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for scenario in data["scenarios"]:
        if scenario["scenario"] == "skewed":
            continue
        for measurement in scenario["measurements"]:
            route = measurement["route"]
            legacy = measurement.get("legacy")
            exact = measurement["exact"]
            parity = measurement.get("route_matches_chosen_path")
            parity_text = "–"
            if parity is not None:
                parity_text = "yes" if parity.get("same_order") else "**no — by design**"
            path_taken = (route.get("result") or {}).get("path", "–")
            print(
                f"| {scenario['scale']:,} | {scenario['scenario']} | "
                f"{measurement['limit']} | `{path_taken}` | "
                f"{_ms(route['p50_ms'])} | {_ms(route['p95_ms'])} | "
                f"{route['samples']} | {route['statements']} | "
                f"{_mib(route['rss_growth_bytes'])} | "
                f"{_ms(legacy['p50_ms']) if legacy else 'not measured'} | "
                f"{_ms(exact['p50_ms'])} | {parity_text} |"
            )


if __name__ == "__main__":
    main()
