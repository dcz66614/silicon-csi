# Silicon CSI: Virtual Semiconductor Failure Forensics Laboratory

[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![License](https://img.shields.io/badge/license-Clean--Room%20Audit%20Passed-green.svg)](docs/SOURCE_PROVENANCE.md)
[![Status](https://img.shields.io/badge/status-Release%20Candidate%20v0.1.0--rc1-success.svg)](docs/IMPLEMENTATION_LOG.md)
[![Tests](https://img.shields.io/badge/tests-704%20passed-brightgreen.svg)](tests/)

> **SIMULATED DATA / NOT A REAL MICROGRAPH**  
> Silicon CSI is a local, CPU-only teaching and research laboratory for simulated semiconductor process forensics. It does not predict real wafer yield, nanometre-scale physics, or industrial manufacturability. All micrographs, profilometry scans, and defect cases are synthetic.

---

## Overview

In semiconductor manufacturing, final electrical or structural defects are often caused by subtle parameter deviations occurring far upstream in a multi-step fabrication sequence. Standard visual classification on final inspection images frequently fails to identify the true root cause because different process failures can produce identical or ambiguous terminal cross-sections.

**Silicon CSI** solves this forensic challenge through causal, physics-guided root-cause analysis:
1. **Deterministic Forward Process Simulation:** Simulates 2D cross-sectional geometry ($x$-$z$ plane) through discrete column-wise process primitives (`INIT`, `DEPOSIT`, `COAT`, `PATTERN`, `ETCH`, `STRIP`, `CMP`).
2. **Hidden Anomaly Generation with Truth Isolation:** Injects parameterized single-step deviations into nominal recipes under independent pseudo-random streams (`SeedSequence`). The ground truth (`PrivateTruth`) is physically and architecturally isolated behind a strict truth firewall.
3. **Bayesian Likelihood Diagnosis & Active Probing:** Computes negative log-likelihood over candidate process deviations, identifies visual ambiguities, and actively orders metrology probes (`WINDOW_SCAN`, `HEIGHT_PROBE`, `MATERIAL_PROBE`) under a credit budget.
4. **Counterfactual Virtual Repair:** Evaluates candidate root causes by verifying that (a) the hypothesized fault reproduces the observed anomaly, and (b) intervening to counteract the fault restores the nominal design target under common random numbers.
5. **Interactive Workbench & CLI:** An intuitive Streamlit interface on `http://localhost:8501` and a unified 7-command CLI tool.

---

## Demo Walkthrough

An animated walkthrough illustrating the complete 90-second failure analysis workflow (case selection, process timeline, anomaly comparison, active inspection probing, counterfactual repair, and ground-truth reveal) is recorded below:

![Silicon CSI Demo](assets/demo.gif)

Individual high-resolution annotated screenshots are available in [`assets/demo_images/`](assets/demo_images/):
- `01_home_screen.png`: Local workbench, case index, and offline verification banner.
- `02_fabrication_timeline.png`: Step-by-step nominal process evolution (S00 INIT through S07 CMP).
- `03_target_vs_observation.png`: Side-by-side comparison of golden target vs noisy observed defect.
- `04_diagnosis_and_probe.png`: Candidate ranking and the height reading taken at the pattern opening.
- `05_counterfactual_replay.png`: 4-panel causal verification (Anomaly, Replayed Fault, Repaired World, Design Target).
- `06_benchmarks_and_reveal.png`: Truth reveal match and 100-case frozen TEST evaluation summary.

---

## Benchmark Results (Frozen 100-Case TEST Split)

All diagnostic algorithms and frozen parameters (`configs/frozen_v1.yaml`) were locked prior to testing. On the frozen 100-case TEST benchmark (seeds 20000–20099), Silicon CSI passed all blueprint acceptance gates:

| Method | Top-1 Accuracy [95% CI] | Top-3 Accuracy [95% CI] | False Alarm Rate | Mean Runtime |
| --- | --- | --- | --- | --- |
| **Full (Silicon CSI)** | **1.00 (100/100) [1.00, 1.00]** | **1.00 (100/100) [1.00, 1.00]** | **0.00 (0/20)** | **1.623 s / case** |
| **B1 (Image-Only)** | 0.84 (84/100) [0.76, 0.91] | 1.00 (100/100) [1.00, 1.00] | 0.00 (0/20) | 1.450 s / case |
| **B0 (Random Prior)** | 0.04 (4/100) [0.01, 0.09] | 0.16 (16/100) [0.09, 0.23] | 0.90 (18/20) | 0.675 ms / case |
| **H0 (Null Predictor)**| 0.20 (20/100) [0.12, 0.28] | 0.20 (20/100) [0.12, 0.28] | 0.00 (0/20) | not recorded |

*Key Findings:*
- **Height Metrology Closes Visual Ambiguity:** Baseline B1 misses 16 cases (Top-1 = 0.84) on `UNDERDEPOSIT` and `PARTICLE_BLOCK` where 2D sensor noise obscures 1-cell height variations. The Full system uses active height probes (average cost 5.74 credits) to eliminate all 16 parameter errors, reaching 100% Top-1 accuracy.
- **Section 11.4 Acceptance Decision:** The TEST v2 report gates are true: Full Top-1 1.00 is at least 0.65, Full Top-3 1.00 is at least 0.80, and Full Top-1 is above B0 Top-1 0.04. Mean Full runtime is 1.623 s, inside the 15 s target. The report's decision is **Go**.
- *Disclosure:* Initial TEST v1 and final TEST v2 records are both preserved in `data/results/`. See [`docs/BENCHMARK_PROTOCOL.md`](docs/BENCHMARK_PROTOCOL.md) for complete details.

---

## Quickstart

### System Requirements
- Windows 10/11 (AMD64)
- Python 3.11 or 3.12 (Python 3.11 recommended)
- Standard workstation CPU (Zero GPU / Zero external API requirements)

### Installation
```powershell
# Using uv (fastest)
uv sync --extra dev

# Or standard pip
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### Launch the Web Workbench
Double-click `scripts\launch_windows.cmd` or run:
```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```
Open `http://localhost:8501` in your browser.

### Run Automated Tests & Linting
```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

---

## Command-Line Interface (CLI)

Silicon CSI provides a complete CLI under `python -m silicon_csi.cli`:

```powershell
# 1. Forward simulate nominal recipe and export golden visual artifacts
python -m silicon_csi.cli simulate --recipe recipes/via_basic_v1.json --out data/results/golden --overwrite

# 2. Generate a single synthetic case
python -m silicon_csi.cli generate --seed 1 --difficulty standard --out data/cases --overwrite

# 3. Generate standard 50-case DEV development batch
python -m silicon_csi.cli dev-batch --out .

# 4. Diagnose a case using Bayesian likelihood
python -m silicon_csi.cli diagnose --case-id DEV-001 --out data/results/diag_dev001 --overwrite

# 5. Execute an active metrology probe
python -m silicon_csi.cli inspect --case-id DEV-001 --probe HEIGHT_PROBE --x 48

# 6. Replay counterfactual hypothesis
python -m silicon_csi.cli replay --case-id DEV-001 --hypothesis '{"fault_type": "MASK_SHIFT", "step_id": "S03", "parameters": {"mask_shift": 6}}'

# 7. Execute benchmark evaluation (Refuses non-frozen configurations for TEST)
python -m silicon_csi.cli benchmark --config configs/bench_val.yaml --out data/results/val_report --overwrite
```

---

## Documentation Index

Comprehensive documentation is provided in [`docs/`](docs/):

1. **[System Architecture](docs/ARCHITECTURE.md):** Complete component topology, layered responsibilities, data flow, and truth firewall design.
2. **[API Contracts](docs/API_CONTRACTS.md):** Public Python function signatures, Pydantic schemas, return types, and CLI exit codes.
3. **[Model Assumptions](docs/MODEL_ASSUMPTIONS.md):** Physical and geometric assumptions, material codes, process primitives, and scientific limitations.
4. **[Benchmark Protocol](docs/BENCHMARK_PROTOCOL.md):** Partition design, baseline specifications, evaluation metrics, paired bootstrap statistics, and complete TEST v1/v2 results.
5. **[User Guide](docs/USER_GUIDE.md):** End-to-end user manual, UI screen descriptions, complete `CASE-001` forensic investigation walkthrough, and FAQ.
6. **[Source Provenance & License Audit](docs/SOURCE_PROVENANCE.md):** Reference citations (R01–R07, P01–P05, O01–O03), dependency license audit (zero copyleft), and clean-room implementation records.
7. **[Implementation Log](docs/IMPLEMENTATION_LOG.md):** Detailed chronological engineering record from P0 through P5, proving all invariants, positive/negative tests, and release candidate declaration.

---

## Repository Structure

```
silicon-csi/
├── app.py                      # Streamlit application entry point
├── configs/                    # Frozen and development benchmark configurations
│   ├── bench_dev.yaml
│   ├── bench_val.yaml
│   ├── bench_test.yaml
│   ├── frozen_v1.yaml          # Locked benchmark parameters
│   └── standard.yaml
├── recipes/                    # Nominal process recipe specifications
│   └── via_basic_v1.json
├── src/silicon_csi/            # Core Python package
│   ├── core/                   # Geometry primitives, materials, state, simulate()
│   ├── cases/                  # Schemas, recipes, PRNG generator, storage
│   ├── diagnostics/            # Hypotheses enumeration, Bayesian likelihood, probes, counterfactual
│   ├── evaluation/             # Benchmark runner, baselines, independent scorer
│   ├── reporting/              # PIL and Plotly plotters, simulation export
│   └── ui/                     # Streamlit forensic workbench pages
├── tests/                      # 700+ unit, integration, and e2e smoke tests
├── scripts/                    # Windows launchers, demo generators, benchmark runners
├── assets/                     # Demo animated GIF and annotated screenshots
├── docs/                       # Architectural, scientific, and procedural documentation
└── pyproject.toml              # Build specification, dependencies, and tools
```

---

## License & Compliance

- **Dependencies:** All runtime and development dependencies (`numpy`, `scipy`, `pydantic`, `streamlit`, `plotly`, `Pillow`, `PyYAML`, `pytest`, `ruff`) are under permissive OSI-approved licenses (BSD-3-Clause, MIT, Apache-2.0, HPND). There is zero GPL or copyleft contamination. See [`docs/SOURCE_PROVENANCE.md`](docs/SOURCE_PROVENANCE.md).
- **Project License:** Copyright (c) 2026 Silicon CSI contributors. Official `LICENSE` file is present in the repository root.
