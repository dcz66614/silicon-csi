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
| (o) Home         |  Rank 1: MASK_SHIFT at S03 (shift=6)  Loss: 0.012  Wt: 98.6%  |
| ( ) Timeline     |  Rank 2: OVERETCH at S04 (depth=4)    Loss: 0.284  Wt:  1.2%  |
| ( ) Compare      |  Rank 3: UNDERDEPOSIT at S01 (th=4)   Loss: 0.410  Wt:  0.2%  |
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
  - `S00: INIT` (Silicon substrate baseline)
  - `S01: DEPOSIT` (16 cells of $\text{SiO}_2$ dielectric)
  - `S02: COAT` (16 cells of organic photoresist)
  - `S03: PATTERN` (Lithographic opening from column 48 to 80)
  - `S04: ETCH` (Anisotropic dry etch removing 16 cells of exposed oxide)
  - `S05: STRIP` (Photoresist ashing)
  - `S06: DEPOSIT` (20 cells of tungsten contact metal)
  - `S07: CMP` (Chemical-mechanical planarization cut at stop row $z=48$)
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
   - Spend credits from the case budget (default 8.0 units) to order targeted metrology:
     - `HEIGHT_PROBE` (2.0 credits): Pinpoint surface elevation at column $x$.
     - `WINDOW_SCAN` (3.0 credits): Measure opening width and alignment bounds.
     - `MATERIAL_PROBE` (1.0 credit): Identify discrete material code at point $(x, z)$.
3. **Automated Bayesian Candidate Ranking:**
   - Evaluates nominal process ($H_0$) and all parameterized single-fault candidates.
   - Shows ranked Top-3 hypotheses with loss, posterior probability weight, and supporting physical evidence.
   - Ambiguity warning triggers automatically if multiple candidates exhibit close likelihood fits.
4. **Counterfactual Virtual Replay:**
   - Click any candidate to simulate its causal trajectory:
     - *Candidate Anomaly World:* Confirms the hypothesized fault generates the observed defect.
     - *Repaired World:* Replays the process with the hypothesized fault counteracted.
     - *Target Residual:* Verifies whether the repair restores nominal contact via geometry ($\text{TargetError} = 0.0$).
5. **Submit & Reveal:**
   - Lock in your diagnostic conclusion. Once submitted, the system queries the independent scorer and reveals the ground truth (`PrivateTruth`) to confirm whether the diagnosis was correct.

---

## 3. Step-by-Step Forensic Investigation Walkthrough: CASE-001

This example walks through the complete forensic analysis of `CASE-001`.

### Step 1: Open Case and Review Anomaly
Open `CASE-001` in the workbench. In **Target vs Observation**, compare the golden target with the public observation:
- The nominal via contact is centered symmetrically at $x \in [48, 80]$.
- In `CASE-001`, the metallic contact plug is visibly shifted to the right, showing asymmetry.

### Step 2: Formulate Hypotheses
Three potential failure mechanisms could explain lateral asymmetry or opening deviation:
- **Hypothesis A:** Photolithography mask misalignment during step S03 (`MASK_SHIFT`).
- **Hypothesis B:** Asymmetric etch breakthrough or overetch during step S04 (`OVERETCH`).
- **Hypothesis C:** Non-uniform dielectric deposition during step S01 (`UNDERDEPOSIT`).

### Step 3: Dispatch Active Inspection Probe
To disambiguate between mask shift and etch anomalies without exceeding budget:
1. Select probe type `HEIGHT_PROBE`.
2. Target coordinate $x = 48$ (the nominal left edge of the via contact window).
3. Click **Request inspection**.
4. Result:
   - Incurred cost: 2.0 credits. Remaining budget: 6.0 credits.
   - Observed surface height $z(48) = 48.0$.
   - Material probe indicates dielectric oxide remains intact at $x = 48$, confirming the opening shifted away from this coordinate.

### Step 4: Run Bayesian Diagnosis
Examine the automated ranking table:
- **Rank 1:** `MASK_SHIFT` on step `S03` with parameters `{"mask_shift": 6}`.
  - Negative Log-Likelihood Loss: `0.012`
  - Relative Weight: `98.6%`
  - Evidence: Exact match on opening boundaries and profilometry elevation.
- **Rank 2:** `OVERETCH` on step `S04`. Loss: `0.284`, Weight: `1.2%`.
- **Rank 3:** `UNDERDEPOSIT` on step `S01`. Loss: `0.410`, Weight: `0.2%`.

### Step 5: Counterfactual Causality Verification
Click **Counterfactual Replay** for Candidate #1 (`MASK_SHIFT` $shift = 6$):
1. **Anomaly World:** Replays step S03 with $shift = +6$. The simulated cross-section matches the observed defect with zero residual error.
2. **Repaired World:** Replays the entire process with the $+6$ shift removed (intervening to set shift to 0).
3. **Discrepancy Metrics:**
   - $\text{TargetError} = 0.000000$ cells (zero defect residual).
   - $\text{MetalIoU} = 1.0000$ (perfect metallic contact reconstruction).
4. **Causal Verdict:** Removing the lithographic shift completely eliminates the defect. The hypothesis is causally proven.

### Step 6: Submit and Reveal Ground Truth
Click **Submit conclusion** with Candidate #1. The reveal banner unlocks:
- **Submitted Diagnosis:** `MASK_SHIFT` at `S03` (`mask_shift: 6`)
- **True Ground Truth:** `MASK_SHIFT` at `S03` (`mask_shift: 6`)
- **Outcome:** **MATCH — CORRECT DIAGNOSIS**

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
python -m silicon_csi.cli inspect --case-id DEV-001 --probe HEIGHT_PROBE --x 48
```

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
A: No. `PrivateTruth` files are stored in `data/private/` and are strictly excluded from diagnostics. The static AST test `tests/unit/test_truth_firewall.py` continuously verifies this boundary.

**Q: Are these images real micrographs?**  
A: No. All images, height scans, and measurement readings are synthetic and marked with `SIMULATED DATA / NOT A REAL MICROGRAPH`.
