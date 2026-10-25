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
  - `overrides: Mapping[str, Step | StepOverride | FaultSpec] | FaultSpec | None`: Optional per-step replacements, or one `FaultSpec` applied to its step.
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
snapshot.step_id  # str | None ("S00" to "S07", or None for initial state)
snapshot.grid  # np.ndarray, shape (height, width), uint8, read-only
snapshot.digest  # "sha256:<lowercase_hex>"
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
  - `allowed_probes: tuple[str, ...]`: Permitted probe types.
  - `inspection_budget: int`: Maximum probe credit allowance. The default is 8.
  - `public_image_file: PublicRelativePath`: Relative path to downsampled cross-section PNG.
  - `published_observations_file: PublicRelativePath`: Relative path to public observations JSON.
- `PrivateTruth`:
  - `case_id: str`: Matches corresponding `PublicCase`.
  - `true_hypothesis: FaultSpec | None`: Injected fault, or `None` for a nominal case.
  - `master_seed: int`: Root PRNG seed.
  - `identifiability_tag: str`: `"identifiable"`, `"nonidentifiable"`, or `"requires_validation"`.
  - `golden_final_grid_sha256: str`: Digest of nominal golden result.
  - `faulty_final_grid_sha256: str`: Digest of simulated anomaly result.

### 2.2 Case Generation & Storage

```python
from pathlib import Path
import tempfile

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec
from silicon_csi.cases.storage import load_private_truth, load_public_case, save_case

recipe = load_recipe("recipes/via_basic_v1.json")
fault_spec = FaultSpec(
    step_id="S03",
    fault_type="MASK_SHIFT",
    parameters={"mask_shift": 4},
)
case_gen = generate_case(recipe, "EXAMPLE-001", 1, fault_spec)
assert case_gen.bundle.private_truth.true_hypothesis == fault_spec

with tempfile.TemporaryDirectory() as base:
    save_case(case_gen.bundle, case_gen.observations, base=base)
    pub = load_public_case("EXAMPLE-001", base=base)
    truth = load_private_truth("EXAMPLE-001", base=base)
    assert pub.case_id == "EXAMPLE-001"
    assert truth.true_hypothesis.parameters["mask_shift"] == 4
    assert (Path(base) / "data" / "cases" / "EXAMPLE-001" / "public.json").is_file()
```

---

## 3. Forensics & Diagnostics Layer

### 3.1 Hypothesis Enumeration & Diagnosis

```python
from silicon_csi.diagnostics.hypotheses import enumerate_hypotheses
from silicon_csi.diagnostics.infer import PublicObservations, diagnose

space = enumerate_hypotheses(recipe)
assert space.hypotheses

obs = PublicObservations(
    image=case_gen.observations.image,
    records=case_gen.observations.observations,
)
report = diagnose(case_gen.bundle.public_case, obs, max_simulations=300, recipe=recipe)
assert report.top_candidates
```

- **Returns:** `DiagnosisReport`
  - `case_id: str`: Case identifier.
  - `top_candidates: tuple[TopCandidate, ...]`: One to three candidates, lowest loss first.
  - `ambiguous: bool`: True when the top two losses are within one height cell.
  - `status: str`: `"ok"`, `"out_of_model"`, or `"undetermined"`.
  - `suggested_next_check`: Set only when `ambiguous` is true.
- `TopCandidate`:
  - `rank: int`: 1-based rank.
  - `fault_type: str`: `H0` or a fault family.
  - `step_id: str | None`: Step ID (`None` for `H0`).
  - `parameters: Mapping[str, int]`: Fault parameters.
  - `loss: float`: Ranking loss.
  - `relative_weight: float`: Uncalibrated model weight in `[0, 1]`.
  - `supporting_evidence: tuple[str, ...]`: Short evidence tags such as `image_fit`.

### 3.2 Controlled Probing Service (`ObservationService`)

```python
from silicon_csi.cases.observation import PROBE_COSTS, ObservationService
from silicon_csi.core.random import create_rng_streams
from silicon_csi.core.simulator import simulate

nominal = simulate(recipe)
public_case = case_gen.bundle.public_case
service = ObservationService(
    nominal.final_grid,
    public_case.observation_profile,
    public_case.inspection_budget,
    public_case.allowed_probes,
    create_rng_streams(1).observation,
)
record = service.request_probe("HEIGHT_PROBE", 10)
assert record.cost == PROBE_COSTS["HEIGHT_PROBE"]
assert service.remaining_budget == public_case.inspection_budget - record.cost
```

`case_gen.observations` is the service `generate_case` already built for the faulty grid. Diagnostics do not construct this object.

- Catalog costs in `PROBE_COSTS`:
  - `HEIGHT_PROBE`: 1. Returns the surface height at column $x$.
  - `MATERIAL_PROBE`: 1. Returns the material code at $(x, z)$.
  - `WINDOW_SCAN`: 2. Returns the material codes in a width-16 window centered at $x$.
- A probe that costs more than the remaining budget raises `ValueError: inspection budget exhausted`.

### 3.3 Counterfactual Virtual Repair

```python
from silicon_csi.diagnostics.counterfactual import hypothesis_from_mapping, replay_counterfactual

hyp = hypothesis_from_mapping(
    {"fault_type": "MASK_SHIFT", "step_id": "S03", "parameters": {"mask_shift": 4}}
)
cf_report = replay_counterfactual(
    case_gen.bundle.public_case,
    hyp,
    observations=obs,
    recipe=recipe,
)
assert cf_report.same_seed is True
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
  - `root_cause_supported: bool`: True when the candidate fits, beats the nominal fit, and repair lowers target error.

---

## 4. Application Service Layer (`silicon_csi.application`)

Unified stateful service mediating between UI / controllers and core libraries:

```python
import shutil
import tempfile
from pathlib import Path

from silicon_csi.application import (
    counterfactual_for_candidate,
    rank_candidates,
    reveal_conclusion,
    run_probe,
    start_investigation,
    submit_conclusion,
)
from silicon_csi.cases.storage import save_case

with tempfile.TemporaryDirectory() as base:
    recipe_dir = Path(base) / "recipes"
    recipe_dir.mkdir()
    shutil.copy("recipes/via_basic_v1.json", recipe_dir / "via_basic_v1.json")
    save_case(case_gen.bundle, case_gen.observations, base=base)
    inv = start_investigation("EXAMPLE-001", base=base)
    report = rank_candidates(inv)
    outcome = run_probe(inv, "HEIGHT_PROBE", 10)
    replay = counterfactual_for_candidate(inv, report.top_candidates[0])
    submitted = submit_conclusion(inv)
    revealed = reveal_conclusion(inv)

assert outcome["remaining"] == inv.budget - outcome["charged"]
assert submitted.case_id == "EXAMPLE-001"
assert replay.case_id == "EXAMPLE-001"
assert "true_fault" in revealed
assert "hit" in revealed
```

`rank_candidates` takes the open investigation and does not accept an `active` flag. `run_probe` returns one result dict. `submit_conclusion` locks the current ranking and returns that report. `reveal_conclusion` is refused until submit.

---

## 5. Evaluation Layer (`silicon_csi.evaluation`)

### 5.1 Benchmark Execution

```python
from silicon_csi.evaluation.benchmark import run_benchmark

summary = run_benchmark(
    "configs/bench_val.yaml",
    "data/results/val_report",
    overwrite=True,
)
```

- Scores `Full`, `B0`, and `B1` on the split named by the config. A TEST run also records the H0 null, which predicts no fault and does not simulate.
- Computes metrics per scored method: Top1, Top3, TypeAcc, StepAcc, ParamMAE, FalseAlarm, InspectCost, Runtime (`mean_elapsed_ms`), Brier score, ECE.
- Computes paired differences and 1000-sample bootstrap 95% confidence intervals. Top-1 and Top-3 hit counts also carry Wilson and exact Clopper-Pearson 95% intervals. A bootstrap interval of [1.00, 1.00] does not mean the true accuracy is 100%.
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
