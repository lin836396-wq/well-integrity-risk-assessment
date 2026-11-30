"""Independent time-discretization references from 03C V0.2 and task vectors."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal, localcontext
import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot
from modules.module3_dispersion.gaussian_puff.time_discretization import (
    TimeDiscretizationError, iter_output_times, iter_released_segments, mass_ledger_at,
    output_time_at, output_time_count, release_segment_count,
    released_segment_at, released_segment_count,
)

FIXTURE = Path(__file__).parents[1] / "contracts/data/gaussian_puff_doc_v02.json"


@pytest.fixture
def data():
    value = json.loads(FIXTURE.read_text(encoding="utf-8"))
    value.update(release_start_time_s=5, release_stop_time_s=12,
                 calculation_end_time_s=20, release_rate_kg_s=2,
                 puff_release_interval_s=3)
    # Old explicit 1200 s output lies outside the new 20 s run. Use 03C default.
    value.pop("output_times_s")
    return value


@pytest.fixture
def snapshot(data):
    return GaussianPuffInputSnapshot.model_validate(data)


@pytest.mark.parametrize("time,reference,total", [
    (5, [], 0),
    (6, [(0, 5, 6, 2, 5.5, 0.5, False)], 2),
    (9, [(0, 5, 8, 6, 6.5, 2.5, True), (1, 8, 9, 2, 8.5, 0.5, False)], 8),
    (12, [(0, 5, 8, 6, 6.5, 5.5, True), (1, 8, 11, 6, 9.5, 2.5, True), (2, 11, 12, 2, 11.5, 0.5, True)], 14),
    (20, [(0, 5, 8, 6, 6.5, 13.5, True), (1, 8, 11, 6, 9.5, 10.5, True), (2, 11, 12, 2, 11.5, 8.5, True)], 14),
])
def test_hardcoded_diagnostic(snapshot, time, reference, total):
    segments = list(iter_released_segments(snapshot, time))
    actual = [(s.segment_index, s.start_time_s, s.effective_end_time_s, s.mass_kg,
               s.representative_release_time_s, s.age_s, s.is_complete) for s in segments]
    assert actual == reference
    assert released_segment_count(snapshot, time) == len(reference)
    ledger = mass_ledger_at(snapshot, time)
    assert ledger.summed_mass_kg == ledger.expected_mass_kg == total
    assert ledger.absolute_error_kg == ledger.relative_error == 0
    assert ledger.closed


@pytest.mark.parametrize("time", [0, 1, 4.999, 5])
def test_no_release_before_or_at_start(snapshot, time):
    assert list(iter_released_segments(snapshot, time)) == []
    assert mass_ledger_at(snapshot, time).expected_mass_kg == 0
    with pytest.raises(TimeDiscretizationError):
        released_segment_at(snapshot, time, 0)


@pytest.mark.parametrize("time,count,complete", [(7.9999999, 1, False), (8, 1, True), (8.0000001, 2, False),
                                                (10.9999999, 2, False), (11, 2, True), (11.0000001, 3, False),
                                                (11.9999999, 3, False), (12, 3, True), (12.0000001, 3, True)])
def test_halfopen_release_boundaries(snapshot, time, count, complete):
    parts = list(iter_released_segments(snapshot, time))
    assert len(parts) == count
    assert parts[-1].is_complete is complete
    assert sum(not s.is_complete for s in parts) <= 1
    assert all(s.duration_s > 0 and s.mass_kg > 0 and s.age_s > 0 for s in parts)
    assert parts[-1].effective_end_time_s <= min(time, 12)


@pytest.mark.parametrize("step,expected", [(1, [2] * 7), (3, [6, 6, 2]), (7, [14]), (10, [14])])
def test_division_and_short_final_segment(data, step, expected):
    data["puff_release_interval_s"] = step
    assert release_segment_count(data) == len(expected)
    assert [s.mass_kg for s in iter_released_segments(data, 12)] == expected


def test_final_short_segment_never_padded(snapshot):
    last = released_segment_at(snapshot, 20, 2)
    assert last.start_time_s == 11
    assert last.scheduled_end_time_s == last.effective_end_time_s == 12
    assert last.duration_s == 1 and last.mass_kg == 2


def test_active_versions_are_not_accumulated(snapshot):
    early = list(iter_released_segments(snapshot, 6))
    later = list(iter_released_segments(snapshot, 7))
    assert len(early) == len(later) == 1
    assert early[0].segment_index == later[0].segment_index == 0
    assert early[0].mass_kg == 2 and later[0].mass_kg == 4
    assert list(iter_released_segments(snapshot, 6)) == early


def test_query_order_has_no_state(snapshot):
    times = [5, 6, 8, 9, 11, 12, 20]
    forward = {t: tuple(iter_released_segments(snapshot, t)) for t in times}
    for order in (times[::-1], [12, 5, 20, 9, 6, 11, 8, 9]):
        for time in order:
            assert tuple(iter_released_segments(snapshot, time)) == forward[time]


def test_stopped_segments_only_age(snapshot):
    at_stop = list(iter_released_segments(snapshot, 12))
    at_end = list(iter_released_segments(snapshot, 20))
    for before, after in zip(at_stop, at_end):
        assert before.mass_kg == after.mass_kg
        assert before.representative_release_time_s == after.representative_release_time_s
        assert after.age_s - before.age_s == 8
    assert len(at_stop) == len(at_end) == 3


@pytest.mark.parametrize("interval", [0.7, 2, 4, 4.5, 30])
def test_output_interval_does_not_repartition_release(data, snapshot, interval):
    data["output_interval_s"] = interval
    for time in (5, 6, 9, 12, 20):
        assert list(iter_released_segments(data, time)) == list(iter_released_segments(snapshot, time))


@pytest.mark.parametrize("interval,end,expected", [(4, 20, [0, 4, 8, 12, 16, 20]),
                                                  (4.5, 20, [0, 4.5, 9, 13.5, 18, 20]),
                                                  (30, 20, [0, 20]),
                                                  (3, 20, [0, 3, 6, 9, 12, 15, 18, 20])])
def test_default_output_axis_endpoints_events_and_no_duplicates(data, interval, end, expected):
    data.update(output_interval_s=interval, calculation_end_time_s=end)
    actual = list(iter_output_times(data))
    assert actual == expected
    assert output_time_count(data) == len(expected)
    assert actual[0] == 0 and actual[-1] == end
    assert len(set(actual)) == len(actual)
    assert 5 not in actual  # No automatic start event insertion.
    if interval == 4.5:
        assert 12 not in actual  # No automatic stop event insertion either.


def test_explicit_times_override_default_with_no_auto_events_or_endpoints(data):
    data["output_times_s"] = [1, 6, 14]
    assert list(iter_output_times(data)) == [1, 6, 14]
    assert output_time_count(data) == 3
    assert output_time_at(data, 2) == 14


def test_single_explicit_time_allowed(data):
    data["output_times_s"] = [5]
    assert list(iter_output_times(data)) == [5]


@pytest.mark.parametrize("times", [[], [1, 1], [2, 1], [0, 21], [-1, 2]])
def test_explicit_invalid_times_not_silently_sorted_or_deduplicated(data, times):
    data["output_times_s"] = times
    with pytest.raises(ValidationError):
        iter_output_times(data)


def test_decimal_boundary_not_binary_floor(data):
    data.update(release_start_time_s=0, release_stop_time_s=0.3, calculation_end_time_s=0.3,
                output_interval_s=0.1, puff_release_interval_s=0.1)
    assert output_time_count(data) == 4
    assert list(iter_output_times(data)) == [0, 0.1, 0.2, 0.3]
    assert release_segment_count(data) == 3
    assert released_segment_count(data, 0.2) == 2
    segments = list(iter_released_segments(data, 0.3))
    assert [s.start_time_s for s in segments] == [0, 0.1, 0.2]
    assert [s.effective_end_time_s for s in segments] == [0.1, 0.2, 0.3]
    assert [s.mass_kg for s in segments] == [0.2, 0.2, 0.2]
    assert [s.representative_release_time_s for s in segments] == [0.05, 0.15, 0.25]
    assert [s.age_s for s in segments] == [0.25, 0.15, 0.05]
    assert mass_ledger_at(data, 0.3).closed


def test_nonzero_decimal_anchor(data):
    data.update(release_start_time_s=0.1, release_stop_time_s=0.4, calculation_end_time_s=1,
                puff_release_interval_s=0.1)
    segments = list(iter_released_segments(data, 0.4))
    assert [s.start_time_s for s in segments] == [0.1, 0.2, 0.3]
    assert [s.effective_end_time_s for s in segments] == [0.2, 0.3, 0.4]
    assert all(s.duration_s == 0.1 for s in segments)


def test_time_nodes_use_index_not_float_accumulation(data):
    data.update(output_interval_s=0.1, calculation_end_time_s=100)
    assert output_time_count(data) == 1001
    assert output_time_at(data, 999) == 99.9
    assert output_time_at(data, 1000) == 100


def test_decimal_context_does_not_change_results(data):
    data.update(release_start_time_s=0.123456789, release_stop_time_s=0.423456789,
                puff_release_interval_s=0.1)
    with localcontext() as context:
        context.prec = 3
        result = list(iter_released_segments(data, 0.423456789))
    assert [s.start_time_s for s in result] == [0.123456789, 0.223456789, 0.323456789]
    assert all(s.duration_s == 0.1 for s in result)


@pytest.mark.parametrize("start,stop,step,rate", [(0, 1, 0.03, 0.1), (0.7, 2.9, 0.4, 2.3), (5, 12, 3, 2), (0.01, 0.91, 0.1, 7.3)])
def test_independent_decimal_mass_and_time_invariants(data, start, stop, step, rate):
    data.update(release_start_time_s=start, release_stop_time_s=stop,
                puff_release_interval_s=step, release_rate_kg_s=rate)
    for time in (start, (start + stop) / 2, stop, 20):
        segments = list(iter_released_segments(data, time))
        with localcontext() as context:
            context.prec = 60
            s, e, t, q = map(lambda v: Decimal(str(v)), (start, stop, time, rate))
            expected = float(q * max(Decimal(0), min(t, e) - s))
        ledger = mass_ledger_at(data, time)
        assert ledger.expected_mass_kg == expected
        assert math.fsum(p.mass_kg for p in segments) == ledger.summed_mass_kg
        assert ledger.absolute_error_kg <= ledger.roundoff_bound_kg
        assert [p.segment_index for p in segments] == list(range(len(segments)))
        if segments:
            assert segments[0].start_time_s == start
            assert segments[-1].effective_end_time_s == min(time, stop)
        for left, right in zip(segments, segments[1:]):
            assert left.effective_end_time_s == right.start_time_s
        assert all(p.start_time_s < p.representative_release_time_s < p.effective_end_time_s <= time for p in segments)
        assert sum(not p.is_complete for p in segments) <= 1


@pytest.mark.parametrize("bad", [True, False, "6", None, [], (), {}, set(), np.bool_(True), np.float64(6), math.nan, math.inf, -math.inf, -1, 21])
@pytest.mark.parametrize("entry", [released_segment_count, iter_released_segments, mass_ledger_at])
def test_query_validation_at_call_time(snapshot, bad, entry):
    with pytest.raises(TimeDiscretizationError):
        entry(snapshot, bad)


@pytest.mark.parametrize("bad", [True, "0", 0.0, None, -1, 3])
def test_segment_index_strictness(snapshot, bad):
    with pytest.raises(TimeDiscretizationError):
        released_segment_at(snapshot, 20, bad)


@pytest.mark.parametrize("bad", [True, "0", 0.0, None, -1, 2])
def test_time_index_strictness(snapshot, bad):
    with pytest.raises(TimeDiscretizationError):
        output_time_at(snapshot, bad)


@pytest.mark.parametrize("field,value", [("release_start_time_s", "5"), ("release_stop_time_s", 4), ("release_rate_kg_s", math.inf), ("output_interval_s", 0), ("puff_release_interval_s", True), ("confirmed_warning_codes", [])])
@pytest.mark.parametrize("entry", [output_time_count, iter_output_times, release_segment_count])
def test_all_snapshot_entries_revalidate(data, field, value, entry):
    data[field] = value
    with pytest.raises(ValidationError):
        entry(data)


@pytest.mark.parametrize("entry", [lambda s: output_time_at(s, 0), lambda s: iter_output_times(s),
                                  lambda s: released_segment_at(s, 9, 0), lambda s: iter_released_segments(s, 9),
                                  lambda s: released_segment_count(s, 9), lambda s: mass_ledger_at(s, 9)])
def test_tampered_snapshot_revalidated(snapshot, entry):
    object.__setattr__(snapshot, "release_rate_kg_s", True)
    with pytest.raises(ValidationError):
        entry(snapshot)


def test_lazy_iterator_owns_revalidated_state(snapshot):
    values = iter_released_segments(snapshot, 9)
    object.__setattr__(snapshot, "release_rate_kg_s", 500)
    assert [v.mass_kg for v in values] == [6, 2]


def test_large_count_does_not_allocate_all_nodes(data):
    data.update(calculation_end_time_s=1_000_000, output_interval_s=0.001,
                release_stop_time_s=1_000_000, puff_release_interval_s=0.001)
    assert output_time_count(data) == 1_000_000_001
    assert release_segment_count(data) == 999_995_000
    assert list(itertools.islice(iter_output_times(data), 3)) == [0, 0.001, 0.002]
    assert len(list(itertools.islice(iter_released_segments(data, 1_000_000), 2))) == 2


def test_unrepresentable_output_neighbours_fail_without_allocation(data):
    data.update(calculation_end_time_s=1e16 + 4, output_interval_s=1)
    with pytest.raises(TimeDiscretizationError) as error:
        output_time_at(data, 10_000_000_000_000_000)
    assert error.value.issues[0].code == "time_axis_error"


def test_unrepresentable_midpoint_not_repaired(data):
    data.update(release_start_time_s=1e16, release_stop_time_s=1e16 + 2,
                calculation_end_time_s=1e16 + 4, puff_release_interval_s=2)
    with pytest.raises(TimeDiscretizationError) as error:
        released_segment_at(data, 1e16 + 2, 0)
    assert error.value.issues[0].code == "puff_age_error"


def test_unrepresentable_small_time_increment_not_repaired(data):
    data["puff_release_interval_s"] = 1e-18
    with pytest.raises(TimeDiscretizationError):
        released_segment_at(data, 6, 0)


def test_positive_age_at_small_but_resolvable_time(snapshot):
    time = 5 + 1e-10
    segment = released_segment_at(snapshot, time, 0)
    assert segment.age_s > 0
    assert segment.start_time_s < segment.representative_release_time_s < segment.effective_end_time_s


@pytest.mark.parametrize("time", [math.nextafter(5.0, math.inf), math.nextafter(8.0, math.inf)])
def test_one_ulp_active_interval_fails_instead_of_epsilon(snapshot, time):
    with pytest.raises(TimeDiscretizationError):
        list(iter_released_segments(snapshot, time))


def test_finite_inputs_mass_overflow_blocked_before_yield(data):
    data["release_rate_kg_s"] = 1e308
    with pytest.raises(TimeDiscretizationError) as error:
        iter_released_segments(data, 12)
    assert error.value.issues[0].code == "mass_balance_error"


def test_positive_mass_underflow_blocked(data):
    data.update(release_start_time_s=0, release_stop_time_s=0.1,
                puff_release_interval_s=0.1, release_rate_kg_s=5e-324)
    with pytest.raises(TimeDiscretizationError):
        mass_ledger_at(data, 0.1)


def test_large_finite_times_do_not_overflow_midpoint_addition(data):
    data.update(release_start_time_s=1e308, release_stop_time_s=1.4e308,
                calculation_end_time_s=1.6e308, puff_release_interval_s=4e307,
                release_rate_kg_s=1e-308)
    part = released_segment_at(data, 1.4e308, 0)
    assert part.representative_release_time_s == 1.2e308
    assert part.age_s == 2e307
    assert part.mass_kg == 0.4


def test_integer_query_not_silently_rounded(data):
    data["calculation_end_time_s"] = 1e16 + 4
    with pytest.raises(TimeDiscretizationError):
        mass_ledger_at(data, 10_000_000_000_000_001)


@pytest.mark.parametrize("field", ["calculation_end_time_s", "output_interval_s", "puff_release_interval_s"])
def test_raw_integer_time_snapshot_not_silently_rounded(data, field):
    data[field] = 10_000_000_000_000_001
    with pytest.raises(TimeDiscretizationError):
        output_time_count(data)


def test_raw_integer_explicit_time_not_silently_rounded(data):
    data["calculation_end_time_s"] = 1e16 + 4
    data["output_times_s"] = [0, 10_000_000_000_000_001]
    with pytest.raises(TimeDiscretizationError):
        output_time_count(data)


def test_ledger_and_segments_are_immutable(snapshot):
    segment = released_segment_at(snapshot, 9, 0)
    ledger = mass_ledger_at(snapshot, 9)
    with pytest.raises(FrozenInstanceError):
        segment.mass_kg = 999
    with pytest.raises(FrozenInstanceError):
        ledger.summed_mass_kg = 999


def test_mass_check_detects_arithmetic_fault_without_adjustment(snapshot, monkeypatch):
    # Inject a wrong aggregation to prove the ledger fails rather than normalizes.
    import modules.module3_dispersion.gaussian_puff.time_discretization as module
    true_fsum = math.fsum
    def wrong_sum(values):
        result = true_fsum(values)
        return result + 1 if result == 8 else result
    monkeypatch.setattr(module.math, "fsum", wrong_sum)
    with pytest.raises(TimeDiscretizationError) as error:
        mass_ledger_at(snapshot, 9)
    assert error.value.issues[0].code == "mass_balance_error"
