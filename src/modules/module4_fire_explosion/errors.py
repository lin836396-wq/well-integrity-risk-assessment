from __future__ import annotations


class Module4CalculationError(ValueError):
    """Fail-closed calculation error with a stable machine-readable code."""

    def __init__(self, code: str, field: str, message: str) -> None:
        self.code = code
        self.field = field
        self.message = message
        super().__init__(f"{code}:{field}: {message}")

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field, "message": self.message}


__all__ = ["Module4CalculationError"]
