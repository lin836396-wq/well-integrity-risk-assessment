# Module 2 and Module 3 trial program

This is the first runnable command-line trial for the Module 2 to Module 3
workflow. Module 2 validates scenario data and produces an immutable
`M3InputSnapshot`. Module 3 accepts only that snapshot and evaluates the
steady Gaussian plume equations defined by the V1.1 technical document.

The program does not calculate a leak rate and does not implement a GUI,
database, GIS, transient dispersion, toxicity, risk, ignition, flammable-cloud,
fire, or explosion calculations.

## Environment

Python 3.11 or newer is required.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Run the standard integration case

```powershell
.\.venv\Scripts\python.exe main.py standard `
  --output-dir "..\03_基础与测试数据\05_系统联调算例\standard_run_output"
```

## Run from a scenario JSON file

```powershell
.\.venv\Scripts\python.exe main.py run-scenario `
  --input "..\03_基础与测试数据\02_模块2场景数据\standard_scenario.json" `
  --output-dir "..\03_基础与测试数据\05_系统联调算例\scenario_run_output"
```

## Run Module 3 from a saved snapshot

```powershell
.\.venv\Scripts\python.exe main.py run-snapshot `
  --input "..\03_基础与测试数据\05_系统联调算例\standard_run_output\m3_input_snapshot.json" `
  --output-dir "..\03_基础与测试数据\05_系统联调算例\snapshot_run_output"
```

