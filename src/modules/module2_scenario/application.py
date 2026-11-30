from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .scenario import DEGADIS, Module2Scenario, load_scenario_json, write_scenario_json
from .service import ValidationReport, validate_module2_scenario
from .model_adapters import build_model_input, build_execution_options


class Module2ApplicationService:
    """Headless scenario management and frozen Module-3 route orchestration."""

    def validate(self, scenario: Module2Scenario) -> ValidationReport:
        return validate_module2_scenario(scenario)

    def create_snapshot(
        self,
        scenario: Module2Scenario,
        *,
        snapshot_id: str | None = None,
        validated_at: datetime | None = None,
    ):
        return build_model_input(
            scenario,
            snapshot_id=snapshot_id,
            validated_at=validated_at,
        )

    def revise(self, scenario: Module2Scenario, *, parameter_updates=None, **updates):
        return scenario.revise(parameter_updates=parameter_updates, **updates)

    def status(self, scenario: Module2Scenario) -> str:
        return "ready" if self.validate(scenario).can_snapshot else "draft"

    def create_execution_options(self, scenario: Module2Scenario, configuration=None):
        if scenario.calculation_mode == DEGADIS and not scenario.model_parameters.values.get("diagnostic_only"):
            configuration = None
        return build_execution_options(scenario.calculation_mode, configuration)

    def run(self, scenario: Module2Scenario, *, execution_configuration=None,
            snapshot_id=None, validated_at=None):
        from modules.module3_dispersion.router import route_module3
        model_input, _ = self.create_snapshot(scenario, snapshot_id=snapshot_id,
                                              validated_at=validated_at)
        options = self.create_execution_options(scenario, execution_configuration)
        return route_module3(scenario.calculation_mode, model_input, execution_options=options)

    def load(self, path: str | Path) -> Module2Scenario:
        return load_scenario_json(path)

    def save(self, scenario: Module2Scenario, path: str | Path) -> Path:
        return write_scenario_json(scenario, path)
