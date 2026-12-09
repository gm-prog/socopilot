"""Unit tests for the measurement statistics of the Stage B benchmark.

The benchmark publishes percentiles, and a percentile that is computed
with the wrong index is worse than no percentile at all: the first
version of this harness used

    ordered[max(0, int(len(ordered) * 0.95) - 1)]

which, with two measured samples, published the **minimum** as the
"95th percentile" -- a number *below* the median.  The results that
were produced with it contain such impossible rows.

These tests pin the corrected behaviour:

* the percentile is the linear-interpolation (inclusive) percentile, and
  it is checked against values that can be computed by hand;
* the published p95 is never below the published p50, for any sample
  set;
* a percentile is only published when there are enough samples, and the
  refusal says why.

Run them with::

    pytest review-artifacts/semantic-search-exact-sql-m4-2-2-2/test_benchmark.py
"""

from __future__ import annotations

import importlib.util
import itertools
import math
import random
from pathlib import Path

import pytest

BENCHMARK_PATH = Path(__file__).resolve().parent / "benchmark.py"


def _load_benchmark():
    """Import ``benchmark.py`` without importing the application."""
    spec = importlib.util.spec_from_file_location("stage_b_benchmark", BENCHMARK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


benchmark = _load_benchmark()

_percentile = benchmark._percentile
_percentiles = benchmark._percentiles
MIN_SAMPLES = benchmark.MIN_SAMPLES_FOR_PERCENTILE


# ---------------------------------------------------------------------------
# the percentile itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("samples", "quantile", "expected"),
    [
        # One sample: the sample itself, whatever the quantile.
        ([7.0], 0.0, 7.0),
        ([7.0], 0.5, 7.0),
        ([7.0], 0.95, 7.0),
        ([7.0], 1.0, 7.0),
        # Two samples: the median is the mean of the two, the 95th
        # percentile is 95 % of the way from the first to the second.
        ([1.0, 2.0], 0.0, 1.0),
        ([1.0, 2.0], 0.5, 1.5),
        ([1.0, 2.0], 0.95, 1.95),
        ([1.0, 2.0], 1.0, 2.0),
        # Five samples: the median is the third, the 95th percentile is
        # 80 % of the way from the fourth to the fifth.
        ([1.0, 2.0, 3.0, 4.0, 5.0], 0.5, 3.0),
        ([1.0, 2.0, 3.0, 4.0, 5.0], 0.95, 4.8),
        # Twenty samples: the median is the mean of the 10th and the
        # 11th, the 95th percentile is 95 % of the way from the 19th to
        # the 20th.
        ([float(i) for i in range(1, 21)], 0.5, 10.5),
        ([float(i) for i in range(1, 21)], 0.95, 19.05),
        # Forty samples.
        ([float(i) for i in range(1, 41)], 0.5, 20.5),
        ([float(i) for i in range(1, 41)], 0.95, 38.05),
    ],
)
def test_the_percentile_is_the_linear_interpolation_of_the_ranks(samples, quantile, expected):
    assert _percentile(sorted(samples), quantile) == pytest.approx(expected)


def test_the_percentile_agrees_with_the_reference_implementation():
    """The result has to be the one NumPy/Excel call "inclusive"."""
    rng = random.Random(20261209)
    for size in (2, 5, 20, 40):
        samples = [rng.uniform(0.0, 1000.0) for _ in range(size)]
        ordered = sorted(samples)
        for quantile in (0.0, 0.5, 0.95, 1.0):
            position = (size - 1) * quantile
            lower = math.floor(position)
            upper = math.ceil(position)
            if lower == upper:
                expected = ordered[lower]
            else:
                expected = ordered[lower] + (ordered[upper] - ordered[lower]) * (
                    position - lower
                )
            assert _percentile(ordered, quantile) == pytest.approx(expected)


def test_the_percentile_refuses_an_empty_sample_set():
    with pytest.raises(ValueError):
        _percentile([], 0.5)


def test_the_percentile_refuses_a_quantile_outside_the_unit_interval():
    with pytest.raises(ValueError):
        _percentile([1.0, 2.0], -0.01)
    with pytest.raises(ValueError):
        _percentile([1.0, 2.0], 1.01)


# ---------------------------------------------------------------------------
# the reported statistics
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [2, 5, 20, 40])
def test_the_reported_statistics_of_a_known_sample_set(size):
    samples = [float(i) for i in range(1, size + 1)]
    reported = _percentiles(samples)

    assert reported["samples"] == size
    assert reported["min_ms"] == pytest.approx(1.0)
    assert reported["max_ms"] == pytest.approx(float(size))
    assert reported["p50_ms"] == pytest.approx(_percentile(sorted(samples), 0.5))

    if size >= MIN_SAMPLES:
        assert reported["p95_ms"] == pytest.approx(_percentile(sorted(samples), 0.95))
        assert "percentile_note" not in reported
    else:
        assert reported["p95_ms"] is None
        assert "percentile_note" in reported
        assert str(size) in reported["percentile_note"]


def test_the_reported_p95_is_never_below_the_reported_p50():
    """The regression that started this correction.

    The old implementation selected the minimum with two samples, so the
    published "95th percentile" was *below* the median.  That must not
    be possible any more, for any sample set.
    """
    rng = random.Random(4711)
    for size in range(1, 60):
        for _ in range(50):
            samples = [rng.uniform(0.0, 100.0) for _ in range(size)]
            reported = _percentiles(samples)
            assert reported["p50_ms"] >= reported["min_ms"]
            assert reported["p50_ms"] <= reported["max_ms"]
            if reported["p95_ms"] is not None:
                assert reported["p95_ms"] >= reported["p50_ms"], (
                    f"p95 below p50 for {size} samples: {reported}"
                )


def test_the_percentile_is_monotone_in_the_quantile():
    """A percentile that is not monotone is not a percentile.

    For every sample set the value of the quantile must never decrease
    when the quantile increases, and in particular
    ``p50 <= p95 <= p100``.  The method of the harness (the inclusive
    linear interpolation) has that property by construction.
    """
    rng = random.Random(20261209)
    for size in (1, 2, 5, 20, 40):
        ordered = sorted(rng.uniform(0.0, 1000.0) for _ in range(size))
        values = [_percentile(ordered, q / 100.0) for q in range(101)]
        for lower, upper in itertools.pairwise(values):
            assert upper >= lower, (size, lower, upper)
        assert values[0] == pytest.approx(ordered[0])
        assert values[-1] == pytest.approx(ordered[-1])


def test_the_old_index_formula_would_have_published_an_impossible_number():
    """The old formula is shown to be wrong, so the fix is pinned."""
    samples = [10.0, 20.0]
    ordered = sorted(samples)

    old_p95 = ordered[max(0, int(len(ordered) * 0.95) - 1)]
    assert old_p95 == 10.0
    assert old_p95 < _percentile(ordered, 0.5)

    reported = _percentiles(samples)
    assert reported["p50_ms"] == pytest.approx(15.0)
    # The percentile itself is correct; it is only withheld because the
    # sample set is too small to publish one.
    assert reported["p95_ms"] is None
    assert _percentile(ordered, 0.95) == pytest.approx(19.5)


def test_the_sample_size_of_a_percentile_is_enforced_at_the_boundary():
    below = _percentiles([1.0] * (MIN_SAMPLES - 1))
    assert below["p95_ms"] is None
    assert "percentile_note" in below

    at = _percentiles([1.0] * MIN_SAMPLES)
    assert at["p95_ms"] == pytest.approx(1.0)
    assert "percentile_note" not in at


def test_the_statistics_need_at_least_one_sample():
    with pytest.raises(ValueError):
        _percentiles([])


def test_the_median_of_an_even_sample_set_is_the_mean_of_the_two_middle_ones():
    reported = _percentiles([1.0, 2.0, 3.0, 4.0])
    assert reported["p50_ms"] == pytest.approx(2.5)
    assert reported["p95_ms"] is None


def test_the_statistics_do_not_depend_on_the_order_of_the_samples():
    rng = random.Random(99)
    samples = [rng.uniform(0.0, 10.0) for _ in range(40)]
    shuffled = list(samples)
    rng.shuffle(shuffled)
    assert _percentiles(samples) == _percentiles(shuffled)
