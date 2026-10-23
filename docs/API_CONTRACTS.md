# API Contracts

Status: P1 process kernel implemented (T03-T07). P0 schemas and the forward
engine are available; case generation, diagnosis, CLI, and UI are pending.

## Core process engine

```python
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.core.simulator import StepOverride, simulate

recipe = load_recipe("recipes/via_basic_v1.json")
result = simulate(recipe)  # config defaults to recipe.simulation
result.snapshots[0]  # initial world, step_index 0
result.snapshots[i]  # immutable copy after step i
result.final_grid  # read-only uint8 (height, width)
result.final_digest  # "sha256:<64 lowercase hex>"
```

Contract details:

- `simulate(recipe, config=None, overrides=None) -> SimulationResult` is the
  only authoritative forward entry point.
- An explicit `config` must equal `recipe.simulation`; a mismatch raises
  `ValueError`.
- `overrides` maps an existing non-INIT `step_id` to a validated replacement
  step or `StepOverride(step=..., blocked_columns=...)`. `blocked_columns` is
  valid only for ETCH. Overrides never mutate the recipe.
- Each `Snapshot` copies and write-protects its grid and stores a deterministic
  `digest`. `SimulationResult.step_types` aligns with `snapshots[1:]`.
- Geometry errors raise `silicon_csi.core.geometry.GeometryError`, a
  `ValueError` subclass. Nothing silently clips an invalid horizontal or
  top-boundary operation.

## Reporting

```python
from silicon_csi.reporting.exporter import export_simulation

manifest = export_simulation(result, "data/results/golden")
manifest.final_png  # fixed-scale final frame
manifest.timeline_png  # contact sheet of every snapshot
manifest.timeline_json  # recipe, config, digests, coordinates, watermark
```

Every PNG carries `SIMULATED DATA / NOT A REAL MICROGRAPH`. Without
`overwrite=True`, existing targets receive a `-v2`, `-v3`, ... suffix.

## Validation schemas

`src/silicon_csi/cases/schema.py` and `src/silicon_csi/config.py` remain strict:
unknown fields, incompatible schema versions, invalid material or fault
parameters, unsafe output paths, and malformed digests are rejected. A
`PublicCase` cannot carry `true_hypothesis` or `master_seed`.
