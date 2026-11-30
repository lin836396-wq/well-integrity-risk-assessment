"""03C V0.2 §§4.2, 5, 9: deterministic time axis and continuous-release ledger.

Every public calculation entry revalidates the complete V19 snapshot. Decimal
input semantics are represented by exact rational arithmetic (Fraction(str(v)))
so indexing never accumulates float steps or depends on Decimal's context.
Outputs are checked float64 values. No epsilon, puff caching, concentration
calculation, full time-by-puff array, or empirical resource limit is used.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Iterator

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot
from contracts.gaussian_puff_validation import ValidationIssue


class TimeDiscretizationError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.issues = (ValidationIssue(
            code=code, field=field, message=message, severity="error",
            suggested_action="核对时间、泄漏率及双精度可表示性；不得通过epsilon或修改真实输入掩盖问题。",
        ),)
        super().__init__(f"{code}: {field}: {message}")


def _fail(code: str, field: str, message: str):
    raise TimeDiscretizationError(code, field, message)


def _checked_snapshot(snapshot: Any) -> GaussianPuffInputSnapshot:
    # Public V19 API: revalidates dicts as well as potentially tampered instances.
    checked = GaussianPuffInputSnapshot.model_validate(snapshot)
    if type(snapshot) is dict:
        for field in ("release_start_time_s", "release_stop_time_s", "calculation_end_time_s",
                      "puff_release_interval_s", "output_interval_s"):
            original = snapshot.get(field)
            if type(original) is int and original != getattr(checked, field):
                _fail("time_axis_error", field, "整数时间转换为双精度后丢失数值信息")
        explicit = snapshot.get("output_times_s")
        if type(explicit) in (tuple, list):
            for original, normalized in zip(explicit, checked.output_times_s):
                if type(original) is int and original != normalized:
                    _fail("time_axis_error", "output_times_s", "整数输出时刻转换为双精度后丢失数值信息")
    return checked


def _exact(value: float) -> Fraction:
    return Fraction(str(value))


def _float(value: Fraction, field: str, code: str, *, positive: bool = False) -> float:
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        _fail(code, field, f"派生值不能表示为有限双精度数：{exc}")
    if not math.isfinite(result) or (positive and result <= 0):
        _fail(code, field, "派生值非有限，或正数在转换时变为零")
    return result


def _index(value: Any, count: int) -> int:
    if type(value) is not int or not 0 <= value < count:
        _fail("input_error", "index", f"索引必须为原生整数，且在[0,{count})内")
    return value


def _ceil(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def _query(snapshot: GaussianPuffInputSnapshot, value: Any) -> Fraction:
    if type(value) not in (int, float):
        _fail("input_error", "query_time_s", "查询时刻必须为原生有限实数")
    try:
        floating = float(value)
    except (ValueError, OverflowError):
        _fail("input_error", "query_time_s", "查询时刻不能表示为有限实数")
    if not math.isfinite(floating):
        _fail("input_error", "query_time_s", "查询时刻必须有限")
    if type(value) is int and value != floating:
        _fail("time_axis_error", "query_time_s", "整数查询时间转换为双精度后丢失数值信息")
    result = _exact(floating)
    if not 0 <= result <= _exact(snapshot.calculation_end_time_s):
        _fail("time_axis_error", "query_time_s", "查询只允许在本次运行[0,calculation_end_time_s]内")
    return result


@dataclass(frozen=True, slots=True)
class _OutputPlan:
    end: Fraction
    step: Fraction
    explicit: tuple[Fraction, ...] | None
    count: int
    regular_last_index: int

    def exact_at(self, index: int) -> Fraction:
        if self.explicit is not None:
            return self.explicit[index]
        if index > self.regular_last_index:
            return self.end
        return index * self.step

    def at(self, index: int) -> float:
        _index(index, self.count)
        result = _float(self.exact_at(index), "output_times_s", "time_axis_error")
        # Check both neighbours even for random-access sampling; no whole array.
        if index and result <= _float(self.exact_at(index - 1), "output_times_s", "time_axis_error"):
            _fail("time_axis_error", "output_times_s", "双精度不能保持输出时间严格递增")
        if index + 1 < self.count and result >= _float(self.exact_at(index + 1), "output_times_s", "time_axis_error"):
            _fail("time_axis_error", "output_times_s", "双精度不能保持输出时间严格递增")
        return result


def _output_plan(snapshot: GaussianPuffInputSnapshot) -> _OutputPlan:
    end, step = _exact(snapshot.calculation_end_time_s), _exact(snapshot.output_interval_s)
    if snapshot.output_times_s is not None:
        explicit = tuple(_exact(t) for t in snapshot.output_times_s)
        return _OutputPlan(end, step, explicit, len(explicit), -1)
    last_index = end // step
    count = last_index + 1 + int(last_index * step < end)
    return _OutputPlan(end, step, None, count, last_index)


def output_time_count(snapshot: Any) -> int:
    """Count only; explicit times win, otherwise include 0 and the exact end."""
    return _output_plan(_checked_snapshot(snapshot)).count


def output_time_at(snapshot: Any, index: int) -> float:
    return _output_plan(_checked_snapshot(snapshot)).at(index)


def iter_output_times(snapshot: Any) -> Iterator[float]:
    """Validate now, then yield by index. No automatic release-event insertion."""
    plan = _output_plan(_checked_snapshot(snapshot))
    return (plan.at(index) for index in range(plan.count))


@dataclass(frozen=True, slots=True)
class ReleasedSegment:
    """One source-anchored segment as it exists at a particular query time.

    Identity is segment_index, never (index, query_time). Intervals are [a,b).
    The effective end is a measure boundary, not a new release at that instant.
    """
    segment_index: int
    start_time_s: float
    scheduled_end_time_s: float
    effective_end_time_s: float
    duration_s: float
    mass_kg: float
    representative_release_time_s: float
    age_s: float
    is_complete: bool


@dataclass(frozen=True, slots=True)
class MassLedger:
    query_time_s: float
    segment_count: int
    summed_mass_kg: float
    expected_mass_kg: float
    absolute_error_kg: float
    relative_error: float
    roundoff_bound_kg: float

    @property
    def closed(self) -> bool:
        return self.absolute_error_kg <= self.roundoff_bound_kg


@dataclass(frozen=True, slots=True)
class _ReleasePlan:
    start: Fraction
    stop: Fraction
    step: Fraction
    rate: Fraction
    total_count: int

    def count_at(self, time: Fraction) -> int:
        elapsed = max(Fraction(0), min(time, self.stop) - self.start)
        return _ceil(elapsed / self.step)

    def expected_mass(self, time: Fraction) -> Fraction:
        return self.rate * max(Fraction(0), min(time, self.stop) - self.start)

    def at(self, time: Fraction, index: int) -> ReleasedSegment:
        _index(index, self.count_at(time))
        a = self.start + index * self.step
        b = min(self.start + (index + 1) * self.step, self.stop)
        e = min(b, time, self.stop)
        duration = e - a
        if duration <= 0:
            _fail("calculation_error", "duration_s", "不允许创建零或负持续时间释放段")
        center = (a + e) / 2
        age = time - center
        start = _float(a, "start_time_s", "calculation_error")
        end = _float(e, "effective_end_time_s", "calculation_error")
        scheduled_end = _float(b, "scheduled_end_time_s", "calculation_error")
        representative = _float(center, "representative_release_time_s", "puff_age_error")
        duration_float = _float(duration, "duration_s", "calculation_error", positive=True)
        age_float = _float(age, "age_s", "puff_age_error", positive=True)
        if not start < end <= scheduled_end:
            _fail("calculation_error", "effective_end_time_s", "双精度不能保持有效释放段端点顺序")
        if not start < representative < end:
            _fail("puff_age_error", "representative_release_time_s", "双精度不能表示严格位于有效段内部的时间质心")
        query_float = _float(time, "query_time_s", "puff_age_error")
        if not query_float > representative:
            _fail("puff_age_error", "age_s", "查询时刻与质心之间的正年龄无法保持")
        return ReleasedSegment(
            segment_index=index, start_time_s=start, scheduled_end_time_s=scheduled_end,
            effective_end_time_s=end, duration_s=duration_float,
            mass_kg=_float(self.rate * duration, "mass_kg", "mass_balance_error", positive=True),
            representative_release_time_s=representative, age_s=age_float,
            is_complete=e == b,
        )


def _release_plan(snapshot: GaussianPuffInputSnapshot) -> _ReleasePlan:
    start, stop = _exact(snapshot.release_start_time_s), _exact(snapshot.release_stop_time_s)
    step = _exact(snapshot.puff_release_interval_s)
    return _ReleasePlan(start, stop, step, _exact(snapshot.release_rate_kg_s), _ceil((stop - start) / step))


def _prepared_query(snapshot: Any, query_time_s: Any):
    checked = _checked_snapshot(snapshot)
    time = _query(checked, query_time_s)
    plan = _release_plan(checked)
    expected = plan.expected_mass(time)
    # Fail before yielding partial results if total released mass is not finite.
    _float(expected, "expected_mass_kg", "mass_balance_error", positive=expected > 0)
    return plan, time


def release_segment_count(snapshot: Any) -> int:
    """Total source-anchored base segments. Counting never allocates segments."""
    return _release_plan(_checked_snapshot(snapshot)).total_count


def released_segment_count(snapshot: Any, query_time_s: Any) -> int:
    plan, time = _prepared_query(snapshot, query_time_s)
    return plan.count_at(time)


def released_segment_at(snapshot: Any, query_time_s: Any, index: int) -> ReleasedSegment:
    plan, time = _prepared_query(snapshot, query_time_s)
    return plan.at(time, index)


def iter_released_segments(snapshot: Any, query_time_s: Any) -> Iterator[ReleasedSegment]:
    """A fresh stateless view, including at most one active partial segment."""
    plan, time = _prepared_query(snapshot, query_time_s)
    count = plan.count_at(time)
    return (plan.at(time, index) for index in range(count))


def mass_ledger_at(snapshot: Any, query_time_s: Any) -> MassLedger:
    """Streaming numerical mass accounting; not concentration-field conservation.

    The check uses a floating-roundoff bound, not a physical tolerance: sum of
    half-ULPs of each rounded segment mass, one ULP for fsum, and half an ULP for
    the separately rounded expected mass. Exact fractions retain subnormal ULPs.
    No mass is renormalized or corrected to force closure.
    """
    plan, time = _prepared_query(snapshot, query_time_s)
    count = plan.count_at(time)
    expected_exact = plan.expected_mass(time)
    expected = _float(expected_exact, "expected_mass_kg", "mass_balance_error", positive=count > 0)
    roundoff = Fraction(0)
    previous_end = plan.start
    visited = 0

    def masses():
        nonlocal roundoff, previous_end, visited
        for index in range(count):
            segment = plan.at(time, index)
            a = plan.start + index * plan.step
            e = min(plan.start + (index + 1) * plan.step, plan.stop, time)
            if a != previous_end or e <= a:
                _fail("calculation_error", "segments", "释放段存在重叠、遗漏或无效端点")
            previous_end = e
            visited += 1
            roundoff += Fraction.from_float(math.ulp(segment.mass_kg)) / 2
            yield segment.mass_kg

    try:
        actual = math.fsum(masses())
    except OverflowError:
        _fail("mass_balance_error", "summed_mass_kg", "求和产生非有限质量")
    if visited != count or (count and previous_end != min(time, plan.stop)):
        _fail("calculation_error", "segments", "已释放段计数或末端不一致")
    if not math.isfinite(actual) or actual < 0:
        _fail("mass_balance_error", "summed_mass_kg", "累计质量必须有限且非负")
    if count:
        roundoff += Fraction.from_float(math.ulp(actual)) + Fraction.from_float(math.ulp(expected)) / 2
    difference = abs(Fraction.from_float(actual) - Fraction.from_float(expected))
    if difference > roundoff:
        _fail("mass_balance_error", "summed_mass_kg", "累计质量误差超过双精度舍入误差界")
    return MassLedger(
        query_time_s=float(time), segment_count=count, summed_mass_kg=actual,
        expected_mass_kg=expected, absolute_error_kg=float(difference),
        relative_error=float(difference / Fraction.from_float(expected)) if expected else 0.0,
        roundoff_bound_kg=_float(roundoff, "roundoff_bound_kg", "mass_balance_error"),
    )
