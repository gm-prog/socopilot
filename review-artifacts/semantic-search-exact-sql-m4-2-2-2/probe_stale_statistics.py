"""The stale statistics, reproduced through the **actual application path**.

``probe_plan_stats.py`` reproduces the anomaly with a hand-written
statement on a standalone connection.  This probe reproduces it the way
a user meets it: through the real route, on a real ``AsyncSession``
over ``postgresql+asyncpg``, with the real statement builder of
``app.vector.exact`` and the real helper of ``app.api.v1.search``.

What it shows
-------------
* the state of the planner's statistics of the table **before** the
  refresh (``pg_class.reltuples``) and **after** it;
* the plan the planner builds in each state, and what it estimates;
* the duration of the **complete route** in each state -- with a
  statement timeout, so that a plan that does not finish is reported as
  a timeout and not as a number;
* what the transition means for Stage A's backfill and for the
  operations.

Nothing here touches production: the probe runs against a disposable
database and it refreshes the statistics of that database only.

Usage::

    BENCH_DATABASE_URL=postgresql+asyncpg://... \
    BENCH_DATABASE_URL_SYNC=postgresql+psycopg2://... \
        python probe_stale_statistics.py --rows 120000 --timeout 180s
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, "/home/user/socopilot/backend")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from benchmark import (
    _percentiles,
    _prepared_plan_state,
    _reset,
    _route_call,
    seed,
)


def _previous_statement(tenant_id, profile_id, query_vector, dimensions, limit):
    """The statement as it was **before** the correction of 2026-12-09.

    The two vectors travelled as *text* parameters that the statement
    cast to ``vector``.  With the custom plan the cast is folded into a
    constant at planning time; with the generic plan it is evaluated
    once per row.  This builder reproduces that older statement
    exactly, so that the probe can show what the correction changed --
    the production code is not touched.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from pgvector.sqlalchemy import Vector
    from sqlalchemy import (
        Boolean,
        String,
        and_,
        bindparam,
        case,
        cast,
        func,
        literal,
        select,
    )

    zero_vector = "[" + ",".join(["0"] * dimensions) + "]"
    query_text = "[" + ",".join(repr(float(v)) for v in query_vector) + "]"
    distance = case(
        (bindparam("query_is_zero", value=False, type_=Boolean), literal(1.0)),
        (
            AlertEmbedding.embedding_v
            == cast(
                bindparam("zero_vector", value=zero_vector, type_=String), Vector()
            ),
            literal(1.0),
        ),
        else_=func.coalesce(
            AlertEmbedding.embedding_v.cosine_distance(
                cast(
                    bindparam("query_vector", value=query_text, type_=String),
                    Vector(),
                )
            ),
            literal(1.0),
        ),
    )
    inner = (
        select(
            AlertEmbedding.alert_id.label("alert_id"),
            NormalizedAlert.title.label("title"),
            distance.label("distance"),
        )
        .select_from(AlertEmbedding)
        .join(
            NormalizedAlert,
            and_(
                NormalizedAlert.id == AlertEmbedding.alert_id,
                NormalizedAlert.tenant_id == AlertEmbedding.tenant_id,
            ),
        )
        .where(
            AlertEmbedding.tenant_id
            == bindparam(
                "tenant_id", value=tenant_id, type_=AlertEmbedding.tenant_id.type
            ),
            AlertEmbedding.model_name
            == bindparam(
                "profile_id", value=profile_id, type_=AlertEmbedding.model_name.type
            ),
            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )
        .offset(0)
    ).subquery()
    return (
        select(
            inner.c.alert_id,
            inner.c.title,
            (literal(1.0) - inner.c.distance).label("score"),
        )
        .order_by(inner.c.distance, inner.c.alert_id)
        .limit(bindparam("limit", value=limit))
    )


async def _statistics(session) -> dict:
    """What the planner believes about the tables."""
    rows = (
        await session.execute(
            text(
                "SELECT relname, reltuples, relpages "
                "FROM pg_class "
                "WHERE relname IN ('alert_embeddings', 'normalized_alerts') "
                "ORDER BY relname"
            )
        )
    ).all()
    return {
        row.relname: {
            "reltuples": row.reltuples,
            "relpages": row.relpages,
        }
        for row in rows
    }


async def _plan(session, statement) -> dict:
    """The plan of the ranking statement, without running it."""
    from sqlalchemy.dialects.postgresql import asyncpg as asyncpg_dialect

    compiled = statement.compile(dialect=asyncpg_dialect.dialect())
    sql = "EXPLAIN (FORMAT JSON) " + str(compiled)
    connection = await session.connection()
    raw = await connection.exec_driver_sql(
        sql,
        tuple(
            _processed(compiled),
        ),
    )
    plan = raw.scalar()
    if isinstance(plan, str):
        plan = json.loads(plan)
    else:
        plan = plan[0]
    return plan


def _processed(compiled) -> list:
    """The values of the statement, through their bind processors."""
    values = []
    for name, value in compiled.params.items():
        type_ = compiled.binds[name].type
        processor = type_.bind_processor(
            __import__(
                "sqlalchemy.dialects.postgresql.asyncpg",
                fromlist=["dialect"],
            ).dialect()
        )
        values.append(processor(value) if processor is not None else value)
    return values


async def _run_route_previous(
    session, tenant, vector, profile, limit, timeout_ms, repeated: bool = False
):
    """The route with the statement of **before** the correction.

    The production code is not touched: the statement builder of the
    route is replaced for the duration of the measurement by the older
    one, so that the two can be compared in the very same session.
    """
    import app.api.v1.search as search_module
    import app.vector.exact as exact_module

    original = exact_module.build_exact_rank_statement
    original_route = search_module.build_exact_rank_statement

    def patched(tenant_id, profile_id, query_vector, dimensions, k):
        return _previous_statement(
            tenant_id, profile_id, query_vector, dimensions, k
        )

    exact_module.build_exact_rank_statement = patched
    search_module.build_exact_rank_statement = patched
    try:
        call = _route_call(session, tenant, vector, profile, limit)
        if repeated:
            return await _run_route_repeated(session, call, timeout_ms, 12)
        return await _run_route(session, call, timeout_ms)
    finally:
        exact_module.build_exact_rank_statement = original
        search_module.build_exact_rank_statement = original_route


async def _run_route(session, fn, timeout_ms: int) -> dict:
    """Run the route once and report what happened."""
    started = time.perf_counter()
    try:
        async with session.begin_nested():
            await session.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
            result = await fn()
        elapsed = (time.perf_counter() - started) * 1000.0
        return {
            "outcome": "completed",
            "elapsed_ms": round(elapsed, 3),
            "rows": len(result["shape"]["ids"]),
        }
    except Exception as error:  # noqa: BLE001  (the timeout is the result)
        elapsed = (time.perf_counter() - started) * 1000.0
        return {
            "outcome": "timed out" if "timeout" in str(error).lower() else "failed",
            "elapsed_ms": round(elapsed, 3),
            "error": f"{type(error).__name__}: {str(error).splitlines()[0]}",
        }


async def _run_route_repeated(session, fn, timeout_ms: int, executions: int) -> dict:
    """Run the route several times and report what happened.

    The repetitions are what a long-lived connection does: after five
    executions PostgreSQL switches the prepared statement to the
    generic plan, and the plan the application really uses is the one
    of the later executions.  A statement that does not finish is
    reported as a timeout -- with the timeout that was in force -- and
    never as a number.
    """
    outcomes = []
    for index in range(executions):
        outcome = await _run_route(session, fn, timeout_ms)
        outcome["execution"] = index + 1
        outcomes.append(outcome)
        if outcome["outcome"] != "completed":
            break
    return {
        "executions": outcomes,
        "plan_state": await _prepared_plan_state(session),
    }


def _plan_summary(plan: dict) -> dict:
    root = plan["Plan"]
    nodes = []

    def walk(node, depth=0):
        nodes.append(
            {
                "depth": depth,
                "node_type": node.get("Node Type"),
                "plan_rows": node.get("Plan Rows"),
                "total_cost": node.get("Total Cost"),
                "rows_removed_by_filter": node.get("Rows Removed by Filter"),
            }
        )
        for child in node.get("Plans", []):
            walk(child, depth + 1)

    walk(root)
    return {"total_cost": root.get("Total Cost"), "nodes": nodes}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=120_000)
    parser.add_argument("--timeout", default="180s")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--out", default="plans/stale-statistics-probe.json")
    args = parser.parse_args()

    from app.vector.exact import build_exact_rank_statement

    timeout_ms = int(str(args.timeout).rstrip("s")) * 1000

    url = os.environ["BENCH_DATABASE_URL"]
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    print(f"seeding {args.rows} rows into the disposable database ...", flush=True)
    await _reset(url)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")
    tenant = info["tenant_ids"][0]
    vector = info["query_vector"]
    profile = info["profile"]
    dimensions = info["dim"]
    print(f"tenant rows: {info['counts'][0]}, dimensions: {dimensions}")
    print()

    statement = build_exact_rank_statement(
        tenant, profile, vector, dimensions, args.limit
    )

    report = {
        "rows": args.rows,
        "tenant_rows": info["counts"][0],
        "dimensions": dimensions,
        "limit": args.limit,
        "statement_timeout": args.timeout,
        "phases": {},
    }

    # ---- before the refresh -------------------------------------------
    print("=== before ANALYZE ===", flush=True)
    async with SessionLocal() as session:
        statistics = await _statistics(session)
        plan = await _plan(session, statement)
        print(f"  the planner's statistics: {json.dumps(statistics)}")
        print(f"  the plan the planner builds: cost {plan['Plan']['Total Cost']}")
        for node in _plan_summary(plan)["nodes"]:
            print(f"      {'  ' * node['depth']}{node['node_type']} "
                  f"plan_rows={node['plan_rows']} cost={node['total_cost']}")
        before_route = await _run_route(
            session,
            _route_call(session, tenant, vector, profile, args.limit),
            timeout_ms,
        )
        print(f"  the complete route: {before_route}")
        previous_route = await _run_route_previous(
            session, tenant, vector, profile, args.limit, timeout_ms
        )
        print(f"  the complete route with the statement of before the "
              f"correction: {previous_route}")

        # The same, repeated -- this is the state a long-lived pooled
        # connection reaches: the generic plan.
        repeated = await _run_route_repeated(
            session,
            _route_call(session, tenant, vector, profile, args.limit),
            timeout_ms,
            12,
        )
        print(f"  the complete route, repeated: "
              f"{[o['outcome'] + ' ' + str(o['elapsed_ms']) + ' ms' for o in repeated['executions']]}")
        print(f"  the plan state: {repeated['plan_state']['plan_state']} "
              f"(generic {repeated['plan_state']['generic_plans']}, "
              f"custom {repeated['plan_state']['custom_plans']})")
        previous_repeated = await _run_route_previous(
            session,
            tenant,
            vector,
            profile,
            args.limit,
            timeout_ms,
            repeated=True,
        )
        print(f"  the complete route with the statement of before the "
              f"correction, repeated: {previous_repeated}")
        print()
    report["phases"]["before_analyze"] = {
        "statistics": statistics,
        "plan": _plan_summary(plan),
        "route": before_route,
        "route_with_previous_statement": previous_route,
        "route_repeated": repeated,
        "route_with_previous_statement_repeated": previous_repeated,
    }

    # ---- the refresh ---------------------------------------------------
    print("=== ANALYZE ===", flush=True)
    started = time.perf_counter()
    async with SessionLocal() as session:
        await session.execute(text("ANALYZE"))
    print(f"  the refresh took {time.perf_counter() - started:.2f} s")
    print()

    # ---- after the refresh --------------------------------------------
    print("=== after ANALYZE ===", flush=True)
    async with SessionLocal() as session:
        statistics = await _statistics(session)
        plan = await _plan(session, statement)
        print(f"  the planner's statistics: {json.dumps(statistics)}")
        print(f"  the plan the planner builds: cost {plan['Plan']['Total Cost']}")
        for node in _plan_summary(plan)["nodes"]:
            print(f"      {'  ' * node['depth']}{node['node_type']} "
                  f"plan_rows={node['plan_rows']} cost={node['total_cost']}")

        # The route is measured the way the benchmark measures it: with
        # warm-ups, on one connection, in the steady state.
        call = _route_call(session, tenant, vector, profile, args.limit)
        for _ in range(8):
            await call()
        samples = []
        for _ in range(30):
            started_at = time.perf_counter()
            await call()
            samples.append((time.perf_counter() - started_at) * 1000.0)
        after_route = {
            "outcome": "completed",
            "percentiles": _percentiles(samples),
            "prepared_plans": await _prepared_plan_state(session),
        }
        print(f"  the complete route: {_percentiles(samples)}")
        print(f"  the plan state: {after_route['prepared_plans']['plan_state']}")
        print()
    report["phases"]["after_analyze"] = {
        "statistics": statistics,
        "plan": _plan_summary(plan),
        "route": after_route,
    }

    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), args.out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as handle:  # noqa: ASYNC230
        json.dump(report, handle, indent=2, default=str)
    print(f"  the raw report was written to {out_path}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
