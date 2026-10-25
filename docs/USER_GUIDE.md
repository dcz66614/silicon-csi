# Silicon CSI: User Guide

Status: Stage P5 Complete — Release Candidate (v0.1.0-rc1)  
Reference Specification: `docs/spec/Silicon_CSI_Engineering_Blueprint.md` (Sections 10, 11, 15)

---

## 1. Getting Started and Installation

### 1.1 Prerequisites
- **Operating System:** Windows 10 or 11 (64-bit AMD64)
- **Python Version:** Python 3.11 or 3.12 (Python 3.11.15 recommended)
- **Hardware Requirements:** Standard desktop/laptop CPU (no GPU, no specialized accelerator required)
- **Network Access:** None. Operates 100% offline.

### 1.2 Environment Setup

Clone the repository and initialize the virtual environment using `uv` (recommended) or standard `pip`:

```powershell
# Option A: Fast installation using uv (recommended)
uv sync --extra dev

# Option B: Standard Python venv
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Verify your setup by running the test suite and linter:

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

### 1.3 Windows Quick-Launch Scripts

For one-click startup on Windows workstations, launchers are provided in `scripts/`:

- **Command Prompt / Windows Explorer:**
  Double-click or run `scripts\launch_windows.cmd`
- **PowerShell:**
  `powershell -ExecutionPolicy Bypass -File scripts\launch_windows.ps1`

Both launchers ensure `.venv` is present and start the Streamlit application on `http://localhost:8501`.

---

## 2. Interactive Web Workbench Walkthrough

Access the application at `http://localhost:8501` in any standard web browser. The interface contains four dedicated pages accessible via the left sidebar.

```
+------------------+-----------------------------------------------------------+
|   SILICON CSI    |  Investigation: CASE-001                                  |
|   Workbench      |  [Target vs Obs]   [Candidate Ranking]   [Counterfactual] |
+------------------+-----------------------------------------------------------+
| (o) Home         |  Rank 1: MASK_SHIFT S03 mask_shift=6  loss 413.711  weight 100% |
| ( ) Timeline     |  Rank 2: MASK_SHIFT S03 mask_shift=5  loss 445.380  weight 0%   |
| ( ) Compare      |  Rank 3: MASK_SHIFT S03 mask_shift=4  loss 466.492  weight 0%   |
| ( ) Investigation|  ---------------------------------------------------------|
|                  |  [Request Inspection Probe]   [Submit & Reveal Truth]     |
| [Truth Firewall] |                                                           |
| ACTIVE           |  SIMULATED DATA / NOT A REAL MICROGRAPH                   |
+------------------+-----------------------------------------------------------+
```

### 2.1 Home (Case Entry)
- Displays project scope and synthetic data disclaimers.
- Shows the **Recent Local Cases** table displaying public metadata for local cases (Case ID, Recipe, Grid Resolution, Inspection Budget, Status).
- Quick Actions:
  - **Start standard case:** Opens the baseline investigation case (`CASE-001`).
  - **Learn fabrication:** Opens the step-by-step nominal process timeline.
  - **Run benchmark:** Displays benchmarking CLI instructions.

### 2.2 Fabrication Timeline (Nominal Process)
- Visualizes the 8-step fabrication flow for `recipes/via_basic_v1.json`:
  - `S00: INIT` (substrate starts at $z = 64$)
  - `S01: DEPOSIT` (12 cells of oxide)
  - `S02: COAT` (3 cells of resist)
  - `S03: PATTERN` (opening from column 48 to 80)
  - `S04: ETCH` (depth 12)
  - `S05: STRIP`
  - `S06: DEPOSIT` (14 cells of metal)
  - `S07: CMP` (stop row $z = 52$, target metal)
- Select any step in the radio menu to view its high-resolution cross-section and exact JSON parameters.

### 2.3 Target vs Observation
- Provides side-by-side visual analysis:
  - **Left (Target):** The nominal, defect-free final geometry produced by the golden recipe.
  - **Right (Public Observation):** The actual noisy sensor micrograph from the current case.
- Material legend at bottom maps color codes to materials (`AIR`, `SI`, `OXIDE`, `METAL`, `RESIST`).

### 2.4 Investigation Workbench
The primary failure analysis environment:
1. **Initial Observation & Height Profile:** View the downsampled public micrograph and non-destructive surface height scan.
2. **Physical Inspection Probes:**
   - Spend credits from the case budget (default 8) to order a probe:
     - `HEIGHT_PROBE` (1 credit): surface height at column $x$.
     - `WINDOW_SCAN` (2 credits): a width-16 material window centered at $x$.
     - `MATERIAL_PROBE` (1 credit): material code at $(x, z)$.
3. **Automated Bayesian Candidate Ranking:**
   - Evaluates nominal process ($H_0$) and all parameterized single-fault candidates.
   - Shows ranked Top-3 hypotheses with loss, uncalibrated relative weight, and evidence tags.
   - Ambiguity warning triggers automatically if multiple candidates exhibit close likelihood fits.
4. **Counterfactual Virtual Replay:**
   - Click any candidate to simulate its causal trajectory:
     - *Candidate Anomaly World:* Confirms the hypothesized fault generates the observed defect.
     - *Repaired World:* Replays the process with the hypothesized fault counteracted.
     - *Target Residual:* Reports the cell mismatch against the nominal grid before and after the repair.
5. **Submit & Reveal:**
   - Lock in your diagnostic conclusion. Once submitted, the system queries the independent scorer and reveals the ground truth (`PrivateTruth`) to confirm whether the diagnosis was correct.

---

## 3. Step-by-Step Forensic Investigation Walkthrough: CASE-001

This example walks through the complete forensic analysis of `CASE-001`.

The numbers below are from one real run: seed 1, `fault_for` on that seed, `generate_case` for `CASE-001`, `diagnose`, one `HEIGHT_PROBE`, a second `diagnose`, `replay_counterfactual`, and `grade`.

### Step 1: Open Case and Review Anomaly
Open `CASE-001`. The nominal final grid is 128 cells wide and 96 cells tall, so its array shape is $96 \times 128$. The public image array shape is $48 \times 64$. That image uses label-flip probability 0.02 and height sigma 1.0. The fault is not shown on this page.

### Step 2: Run the Diagnosis
`diagnose` on the published observations is not ambiguous. The top three candidates are parameter variants of the same family:

- **Rank 1:** `MASK_SHIFT` on `S03`, `{"mask_shift": 6}`. Loss `413.711`. Relative weight `100%`.
- **Rank 2:** `MASK_SHIFT` on `S03`, `{"mask_shift": 5}`. Loss `445.380`. Relative weight `0%`.
- **Rank 3:** `MASK_SHIFT` on `S03`, `{"mask_shift": 4}`. Loss `466.492`. Relative weight `0%`.

Relative weight is an uncalibrated model weight. The diagnoser does not suggest a next probe.

### Step 3: Measure the Nominal Opening
The recipe PATTERN opening starts at column 48. One `HEIGHT_PROBE` there is a real `ObservationService` request, not a suggested check:

- Value: `55`
- Cost: `1`
- Remaining budget: `7`

A second `diagnose` keeps the same top candidate. Its loss is `418.211` and its relative weight is still `100%`. Ranks 2 and 3 stay `mask_shift` 5 and 4, with losses `449.880` and `470.992`.

### Step 4: Counterfactual Replay
Replay the post-probe top candidate through `simulate`:

- Hypothesis fit loss: `414.640`
- Nominal fit loss: `594.096`
- Target error before repair: `0.011719` (144 cells)
- Target error after repair: `0` (0 cells)
- `delta_error`: `0.011719`
- `root_cause_supported`: `True`

### Step 5: Submit and Reveal
Submit that ranking. `grade` compares it with `PrivateTruth.true_hypothesis`:

- **Submitted:** `MASK_SHIFT` `S03` `{"mask_shift": 6}`
- **Revealed truth:** `MASK_SHIFT` `S03` `{"mask_shift": 6}`
- **Scorer:** `top1_hit` true, `top3_hit` true, status `ok`

---

## 4. Command-Line Interface (CLI) Reference

The CLI provides automated access to all core capabilities.

### 4.1 Forward Simulation (`simulate`)
Simulate a nominal recipe and export all visual artifacts, timeline contact sheet, and CSV state coordinates:

```powershell
python -m silicon_csi.cli simulate --recipe recipes/via_basic_v1.json --out data/results/golden --overwrite
```

*Outputs produced in `data/results/golden/`:*
- `final.png`: Final cross-section micrograph with watermark.
- `timeline.png`: Contact sheet of all steps S00–S07.
- `timeline.json`: State metadata and SHA-256 digests.
- `world.csv`: Explicit cell coordinates $(x, z)$ and material codes.

### 4.2 Synthetic Case Generation (`generate` and `dev-batch`)
Generate a single synthetic case with a specified master seed and difficulty profile:

```powershell
python -m silicon_csi.cli generate --seed 1 --difficulty standard --out data/cases --overwrite
```

Generate the standard 50-case DEV development benchmark suite:

```powershell
python -m silicon_csi.cli dev-batch --out .
```

### 4.3 Automated Diagnosis (`diagnose`)
Perform passive Bayesian hypothesis ranking on a saved case:

```powershell
python -m silicon_csi.cli diagnose --case-id DEV-001 --out data/results/diag_dev001 --overwrite
```

Run active diagnosis (automatically dispatching high-gain probes under budget):

```powershell
python -m silicon_csi.cli diagnose --case-id DEV-001 --active --out data/results/diag_dev001 --overwrite
```

*Outputs produced:* `diagnosis.json` containing ranked candidates, fit losses, and evidence.

### 4.4 Point Inspection Probing (`inspect`)
Request a physical probe at specific coordinates:

```powershell
python -m silicon_csi.cli inspect --case-id DEV-001 --probe HEIGHT_PROBE --x 48 --overwrite
```

`generate` writes `measurements.csv`, `report.md`, and `events.jsonl` under `data/results/<case-id>/`. With `--out` omitted, `inspect` writes those same three files. After `generate`, `inspect` needs `--overwrite`, or an empty directory passed as `--out`.

### 4.5 Counterfactual Replay (`replay`)
Replay a candidate hypothesis to evaluate anomaly fit and repair recovery:

```powershell
python -m silicon_csi.cli replay --case-id DEV-001 --hypothesis '{"fault_type": "MASK_SHIFT", "step_id": "S03", "parameters": {"mask_shift": 6}}'
```

### 4.6 Benchmark Execution (`benchmark`)
Run evaluation on the frozen validation or test split:

```powershell
# Validation split (seeds 10000-10099)
python -m silicon_csi.cli benchmark --config configs/bench_val.yaml --out data/results/val_report --overwrite

# Frozen test split (seeds 20000-20099, requires configs/frozen_v1.yaml)
python -m silicon_csi.cli benchmark --config configs/bench_test.yaml --out data/results/test_report --overwrite
```

---

## 5. Troubleshooting and FAQ

**Q: Running `scripts\launch_windows.cmd` reports "Missing .venv"?**  
A: Initialize the virtual environment by running `uv sync --extra dev` or `python -m venv .venv && pip install -e ".[dev]"`.

**Q: Port 8501 is already in use by another service?**  
A: Launch Streamlit on a custom port using:
`python -m streamlit run app.py --server.port 8502`.

**Q: Can diagnostic code read private truth directly?**  
A: No. `PrivateTruth` files are stored in `data/private/` and are strictly excluded from diagnostics. The static AST test `tests/integration/test_truth_firewall.py` continuously verifies this boundary.

**Q: Are these images real micrographs?**  
A: No. All images, height scans, and measurement readings are synthetic and marked with `SIMULATED DATA / NOT A REAL MICROGRAPH`.
