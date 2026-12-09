"""The generic plan, reproduced through the **application path**.

The earlier probe (``probe_prepared.py``) reproduced the generic-plan
regression with a raw asyncpg connection and a hand-written statement.
This probe does the same thing through the **production code**: the
real ``AsyncSession`` on ``postgresql+asyncpg``, the real statement
builder of ``app.vector.exact`` and the real helper of
``app.api.v1.search``.

It answers five questions:

1. how long does the production statement take per execution, and when
   does the prepared statement switch from the custom plan to the
   generic one -- the answer decides **what a steady-state
   measurement has to measure**;
2. what do the two plans look like;
3. what does the *generic* plan cost, and what would it cost with the
   ``OFFSET 0`` fence written as a literal, or without the fence at all
   -- both are **textual variants of the production statement**, the
   production code is not touched;
4. **the controlled before/after comparison** -- the statement of
   before the correction of 2026-12-09 and the statement of after it,
   measured through the **same** application retrieval layer, on the
   **same** connection, in the **same** session, **interleaved**, so
   that the comparison cannot be explained by the state of the
   machine;
5. what would a targeted mitigation (``plan_cache_mode`` scoped to the
   statement's own session) buy, and what does it cost.

**What is measured is the database retrieval path, not a request.**
The retrieval layer of the application is measured -- the readiness
aggregate, the decision of the rollout, and the retrieval helper the
route then takes.  The embedding call and the latency of the
embedding provider, the profile validation that happens before the
database work, the HTTP/ASGI/authentication overhead and the response
serialization are **outside** this probe; the **full endpoint /
end-to-end latency** is **not measured** here.

Nothing here is a production change: the probe only measures.

Usage::

    BENCH_DATABASE_URL=postgresql+asyncpg://... \
        python probe_application_plan.py --rows 10000 --executions 30
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time

sys.path.insert(0, "/home/user/socopilot/backend")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from benchmark import (
    WARMUP_EXECUTIONS,
    Counter,
    _analyze,
    _exact_call,
    _percentiles,
    _prepared_plan_state,
    _reset,
    _route_call,
    build_previous_rank_statement,
    seed,
)
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def _plan_state_line(state: dict) -> str:
    return (
        f"plan_state={state['plan_state']} "
        f"generic_plans={state['generic_plans']} "
        f"custom_plans={state['custom_plans']}"
    )


def _compile(statement):
    """The production statement as asyncpg sees it.

    Returns the SQL text with the ``$n`` placeholders and the values in
    the order of those placeholders.  The values are put through the
    bind processors of their types, because the raw statements of this
    probe are sent with ``exec_driver_sql`` -- which does not run them.
    """
    compiled = statement.compile(dialect=asyncpg_dialect.dialect())
    values = []
    for name, value in compiled.params.items():
        type_ = compiled.binds[name].type
        processor = type_.bind_processor(asyncpg_dialect.dialect())
        values.append(processor(value) if processor is not None else value)
    return str(compiled), values


def _rebuild(sql: str, values: list, transform) -> tuple[str, list]:
    """Rewrite a statement and renumber its ``$n`` placeholders.

    ``transform`` receives the statement with the placeholders marked
    (``\u00ab7\u00bb`` instead of ``$7``) and returns the rewritten
    statement.  A placeholder that the rewrite removes disappears from
    the statement -- and from the list of the values.  The placeholders
    that remain are renumbered from 1, so that the result is a
    statement PostgreSQL accepts.

    The values keep the order of the placeholders **as they appear in
    the statement**, which is the order the values travel in.
    """
    marked = re.sub(r"\$(\d+)", lambda m: f"\u00ab{int(m.group(1))}\u00bb", sql)
    rewritten = transform(marked)
    kept = [int(match) for match in re.findall(r"\u00ab(\d+)\u00bb", rewritten)]
    remap = {original: index + 1 for index, original in enumerate(kept)}
    final = re.sub(
        r"\u00ab(\d+)\u00bb",
        lambda m: "$" + str(remap[int(m.group(1))]),
        rewritten,
    )
    return final, [values[original - 1] for original in kept]


async def _measure_sql(session, sql: str, values: list, executions: int) -> dict:
    """Run a raw statement on the production connection and describe it.

    The statement is executed through ``AsyncSession`` on the **same**
    connection, so the prepared statement is the one the application
    uses.
    """
    connection = await session.connection()
    for _ in range(WARMUP_EXECUTIONS):
        await connection.exec_driver_sql(sql, tuple(values))
    durations = []
    for _ in range(executions):
        started = time.perf_counter()
        await connection.exec_driver_sql(sql, tuple(values))
        durations.append((time.perf_counter() - started) * 1000.0)
    reported = _percentiles(durations)
    reported["prepared_plans"] = await _prepared_plan_state(session)
    return reported


async def _retrieval_counters(session, form: str) -> dict:
    """The plan counters of the ranking statement of **one** form.

    ``pg_prepared_statements`` holds the plan cache of the session.
    The ranking statement is the one whose text holds the **distance
    operator** (``<=>``): the readiness aggregate never looks at the
    dimension, and the compatibility check of the empty-ranking branch
    does but does not rank.  The two forms are told apart by the cast:
    the statement of before the correction casts a **text** parameter
    (``::VARCHAR AS VECTOR``) and the statement of after it does not.
    """
    rows = (
        await session.execute(
            text(
                "SELECT name, generic_plans, custom_plans, statement "
                "FROM pg_prepared_statements ORDER BY name"
            )
        )
    ).all()
    entries = []
    for row in rows:
        statement = row.statement or ""
        if "vector_dims" not in statement or "<=>" not in statement:
            continue
        is_before = "::VARCHAR AS VECTOR" in statement
        if (form == "before") != is_before:
            continue
        entries.append(
            {
                "name": row.name,
                "generic_plans": row.generic_plans,
                "custom_plans": row.custom_plans,
            }
        )
    generic = sum(entry["generic_plans"] for entry in entries)
    custom = sum(entry["custom_plans"] for entry in entries)
    if generic == 0 and custom == 0:
        state = "unknown"
    else:
        state = "generic" if generic >= custom else "custom"
    return {
        "plan_state": state,
        "generic_plans": generic,
        "custom_plans": custom,
        "statements": entries,
    }


def _plan_shape(plan: dict) -> list:
    """The shape of a plan: the nodes, with their depth."""
    nodes = []

    def walk(node, depth=0):
        nodes.append({"depth": depth, "node_type": node.get("Node Type")})
        for child in node.get("Plans", []):
            walk(child, depth + 1)

    walk(plan["Plan"])
    return nodes


def _walk(node, depth: int = 0, out=None) -> list:
    if out is None:
        out = []
    out.append(
        {
            "depth": depth,
            "node_type": node.get("Node Type"),
            "actual_rows": node.get("Actual Rows"),
            "actual_loops": node.get("Actual Loops"),
            "actual_total_time_ms": node.get("Actual Total Time"),
            "plan_rows": node.get("Plan Rows"),
        }
    )
    for child in node.get("Plans", []):
        _walk(child, depth + 1, out)
    return out


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--executions", type=int, default=30)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--out", default="plans/application-plan-probe.json")
    args = parser.parse_args()

    from app.vector.exact import build_exact_rank_statement

    url = os.environ["BENCH_DATABASE_URL"]
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    await _reset(url)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")
    # The statistics are refreshed, exactly as the benchmark does it.
    # Without them the planner plans with the statistics of the empty
    # table, which is the subject of `probe_plan_stats.py` and of the
    # stale-statistics reproduction -- not of this probe.
    await _analyze(url)

    tenant = info["tenant_ids"][0]
    vector = info["query_vector"]
    profile = info["profile"]
    dimensions = info["dim"]

    report: dict = {
        "rows": args.rows,
        "tenant_rows": info["counts"][0],
        "dimensions": dimensions,
        "limit": args.limit,
        "warmup_executions": WARMUP_EXECUTIONS,
        "measured_executions": args.executions,
    }

    print(f"rows {args.rows}, tenant rows {info['counts'][0]}, dim {dimensions}, "
          f"limit {args.limit}")
    print()

    statement = build_exact_rank_statement(
        tenant, profile, vector, dimensions, args.limit
    )
    sql, values = _compile(statement)

    # ---- 1. the production statement, execution by execution -----------
    print("=== 1. the production statement through the exact ranking helper, "
          "execution by execution ===")
    async with SessionLocal() as session:
        durations = []
        timeline = []
        for index in range(WARMUP_EXECUTIONS + args.executions):
            started = time.perf_counter()
            await _exact_call(session, tenant, vector, profile, dimensions, args.limit)()
            elapsed = (time.perf_counter() - started) * 1000.0
            marker = "warm-up" if index < WARMUP_EXECUTIONS else "measured"
            durations.append(elapsed)
            state = await _prepared_plan_state(session)
            timeline.append(
                {
                    "execution": index + 1,
                    "phase": marker,
                    "elapsed_ms": round(elapsed, 3),
                    "generic_plans": state["generic_plans"],
                    "custom_plans": state["custom_plans"],
                    "plan_state": state["plan_state"],
                }
            )
            print(f"  {index + 1:>3} {marker:<9} {elapsed:9.2f} ms   {_plan_state_line(state)}")

        measured = durations[WARMUP_EXECUTIONS:]
        reported = _percentiles(measured)
        print()
        print(f"  measured: {reported}")
        print(f"  the plan the application uses: "
              f"{_plan_state_line(await _prepared_plan_state(session))}")
        print()
    report["execution_timeline"] = timeline
    report["measured_exact_ranking_helper"] = {
        "measured_layer": (
            "the exact ranking helper in isolation: one ranking statement, "
            "no readiness aggregate.  This is NOT the retrieval path and "
            "NOT the endpoint."
        ),
        **reported,
    }

    # ---- 2. the plans --------------------------------------------------
    print("=== 2. the two plans of the production statement ===")
    plans = {}
    async with SessionLocal() as session:
        for mode in ("auto", "force_custom_plan", "force_generic_plan"):
            await session.execute(text(f"SET plan_cache_mode = {mode}"))
            connection = await session.connection()
            raw = await connection.exec_driver_sql(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, tuple(values)
            )
            plan = raw.scalar()
            if isinstance(plan, str):
                plan = json.loads(plan)
            else:
                plan = plan[0]
            plans[mode] = plan
            print(f"  plan_cache_mode = {mode:>18}: "
                  f"{plan['Execution Time']:9.1f} ms   "
                  f"planning {plan['Planning Time']:.1f} ms")
            for row in _walk(plan["Plan"]):
                print(f"      {'  ' * row['depth']}{row['node_type']} "
                      f"rows={row['actual_rows']} loops={row['actual_loops']} "
                      f"time={row['actual_total_time_ms']}")
        await session.execute(text("SET plan_cache_mode = auto"))
    report["plans"] = plans
    print()

    # ---- 3. the variants of the fence ----------------------------------
    print("=== 3. the variants of the fence (textual; the production code is untouched) ===")
    fence = " LIMIT ALL OFFSET $11::INTEGER"
    assert fence in sql, "the production statement no longer has the expected fence"

    literal_sql, literal_values = _rebuild(
        sql, values, lambda marked: marked.replace(fence, " LIMIT ALL OFFSET 0")
    )
    nofence_sql, nofence_values = _rebuild(
        sql, values, lambda marked: marked.replace(fence, "")
    )

    variants = {
        "production (OFFSET as a bound parameter)": (sql, values),
        "fence as a literal (OFFSET 0)": (literal_sql, literal_values),
        "no fence at all": (nofence_sql, nofence_values),
    }

    # The variants are measured **interleaved**, one execution of each
    # variant per round, on one connection per variant. A sequential
    # measurement (all of one variant, then all of the next) lets the
    # state of the machine drift between the variants, and it produced a
    # difference that the interleaved measurement does not reproduce.
    variant_sessions = {}
    for label in variants:
        # A fresh session: the prepared statement cache of a connection
        # is per connection, so every variant starts from the same state.
        session = SessionLocal()
        await session.execute(text("SET plan_cache_mode = auto"))
        variant_sessions[label] = session

    variant_samples = {label: [] for label in variants}
    for label, (variant_sql, variant_values) in variants.items():
        connection = await variant_sessions[label].connection()
        for _ in range(WARMUP_EXECUTIONS):
            await connection.exec_driver_sql(variant_sql, tuple(variant_values))
    for _ in range(args.executions):
        for label, (variant_sql, variant_values) in variants.items():
            connection = await variant_sessions[label].connection()
            started = time.perf_counter()
            await connection.exec_driver_sql(variant_sql, tuple(variant_values))
            variant_samples[label].append((time.perf_counter() - started) * 1000.0)

    variant_report = {}
    for label, (variant_sql, variant_values) in variants.items():
        result = _percentiles(variant_samples[label])
        result["prepared_plans"] = await _prepared_plan_state(variant_sessions[label])
        # The plan of the variant, so that the *shape* can be
        # compared and not only the duration.
        connection = await variant_sessions[label].connection()
        raw = await connection.exec_driver_sql(
            "EXPLAIN (GENERIC_PLAN, FORMAT JSON) " + variant_sql,
            tuple(variant_values),
        )
        plan = raw.scalar()
        if isinstance(plan, str):
            plan = json.loads(plan)
        else:
            plan = plan[0]
        result["plan"] = _plan_shape(plan)
        variant_report[label] = result
        print(f"  {label}:")
        print(f"      p50 {result['p50_ms']} ms   p95 {result['p95_ms']} ms   "
              f"min {result['min_ms']} ms   max {result['max_ms']} ms   "
              f"{_plan_state_line(result['prepared_plans'])}")
        for node in result["plan"]:
            print(f"      {'  ' * node['depth']}{node['node_type']}")
    for session in variant_sessions.values():
        await session.close()
    report["fence_variants"] = variant_report
    report["fence_variants_measurement"] = (
        "interleaved: one execution of each variant per round, "
        "one connection per variant"
    )
    print()

    # ---- 4. the controlled before/after comparison ----------------------
    #
    # Both forms are measured through the **same** application retrieval
    # layer -- the readiness aggregate, the decision of the rollout and
    # the retrieval helper the route then takes -- so that the two
    # numbers differ only in the declared type of the two vector
    # parameters.
    #
    # The executions are **interleaved** on **one** connection, in
    # **one** session, with the same data, the same statistics and the
    # same warm cache, so that the drift of the machine cannot be
    # mistaken for a difference between the forms.
    print("=== 4. the controlled before/after comparison, through the SAME "
          "retrieval layer ===")
    import app.api.v1.search as search_module
    import app.vector.exact as exact_module

    original_builder = exact_module.build_exact_rank_statement
    original_route_builder = search_module.build_exact_rank_statement

    # The builder dispatches on a switch, so that the two forms can be
    # interleaved on the same connection: each form has its own text,
    # and therefore its own prepared statement and its own plan cache
    # entry, but both live in the same session.
    current_form = {"which": "after"}

    def dispatching_builder(tenant_id, profile_id, query_vector, dimensions, k):
        if current_form["which"] == "before":
            return build_previous_rank_statement(
                tenant_id, profile_id, query_vector, dimensions, k
            )
        return original_builder(
            tenant_id, profile_id, query_vector, dimensions, k
        )

    exact_module.build_exact_rank_statement = dispatching_builder
    search_module.build_exact_rank_statement = dispatching_builder
    forms = ("after", "before")
    comparison = {
        "measured_layer": (
            "the database retrieval path of the application: the readiness "
            "aggregate, the decision of the rollout and the retrieval "
            "helper the route then takes (the same layer for both forms). "
            "NOT the endpoint: the embedding call, the validation before "
            "the database work, the HTTP/ASGI/authentication overhead and "
            "the response serialization are outside it, and the full "
            "endpoint latency is not measured."
        ),
        "connection_policy": (
            "one connection, one session, for both forms; the executions "
            "are interleaved (one execution of each form per round)"
        ),
        "warmup_executions": WARMUP_EXECUTIONS,
        "measured_executions": args.executions,
        "forms": {},
    }
    try:
        async with SessionLocal() as compare_session:
            await compare_session.execute(text("SET plan_cache_mode = auto"))

            # The warm-ups: at least 8 of each form, interleaved.  They
            # warm the page cache and push both prepared statements
            # past the custom-plan threshold.
            for _ in range(WARMUP_EXECUTIONS):
                for form in forms:
                    current_form["which"] = form
                    await _route_call(
                        compare_session, tenant, vector, profile, args.limit
                    )()

            before_counters = {
                form: await _retrieval_counters(compare_session, form)
                for form in forms
            }

            samples = {form: [] for form in forms}
            statement_counts = {form: [] for form in forms}
            for _ in range(args.executions):
                for form in forms:
                    current_form["which"] = form
                    counter = Counter(engine)
                    with counter:
                        started = time.perf_counter()
                        await _route_call(
                            compare_session, tenant, vector, profile, args.limit
                        )()
                        elapsed = (time.perf_counter() - started) * 1000.0
                    samples[form].append(elapsed)
                    statement_counts[form].append(counter.count)

            after_counters = {
                form: await _retrieval_counters(compare_session, form)
                for form in forms
            }
    finally:
        exact_module.build_exact_rank_statement = original_builder
        search_module.build_exact_rank_statement = original_route_builder

    for form in forms:
        statistics = _percentiles(samples[form])
        statistics["raw_samples_ms"] = [round(value, 3) for value in samples[form]]
        statistics["statements_per_execution"] = sorted(set(statement_counts[form]))
        statistics["plan_counters_before_measurement"] = before_counters[form]
        statistics["plan_counters_after_measurement"] = after_counters[form]
        statistics["plan_state"] = after_counters[form]["plan_state"]
        statistics["generic_plans_during_measurement"] = (
            after_counters[form]["generic_plans"] - before_counters[form]["generic_plans"]
        )
        statistics["custom_plans_during_measurement"] = (
            after_counters[form]["custom_plans"] - before_counters[form]["custom_plans"]
        )
        comparison["forms"][form] = statistics

    report["before_after_comparison"] = comparison
    for form in forms:
        statistics = comparison["forms"][form]
        print(f"  {form} the correction:")
        print(f"      p50 {statistics['p50_ms']} ms   p95 {statistics['p95_ms']} ms   "
              f"min {statistics['min_ms']} ms   max {statistics['max_ms']} ms   "
              f"samples {statistics['samples']}")
        print(f"      plan_state={statistics['plan_state']} "
              f"generic_plans={statistics['generic_plans_during_measurement']} "
              f"custom_plans={statistics['custom_plans_during_measurement']} "
              f"(during the measured executions)")
        print(f"      statements per execution: {statistics['statements_per_execution']}")
    after_p50 = comparison["forms"]["after"]["p50_ms"]
    before_p50 = comparison["forms"]["before"]["p50_ms"]
    print(f"      ratio (p50): {before_p50 / after_p50:.2f}")
    print()

    # ---- 5. a targeted mitigation --------------------------------------
    print("=== 5. a targeted mitigation: plan_cache_mode, scoped to the session ===")
    async with SessionLocal() as session:
        await session.execute(text("SET plan_cache_mode = auto"))
        baseline = await _measure_sql(session, sql, values, args.executions)
        print(f"  auto (the production default): p50 {baseline['p50_ms']} ms, "
              f"{_plan_state_line(baseline['prepared_plans'])}")

        # SET is scoped to the session: it does not survive it, and it
        # changes neither the server, nor the database, nor the pool.
        await session.execute(text("SET plan_cache_mode = force_custom_plan"))
        forced = await _measure_sql(session, sql, values, args.executions)
        print(f"  force_custom_plan: p50 {forced['p50_ms']} ms, "
              f"{_plan_state_line(forced['prepared_plans'])}")

        await session.execute(text("SET plan_cache_mode = force_generic_plan"))
        generic = await _measure_sql(session, sql, values, args.executions)
        print(f"  force_generic_plan: p50 {generic['p50_ms']} ms, "
              f"{_plan_state_line(generic['prepared_plans'])}")

        await session.execute(text("SET plan_cache_mode = auto"))
    report["mitigation"] = {
        "auto": baseline,
        "force_custom_plan": forced,
        "force_generic_plan": generic,
    }
    print()

    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as handle:  # noqa: ASYNC230
        json.dump(report, handle, indent=2, default=str)
    print(f"  the raw report was written to {out_path}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
