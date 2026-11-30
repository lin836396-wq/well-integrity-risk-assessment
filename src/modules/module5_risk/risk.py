"""Pure frequency-weighted risk, continuous Ns and candidate integer FN strategies."""
import math
from .contracts import RiskError, number
from .results import FNCurvePoint, ScenarioFatalities


def stable_sum(values) -> float:
    try: value=math.fsum(values)
    except OverflowError as exc:raise RiskError("numerical_error","sum","Risk summation overflow",stage="aggregate") from exc
    if not math.isfinite(value) or value<0:
        raise RiskError("numerical_error","sum","Risk summation must be finite and nonnegative",stage="aggregate")
    return value


def individual_risk(contributions: tuple[tuple[float,float], ...]) -> float:
    products=[]
    for frequency,pd in contributions:
        frequency,pd=number(frequency),number(pd)
        if frequency<0 or not 0<=pd<=1:raise RiskError("range_error","frequency_or_pd","Frequency/Pd outside range",stage="aggregate")
        products.append(frequency*pd)
    return stable_sum(products)


def expected_fatalities(populations_and_pd: tuple[tuple[float,float], ...]) -> float:
    return individual_risk(populations_and_pd)  # Same dot product, WITHOUT annual frequency.


def fn_integer(per_cell_expectations: tuple[float, ...], strategy: str) -> int:
    values=tuple(number(v) for v in per_cell_expectations)
    if any(v<0 for v in values):raise RiskError("range_error","expected_fatalities","Negative expectation",stage="aggregate")
    if strategy=="ceil_per_grid_candidate":return sum(math.ceil(v) for v in values)
    if strategy=="ceil_after_scenario_total_candidate":return math.ceil(stable_sum(values))
    raise RiskError("input_contract_error","fn_strategy","Unknown FN candidate strategy",stage="aggregate")


def build_fn(scenarios: tuple[ScenarioFatalities, ...], strategy: str) -> tuple[FNCurvePoint, ...]:
    rows=tuple(ScenarioFatalities.model_validate(s) for s in scenarios)
    if len({s.scenario_id for s in rows})!=len(rows):raise RiskError("duplicate_physical_event","scenario_id","Repeated FN scenario",stage="aggregate")
    if strategy not in ("ceil_per_grid_candidate","ceil_after_scenario_total_candidate"):
        raise RiskError("input_contract_error","fn_strategy","Unknown FN candidate strategy",stage="aggregate")
    if any(s.expected_fatalities is None or s.fn_integer_fatalities is None for s in rows):
        raise RiskError("population_incomplete","expected_fatalities","Cannot build a complete FN from unknown population expectations",stage="aggregate")
    for s in rows:
        parts=tuple(c.expected_fatalities for c in s.population_contributions)
        if any(v is None for v in parts) or s.fn_strategy!=strategy or s.fn_integer_fatalities!=fn_integer(parts,strategy) or not math.isclose(stable_sum(parts),s.expected_fatalities,rel_tol=1e-12,abs_tol=1e-12):
            raise RiskError("risk_balance_error","fn_integer_fatalities","FN must match continuous population ledger and selected candidate strategy",stage="aggregate")
    result=[]
    for n in sorted({s.fn_integer_fatalities for s in rows if s.fn_integer_fatalities>0}):
        included=sorted((s for s in rows if s.fn_integer_fatalities>=n),key=lambda s:s.scenario_id)
        result.append(FNCurvePoint(n_threshold=n,exceedance_frequency_a_inv=stable_sum(s.annual_frequency for s in included),included_scenario_ids=tuple(s.scenario_id for s in included),n_basis=strategy,judgement_status="NOT_JUDGED"))
    return tuple(result)
