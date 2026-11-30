"""Explicit test-publication adapter, separated from real M4 ingestion."""
from .contracts import ConsequenceDataset, RiskError
from .adapters import check_supported_source

SYNTHETIC_INTERFACE_NOTICE="模拟适配完成，真实M4连续空间接口待联调"


def ingest_synthetic_publication(data: ConsequenceDataset | dict) -> ConsequenceDataset:
    d=ConsequenceDataset.model_validate(data)
    if not d.synthetic or d.quality_status!="SCREENING_ONLY":
        raise RiskError("input_contract_error","synthetic","Synthetic adapter requires an explicitly SCREENING_ONLY synthetic dataset",stage="ingest")
    check_supported_source(d)
    return d
