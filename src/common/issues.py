from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from pydantic import ValidationError


SHARED_INPUT_CODES = frozenset(
    {
        "input_error",
        "release_rate_error",
        "range_error",
        "enum_error",
        "composition_error",
        "model_not_applicable",
        "low_wind_warning",
        "source_outside_domain",
        "grid_definition_error",
        "grid_size_limit",
        "upstream_version_warning",
    }
)


@dataclass(frozen=True, slots=True)
class ContractIssue:
    code: str
    field: str
    message: str
    suggestion: str
    level: str = "error"
    requires_confirmation: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "field": self.field,
            "message": self.message,
            "suggestion": self.suggestion,
            "level": self.level,
            "requires_confirmation": self.requires_confirmation,
        }


class SnapshotContractError(ValueError):
    """Raised when input cannot satisfy the executable snapshot contract."""

    def __init__(self, issues: Iterable[ContractIssue]):
        self.issues = tuple(issues)
        summary = "; ".join(f"{item.code}:{item.field}" for item in self.issues)
        super().__init__(summary or "snapshot contract validation failed")


_SUGGESTIONS = {
    "input_error": "Provide every required field with the documented JSON type and a finite value.",
    "release_rate_error": "Provide a known positive mass leak rate in kg/s.",
    "range_error": "Use values inside the range defined by the interface contract.",
    "enum_error": "Use only the documented stability and surface-category values.",
    "composition_error": "Provide unique components, positive molar masses, and mole fractions summing to one.",
    "model_not_applicable": "Provide a non-zero effective horizontal wind vector.",
    "source_outside_domain": "Expand or move the calculation domain so it contains the source point.",
    "grid_definition_error": "Use increasing domain bounds and positive sampling intervals.",
    "grid_size_limit": "Increase sampling intervals or reduce the trial calculation domain.",
    "low_wind_warning": "Confirm the documented low-wind warning before calculation.",
}


def issues_from_pydantic(error: ValidationError) -> tuple[ContractIssue, ...]:
    issues: list[ContractIssue] = []
    for item in error.errors(include_url=False):
        location = ".".join(str(part) for part in item.get("loc", ())) or "M3InputSnapshot"
        error_type = str(item.get("type", "input_error"))
        context = item.get("ctx") or {}
        field = str(context.get("field", location))
        if error_type in SHARED_INPUT_CODES:
            code = error_type
        elif location.endswith("stability_class") or location.endswith("surface_category"):
            code = "enum_error"
        else:
            code = "input_error"
        message = str(context.get("message", item.get("msg", "Invalid input")))
        issues.append(
            ContractIssue(
                code=code,
                field=field,
                message=message,
                suggestion=_SUGGESTIONS.get(code, _SUGGESTIONS["input_error"]),
            )
        )
    return tuple(issues)
