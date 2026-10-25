# Silicon CSI: API Contracts

Status: Stage P5 Complete — Release Candidate (v0.1.0-rc1)  
Reference Specification: `docs/spec/Silicon_CSI_Engineering_Blueprint.md` (Sections 6, 7, 8, 9, 11)

This document formalizes the public Python interfaces, data structures, and command-line contracts implemented across Silicon CSI.

---

## 1. Core Forward Process Engine

### 1.1 `simulate()` Entry Point

```python
from silicon_csi.core.simulator import StepOverride, simulate
from silicon_csi.cases.recipes import load_recipe

recipe = load_recipe("recipes/via_basic_v1.json")
result = simulate(recipe, config=None, overrides=None)
```

- **Arguments:**
  - `recipe: Recipe`: Validated nominal recipe specification.
  - `config: SimulationConfig | None`: Optional grid configuration. If provided, must match `recipe.simulation` identically; discrepancies raise `ValueError`.
  - `overrides: Mapping[str, Step | StepOverride] | None`: Optional mapping of step IDs to replacement steps or `StepOverride` instances.
- **Returns:** `SimulationResult`
  - `recipe_id: str`: Recipe identifier.
  - `config: SimulationConfig`: Frozen simulation configuration.
  - `snapshots: tuple[Snapshot, ...]`: Length $N+1$ sequence where `snapshots[0]` is the initial substrate and `snapshots[i]` is the world state following step $i$.
  - `final_grid: np.ndarray`: Read-only `uint8` 2D array of material codes.
  - `final_digest: str`: Cryptographic state hash (`sha256:<64 hex>`).
  - `step_types: tuple[str, ...]`: Process operation names for steps 1 through $N$.

### 1.2 `Snapshot` Contract

```python
snapshot = result.snapshots[i]
snapshot.step_index  # int (0 to N)
snapshot.step_id     # str | None ("S00" to "S07", or None for initial state)
snapshot.grid        # np.ndarray, shape (height, width), uint8, read-only
snapshot.digest      # "sha256:<lowercase_hex>"
```

- Modifying `snapshot.grid` raises `ValueError: assignment destination is read-only`.
- Digest is deterministic across platforms and runtimes:
  `sha256(f"{height}x{width}:".encode() + grid.tobytes())`.

---

## 2. Cases and Schemas

### 2.1 Recipe and Case Schemas (`src/silicon_csi/cases/schema.py`)

All models inherit from Pydantic `BaseModel` with `extra="forbid"`.

- `Recipe`:
  - `recipe_id: str`: Alphanumeric slug.
  - `simulation: SimulationConfig`: Grid dimensions (`width`, `height`, `substrate_start_z`, `seed`).
  - `steps: list[Step]`: Sequence of 1 to 12 steps, starting with `INIT`.
- `FaultSpec`:
  - `fault_type: str`: One of `{"MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"}`.
  - `step_id: str`: Identifier of the target step (must match step type).
  - `parameters: Mapping[str, Any]`: Read-only dictionary of fault parameters.
- `PublicCase`:
  - `case_id: str`: e.g., `"CASE-001"`, `"DEV-000"`, `"VAL-001"`, `"TEST-001"`.
  - `recipe_id: str`: Foreign key to nominal recipe.
  - `simulation: PublicSimulationConfig`: Carries `width`, `height`, `substrate_start_z`. (Seed field is strictly forbidden).
  - `allowed_probes: list[str]`: Permitted probe types.
  - `inspection_budget: float`: Maximum probe credit allowance.
  - `public_image_file: PublicRelativePath`: Relative path to downsampled cross-section PNG.
  - `published_observations_file: PublicRelativePath`: Relative path to public observations JSON.
- `PrivateTruth`:
  - `case_id: str`: Matches corresponding `PublicCase`.
  - `master_seed: int`: Root PRNG seed.
  - `fault_spec: FaultSpec | None`: Injected fault, or `None` for nominal cases.
  - `identifiability_tag: str`: `"identifiable"`, `"nonidentifiable"`, or `"requires_validation"`.
  - `golden_final_grid_sha256: str`: Digest of nominal golden result.
  - `faulty_final_grid_sha256: str`: Digest of simulated anomaly result.

### 2.2 Case Generation & Storage

```python
from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.storage import save_case, load_public_case, load_private_truth

# Generate deterministic case
case_gen = generate_case(recipe, case_id="CASE-001", seed=1, fault=fault_spec)

# Persist to disk
save_case(case_gen.bundle, case_gen.observations, base=".")

# Load public vs private halves
pub = load_public_case("CASE-001", base=".")
truth = load_private_truth("CASE-001", base=".")  # Allowed only by evaluation layer!
```

---

## 3. Forensics & Diagnostics Layer

### 3.1 Hypothesis Enumeration & Diagnosis

```python
from silicon_csi.diagnostics.infer import enumerate_hypotheses, diagnose, PublicObservations

# Enumerate all valid hypotheses for the nominal recipe
hypotheses = enumerate_hypotheses(recipe)

# Wrap public inputs
obs = PublicObservations(image=public_image_array, records=observation_records)

# Execute Bayesian ranking
report = diagnose(public_case, obs, max_simulations=300, recipe=recipe)
```

- **Returns:** `DiagnosisReport`
  - `case_id: str`: Case identifier.
  - `top_candidates: list[CandidateHypothesis]`: Sorted candidates (minimum 3).
  - `ambiguous: bool`: True if top candidates exhibit near-identical posterior loss ($\Delta < threshold$).
  - `out_of_model: bool`: True if best candidate fit loss exceeds anomaly threshold.
- `CandidateHypothesis`:
  - `rank: int`: 1-based rank.
  - `fault_type: str`: Fault category.
  - `step_id: str | None`: Step ID (`None` for $H_0$).
  - `parameters: Mapping[str, Any]`: Fault parameters.
  - `loss: float`: Negative log-likelihood fit score.
  - `relative_weight: float`: Softmax normalized posterior probability.
  - `supporting_evidence: list[str]`: Human-readable justification strings.

### 3.2 Controlled Probing Service (`ObservationService`)

```python
from silicon_csi.diagnostics.probes import ObservationService

service = ObservationService(public_case, true_grid, rng, budget=8.0)
record = service.request_probe("HEIGHT_PROBE", x=48)
```

- Supported probe types and costs:
  - `HEIGHT_PROBE`: Costs 2.0 credits. Returns surface height elevation $z$ at column $x$.
  - `WINDOW_SCAN`: Costs 3.0 credits. Returns opening width and boundaries.
  - `MATERIAL_PROBE`: Costs 1.0 credit. Returns discrete material code at coordinate $(x, z)$.
- Enforces remaining budget. Attempting a probe exceeding remaining budget raises `ValueError: insufficient budget`.

### 3.3 Counterfactual Virtual Repair

```python
from silicon_csi.diagnostics.counterfactual import replay_counterfactual, hypothesis_from_mapping

hyp = hypothesis_from_mapping({"fault_type": "MASK_SHIFT", "step_id": "S03", "parameters": {"mask_shift": 6}})
cf_report = replay_counterfactual(public_case, hyp, observations=obs, recipe=recipe)
```

- **Returns:** `CounterfactualReport`
  - `candidate_fault_world: SimulationResult`: World replayed with hypothesized fault.
  - `candidate_repaired_world: SimulationResult`: World replayed with fault removed/counteracted.
  - `design_target: SimulationResult`: Nominal golden target world.
  - `hypothesis_fit_loss: float`: Discrepancy between replayed anomaly and public observation.
  - `repair_target_error_before: float`: Mean absolute cell residual before repair.
  - `repair_target_error_after: float`: Residual error after virtual repair.
  - `delta_error: float`: Residual error improvement ($\text{before} - \text{after}$).
  - `defect_cells_before: int`, `defect_cells_after: int`: Number of mismatching cells.
  - `root_cause_supported: bool`: True if candidate fits anomaly AND repair eliminates defects.

---

## 4. Application Service Layer (`silicon_csi.application`)

Unified stateful service mediating between UI / controllers and core libraries:

```python
from silicon_csi.application import (
    start_investigation,
    rank_candidates,
    run_probe,
    counterfactual_for_candidate,
    submit_conclusion,
    reveal_conclusion,
)

# 1. Open case session
inv = start_investigation("CASE-001")

# 2. Rank candidates (passive or active)
report = rank_candidates(inv, active=False)

# 3. Request active probe
inv, record = run_probe(inv, probe="HEIGHT_PROBE", x=48)

# 4. Compute counterfactual replay for selected candidate
cf = counterfactual_for_candidate(inv, report.top_candidates[0])

# 5. Submit diagnosis conclusion
inv = submit_conclusion(inv, report.top_candidates[0])

# 6. Reveal ground truth (Only permitted after submission!)
reveal_data = reveal_conclusion(inv)
```

---

## 5. Evaluation Layer (`silicon_csi.evaluation`)

### 5.1 Benchmark Execution

```python
from silicon_csi.evaluation.benchmark import run_benchmark

summary = run_benchmark("configs/bench_val.yaml", out_dir="data/results/val_report", overwrite=True)
```

- Evaluates four methods simultaneously: `H0`, `B0`, `B1`, and `Full`.
- Computes metrics per method: Top1, Top3, TypeAcc, StepAcc, ParamMAE, FalseAlarm, InspectCost, Runtime (mean_elapsed_ms), Brier score, ECE.
- Computes paired differences and 1000-sample bootstrap 95% confidence intervals.
- Generates `report.json`, `report.md`, `cases.csv`, and `events.jsonl`.

---

## 6. Command-Line Interface (CLI)

Invoked via `python -m silicon_csi.cli <subcommand> [flags]`.

| Subcommand | Required Flags | Optional Flags | Description |
| --- | --- | --- | --- |
| `simulate` | `--recipe`, `--out` | `--overwrite` | Simulate recipe and export PNG, contact sheet, JSON, and CSV. |
| `generate` | `--seed`, `--difficulty`, `--out` | `--recipe`, `--overwrite` | Generate a single DEV case from seed and profile. |
| `dev-batch` | | `--out` | Generate the 50 standard DEV cases and write index summary. |
| `diagnose` | `--case-id`, `--out` | `--recipe`, `--base`, `--max-simulations`, `--active`, `--overwrite` | Run Bayesian hypothesis ranking and output `diagnosis.json`. |
| `inspect` | `--case-id`, `--probe`, `--x` | `--z`, `--recipe`, `--base`, `--out`, `--overwrite` | Request a physical probe through ObservationService. |
| `replay` | `--case-id`, `--hypothesis` | `--recipe`, `--base`, `--out`, `--overwrite` | Execute counterfactual replay and repair evaluation. |
| `benchmark` | `--config`, `--out` | `--overwrite` | Run multi-baseline benchmark evaluation. Refuses non-frozen TEST configs. |

### Standard Exit Codes
- `0`: Success.
- `2`: Input validation error, invalid command-line flags, or refused configuration.
- `5`: Unhandled internal runtime exception.
