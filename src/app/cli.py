from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

from common.issues import SnapshotContractError
from contracts import M3InputSnapshot, load_snapshot_json
from data import STANDARD_SNAPSHOT_ID, STANDARD_VALIDATED_AT, standard_scenario
from modules.module2_scenario import Module2ValidationError, build_snapshot
from modules.module3_dispersion import run_dispersion
from services import export_result


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _run_and_export(snapshot: M3InputSnapshot, output_dir: Path) -> dict[str, object]:
    result = run_dispersion(snapshot)
    output_paths = export_result(result, snapshot, output_dir)
    return {
        "run_status": result.run_status,
        "run_id": result.run_id,
        "snapshot_id": result.snapshot_id,
        "input_schema_version": result.input_schema_version,
        "model_version": result.model_version,
        "matrix_shape": [result.ny, result.nx],
        "grid_points": result.nx * result.ny,
        "warnings": [item.as_dict() for item in result.warnings],
        "output_files": [str(path.resolve()) for path in output_paths],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Module 2 to Module 3 steady Gaussian plume trial program"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    standard = commands.add_parser("standard", help="Run the documented standard integration case")
    standard.add_argument("--output-dir", type=Path, required=True)

    run_scenario = commands.add_parser(
        "run-scenario", help="Validate a scenario, create a snapshot, and run Module 3"
    )
    run_scenario.add_argument("--input", type=Path, required=True)
    run_scenario.add_argument("--output-dir", type=Path, required=True)
    run_scenario.add_argument("--snapshot-id", type=str)

    run_snapshot = commands.add_parser(
        "run-snapshot", help="Run Module 3 independently from an existing snapshot JSON"
    )
    run_snapshot.add_argument("--input", type=Path, required=True)
    run_snapshot.add_argument("--output-dir", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "standard":
            snapshot, _ = build_snapshot(
                standard_scenario(),
                snapshot_id=STANDARD_SNAPSHOT_ID,
                validated_at=datetime.fromisoformat(STANDARD_VALIDATED_AT),
            )
        elif args.command == "run-scenario":
            raw = _read_json(args.input)
            if not isinstance(raw, dict):
                raise ValueError("scenario JSON root must be an object")
            snapshot, _ = build_snapshot(raw, snapshot_id=args.snapshot_id)
        else:
            snapshot = load_snapshot_json(args.input)

        summary = _run_and_export(snapshot, args.output_dir)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Module2ValidationError as exc:
        print(json.dumps(exc.report.as_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    except SnapshotContractError as exc:
        payload = {"run_status": "failed", "errors": [item.as_dict() for item in exc.issues]}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, ArithmeticError) as exc:
        print(
            json.dumps({"run_status": "failed", "error": str(exc)}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 3
