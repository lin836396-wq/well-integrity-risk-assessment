"""External approved controls only; no GB 36894 points or categories invented."""
import math
from .contracts import RiskCriteriaConfig, number


def judge_individual_risk(value: float | None, category: str | None, config: RiskCriteriaConfig | None, *, quality_status: str) -> str:
    if value is not None and number(value)<0:raise ValueError("Risk must be nonnegative")
    if config is not None:config=RiskCriteriaConfig.model_validate(config)
    if value is None or config is None or config.approval_status!="approved" or quality_status!="FORMAL":return "NOT_JUDGED"
    threshold=next((p.value_a_inv for p in config.ir_thresholds if p.target_category==category),None)
    if threshold is None:return "NOT_JUDGED"
    if value==threshold:return config.ir_equality
    return "acceptable" if value<threshold else "unacceptable"


def judge_fn(n: float, frequency: float, config: RiskCriteriaConfig | None, *, quality_status: str, fn_strategy: str) -> str:
    n,f=number(n),number(frequency)
    if n<=0 or f<0:raise ValueError("FN requires positive N and nonnegative frequency")
    if config is not None:config=RiskCriteriaConfig.model_validate(config)
    if config is None or quality_status!="FORMAL" or config.approval_status!="approved" or config.fn_strategy!=fn_strategy:return "NOT_JUDGED"
    points=config.fn_control_points
    if not points or n<points[0].n or n>points[-1].n:return "NOT_JUDGED"
    same=next((p for p in points if p.n==n),None)
    if same:lo,hi=same.lower_a_inv,same.upper_a_inv
    else:
        a,b=next((a,b) for a,b in zip(points,points[1:]) if a.n<n<b.n)
        w=(math.log(n)-math.log(a.n))/(math.log(b.n)-math.log(a.n))
        lo=math.exp((1-w)*math.log(a.lower_a_inv)+w*math.log(b.lower_a_inv))
        hi=math.exp((1-w)*math.log(a.upper_a_inv)+w*math.log(b.upper_a_inv))
    if f==hi:return config.upper_equality
    if f==lo:return config.lower_equality
    if f<lo:return "acceptable"
    if f>hi:return "unacceptable"
    return "tolerable_subject_to_controls"
