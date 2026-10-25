# Silicon CSI: System Architecture

Status: Stage P5 Complete — Release Candidate (v0.1.0-rc1)  
Reference Specification: `docs/spec/Silicon_CSI_Engineering_Blueprint.md` (Sections 5 and 9)

---

## 1. Executive Summary & Design Philosophy

Silicon CSI is a local, CPU-only semiconductor process simulation and failure-forensics workbench. It enables deterministic forward modeling of a 2D cross-sectional via fabrication process, hidden-fault anomaly generation, Bayesian likelihood root-cause diagnosis, active physical inspection probing, and counterfactual virtual repair verification.

Key Architectural Tenets:
- **Zero Cloud / Zero Hardware / Zero LLM Dependency:** Runs entirely on a standard CPU workstation in single-process mode (`localhost:8501` for UI, or standard CLI).
- **Single Authoritative Forward Engine:** A single entry point, `simulate()`, computes all nominal fabrication sequences, fault injections, candidate hypothesis worlds, and counterfactual repairs. UI and diagnostic modules never implement secondary physics logic.
- **Strict Truth Firewall:** The ground truth (`PrivateTruth`) is physically decoupled in storage and structurally isolated at the module import level from the diagnosis engine.
- **Immutable State & Verifiable Provenance:** Every simulation step produces a deep-copied, write-protected snapshot sealed with a cryptographic SHA-256 digest.

```
       +--------------------------------------------------------------+
       |                        Streamlit UI                          |
       |       (Home / Timeline / Compare / Investigation Workbench)   |
       +------------------------------+-------------------------------+
                                      |
                                      v
       +--------------------------------------------------------------+
       |               Application Service Layer & CLI                |
       |  (app.py, silicon_csi.application, silicon_csi.cli)          |
       +--------------+-------------------------------+---------------+
                      |                               |
                      v                               v
       +------------------------------+  +----------------------------+
       |      Diagnostics Layer       |  |     Evaluation Layer       |
       | - Candidate Enumeration      |  | - Independent Scorer       |
       | - Bayesian Likelihood        |  | - Baselines (H0, B0, B1)   |
       | - Active Probe Service       |  | - Bootstrap 95% CIs        |
       | - Counterfactual Replay      |  | - Go/No-Go Acceptance      |
       +--------------+---------------+  +--------------+-------------+
                      |                                 |
                      |                                 | (only scorer reads truth)
                      v                                 v
       +--------------------------------------------------------------+
       |                     Cases & Storage Layer                    |
       | - Strict Pydantic Schemas (Recipe, Steps, FaultSpec, Cases)  |
       | - SeedSequence Child PRNG Streams (Process / Fault / Obs)    |
       | - PublicCase (data/cases/) vs PrivateTruth (data/private/)   |
       +------------------------------+-------------------------------+
                                      |
                                      v
       +--------------------------------------------------------------+
       |                 Core Physics & Geometry Engine               |
       | - Primitives: DEPOSIT, COAT, PATTERN, ETCH, STRIP, CMP       |
       | - WorldState Buffer & Immutable Snapshot Snapshots           |
       | - Sole Authoritative Forward Entry Point: simulate()         |
       +--------------------------------------------------------------+
```

---

## 2. Layered Component Responsibilities

### 2.1 Core Process Engine (`src/silicon_csi/core/`)

The core engine models a 2D discrete cell grid in the x-z plane (origin at top-left, x horizontal, z vertical downwards):

- `materials.py`:
  - Defines the five canonical materials: `0=AIR`, `1=SI`, `2=OXIDE`, `3=METAL`, `4=RESIST`.
  - Defines locked RGB rendering palette and human-readable names.
  - Implements fast uint8 material code validation.
- `state.py`:
  - `WorldState`: Mutable working grid buffer for in-place column operations during simulation.
  - `Snapshot`: Immutable deep-copied state produced at step boundaries. Freezes the NumPy array (`write=False`) and computes a deterministic `digest` formatted as `sha256:{hex}` covering `"{height}x{width}:"` and C-order bytes.
  - `create_initial_grid`: Generates baseline wafer state (AIR above `substrate_start_z`, SI below).
  - `surface_z`: Scans top-down to locate the first non-AIR cell per column.
- `geometry.py`:
  - Implements six atomic column-wise process primitives:
    - `deposit`: Non-conformal vertical material deposition above current surface.
    - `coat`: Specialized resist deposition across unshielded columns.
    - `pattern`: Lithographic mask opening with shift and width adjustments.
    - `strip`: Complete selective removal of resist.
    - `etch`: Directional dry etch removing target material from unshielded columns.
    - `cmp`: Planarization cut setting target materials to AIR for all $z < stop\_z$.
  - Enforces preflight geometry invariant checks (raises `GeometryError` on out-of-bounds or boundary penetration; no silent clipping).
- `steps.py`:
  - Typed dispatch mechanism converting validated Pydantic step models into core geometry operations.
- `simulator.py`:
  - Implements `simulate(recipe, config=None, overrides=None) -> SimulationResult`.
  - Serves as the sole authoritative forward simulator for the entire application.
  - Supports non-mutating step overrides via `StepOverride` for injecting faults or counterfactual interventions.

### 2.2 Case Generation & Schema Contract (`src/silicon_csi/cases/`)

- `schema.py`:
  - Strict Pydantic models with `extra="forbid"`:
    - `Recipe`, `Step` variants (`InitStep`, `DepositStep`, `CoatStep`, `PatternStep`, `EtchStep`, `StripStep`, `CmpStep`).
    - `FaultSpec`: Parameterized fault injection model (`MASK_SHIFT`, `OVERETCH`, `UNDERDEPOSIT`, `PARTICLE_BLOCK`).
    - `PublicCase`: Case metadata, grid dimensions, recipe hash, allowed probes, inspection budget. Strictly forbids ground-truth fields.
    - `PrivateTruth`: Case seed, injected fault type, step, parameters, and golden digests.
    - `CaseBundle`: Pairs `PublicCase` with `PrivateTruth`.
- `recipes.py`:
  - Validates and loads nominal JSON recipe specifications (e.g., `recipes/via_basic_v1.json`).
- `generator.py`:
  - Generates synthetic cases deterministically from a master seed using `np.random.SeedSequence` with three independent child PRNG streams:
    1. Process disturbance stream (surface roughness / microscopic variance).
    2. Fault parameter stream (fault dimensions, location, and magnitude).
    3. Observation noise stream (label flip and height measurement noise).
  - Evaluates noise-free candidate identifiability, stamping each case with an `identifiability_tag` (`identifiable`, `nonidentifiable`, or `requires_validation`).
- `storage.py`:
  - Manages separated physical storage:
    - `data/cases/<case_id>/`: Public case manifest, downsampled image, published probes.
    - `data/private/<case_id>/`: Encapsulated private truth file.

### 2.3 Forensics & Diagnostics Layer (`src/silicon_csi/diagnostics/`)

- `infer.py`:
  - `enumerate_hypotheses`: Exhaustively generates candidate hypotheses for the via process:
    - $H_0$: Nominal process (no fault).
    - $H_{mask\_shift}$: Lateral photolithography shifts on S03.
    - $H_{overetch}$: Excessive etch durations on S04.
    - $H_{underdeposit}$: Incomplete dielectric deposition on S01.
    - $H_{particle\_block}$: Parasitic masking particles on S04.
  - `diagnose`: Computes negative log-likelihood across public cross-section observations and height probes under candidate simulation. Produces ranked `DiagnosisReport` with losses and softmax relative weights.
- `probes.py`:
  - `ObservationService`: Controlled physical probe interface enforcing inspection budgets:
    - `WINDOW_SCAN`: Optical horizontal scan checking opening widths.
    - `HEIGHT_PROBE`: Stylus profilometry measuring vertical surface elevation.
    - `MATERIAL_PROBE`: Point spectroscopy identifying material at $(x, z)$.
  - `select_next_probe`: Active information-gain probe selector recommending high-divergence measurement coordinates.
- `counterfactual.py`:
  - `replay_counterfactual`: Evaluates a candidate root cause by simulating two worlds:
    1. **Candidate Anomaly World:** Replaying nominal recipe with hypothesized fault to verify observation fit.
    2. **Virtual Repaired World:** Replaying the recipe with the hypothesized fault removed/counteracted.
  - Measures residual `target_error` against nominal design target and `metal_iou` to prove causal sufficiency.

### 2.4 Independent Evaluation & Benchmarking (`src/silicon_csi/evaluation/`)

- `benchmark.py`:
  - Runs frozen benchmark splits (DEV seeds 0–199, VAL seeds 10000–10099, TEST seeds 20000–20099).
  - Evaluates four comparison methods:
    1. **H0 Null:** Trivial null predictor (always predicts no fault, zero cost).
    2. **B0 Random Prior:** Samples candidates from prior distribution.
    3. **B1 Image-Only:** Diagnoser with access only to noisy cross-section image (no height probes).
    4. **Full:** Complete Silicon CSI Bayesian diagnoser with active physical probing.
  - Computes paired differences and 1000-sample bootstrap 95% confidence intervals.
  - Verifies Section 11.4 Go/No-Go acceptance gates.
- `scorer.py`:
  - The single authorized entry point for accessing `PrivateTruth` to grade diagnosis reports upon case submission or during benchmark runs.

### 2.5 Visualization & Reporting (`src/silicon_csi/reporting/`)

- `plots.py`:
  - Renders 2D grids to PIL images and Plotly interactive figures using locked palette colors.
  - Strictly enforces the mandatory red watermark on all visual artifacts:
    `SIMULATED DATA / NOT A REAL MICROGRAPH`.
- `exporter.py`:
  - Exports simulation contact sheets, timeline JSON, and world coordinate CSVs.

### 2.6 User Interface & CLI

- `src/silicon_csi/ui/`:
  - Streamlit application modules: `Home` (case selection), `Timeline` (S00–S07 progression), `Compare` (nominal vs observed), and `Investigation` (active probes, hypothesis ranking, counterfactual view, truth reveal).
- `src/silicon_csi/cli.py`:
  - Unified CLI with 7 subcommands: `simulate`, `generate`, `dev-batch`, `diagnose`, `inspect`, `replay`, and `benchmark`.

---

## 3. Structural Guarantees & Safety Invariants

1. **Truth Firewall Invariant:**
   - Diagnostic code in `src/silicon_csi/diagnostics/` strictly never imports or references `PrivateTruth` or `data/private/`.
   - Enforced by static AST inspection tests in `tests/unit/test_truth_firewall.py`.
2. **Digest Immutability Invariant:**
   - Every `Snapshot` holds an immutable array with `flags.writeable = False`.
   - Modifying a snapshot raises `ValueError: assignment destination is read-only`.
   - Grid digests depend exclusively on grid height, width, and cell material bytes, eliminating platform or wall-clock non-determinism.
3. **PRNG Reproducibility Invariant:**
   - Cases generated from the same master seed and recipe are byte-for-byte identical across runs and operating systems.
4. **Frozen Benchmark Protection:**
   - Benchmarking against the TEST split (seeds 20000–20099) strictly requires `--config configs/frozen_v1.yaml` or `configs/bench_test.yaml`. Any configuration tampering, budget alteration, or seed subsetting is refused at startup.
