# Implementation Log

Each entry records changed files, commands, real test output, invariants proven,
and any deviations from the blueprint.

## P0 / T01-T02 / 2026-10-23

### Changed files

- Repository skeleton per blueprint 9.1: `app.py`, `src/silicon_csi/**`,
  `configs/*.yaml`, `data/**`, `recipes/`, `scripts/*`, `tests/**`,
  `assets/`, `.github/workflows/tests.yml`.
- `pyproject.toml`: Python `>=3.11,<3.13`; runtime dependencies numpy, scipy,
  pydantic, streamlit, plotly, Pillow, PyYAML; dev dependencies pytest and ruff.
- `.gitignore`: virtualenv, caches, build output, and generated `data/**`.
- `README.md`, `LICENSE` placeholder (license selection still pending).
- `docs/SOURCE_PROVENANCE.md`: empty table header only, per P0 scope.
- `docs/IMPLEMENTATION_LOG.md`, plus placeholder architecture/model/API/
  benchmark/user-guide documents.
- T02 schemas: `src/silicon_csi/config.py` (`SimulationConfig`) and
  `src/silicon_csi/cases/schema.py` (`Recipe`, `Step` variants, `FaultSpec`,
  `ObservationProfile`, `PublicCase`, `PrivateTruth`).
- `src/silicon_csi/cases/recipes.py`: strict recipe JSON loader.
- T02 tests: `tests/unit/test_schema.py`.

### Commands and real results

```powershell
uv lock
# Resolved 51 packages in 387ms

uv sync --python 3.11 --extra dev
# Using CPython 3.11.15, installed 49 packages, built silicon-csi 0.1.0

.\.venv\Scripts\python.exe -m pytest -q
# 130 passed in 0.22s

.\.venv\Scripts\python.exe -m ruff check .
# All checks passed!

.\.venv\Scripts\python.exe -m ruff format --check .
# 57 files already formatted

.\.venv\Scripts\python.exe -m silicon_csi.cli --help
# usage: python -m silicon_csi.cli [-h]
```

Environment: Python 3.11.15, pydantic 2.14.1, numpy 2.4.6, scipy 1.17.1,
streamlit 1.66.1. Lock file: `uv.lock` (170,661 bytes). No `requirements.lock`
is maintained, per the blueprint rule to keep exactly one lock file.

### Invariants proven by tests

- Unknown fields are rejected on every schema, so `PublicCase` cannot carry
  `true_hypothesis` or `master_seed`.
- `SimulationConfig` is frozen and rejects invalid grid and substrate values.
- All seven step types validate; invalid materials, thicknesses, intervals,
  protected CMP targets, and step ids are rejected.
- `Recipe` requires exactly one leading `INIT`, unique step ids, at most 12
  steps, an `INIT`/`substrate_start_z` match, in-bounds PATTERN intervals after
  `mask_shift`, and `CMP.stop_z` within the grid height.
- `FaultSpec` enforces the locked fault/parameter spaces and rejects
  type/step mismatches through `validate_against_recipe`.
- `PublicCase` and `PrivateTruth` round-trip through JSON and reject absolute
  or `..` output paths, malformed `sha256:` digests, and incompatible
  `schema_version` values.

### Positive and negative evidence

- Positive: the blueprint 6.5 golden recipe validates as an 8-step `Recipe`.
- Negative: a public case with a `true_hypothesis` field raises
  `ValidationError`; `UNDERDEPOSIT` on an OXIDE `DEPOSIT` step raises
  `ValueError`.

### Deviations from the blueprint

- `FaultSpec` uses the field name `fault_type`. Blueprint 6.6 writes the
  constructor as `FaultSpec(step_id, type, parameters)`, while sections 8.1 and
  9.2 use `fault_type` in JSON. The JSON-facing name was chosen for consistency
  and will be used by later tasks.
- Schema-level strictness was added where the blueprint only described engine
  behaviour: `CMP` rejects `SI` as a target material, `Recipe` requires an
  explicit `simulation` block, and PATTERN intervals must stay in bounds after
  `mask_shift`. These fail early instead of silently continuing.
- `SOURCE_PROVENANCE.md` intentionally contains only the table header because
  source reading was delegated to another agent for this P0 run.

### External code used

NONE.

### Next task

T03: material enum, grid state, initial state, snapshot deep copies, and colour
legend. Depends on T02 schemas.
## P1 / T03 / 2026-10-23

### Changed files

- `src/silicon_csi/core/materials.py`: locked `Material` codes, name/code
  conversion, fixed RGB palette, colour legend, and material-code validation.
- `src/silicon_csi/core/state.py`: `WorldState`, `Snapshot`, initial AIR/SI
  construction, grid validation, and blueprint 6.2 `surface_z` helpers.
- `tests/unit/test_materials.py`: 40 small tests for codes, palette, initial
  state, snapshot independence, read-only history, and surface scanning.

### Minimal runnable commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Real test result

```text
170 passed in 0.36s
All checks passed!
58 files already formatted
```

`tests/unit/test_materials.py` alone collects 40 tests.

### Positive and negative evidence

- Positive: `create_initial_grid(SimulationConfig())` yields `(96, 128)` uint8
  with AIR for `z<64` and SI for `z>=64`; `surface_z` returns `[2, 1, 3]` for a
  hand-built three-column grid.
- Negative: code `5` raises `ValueError: grid contains invalid material codes:
  [5]`; writing to `Snapshot.grid` raises `ValueError: assignment destination
  is read-only`; a boolean `step_index` is rejected.

### Deviations from the blueprint

- The blueprint table calls the state object `GridState` in T03 but section 5.2
  and the locked tree call it `WorldState`; `WorldState` is used and `Snapshot`
  is separate. No engine semantics changed.
- `WorldState` is a mutable working buffer with a `frozen` `Snapshot` boundary,
  matching blueprint 5.2 ("mutable for efficiency, cached snapshots deep-copied").

### External code used

NONE. Palette values are project-local choices; the blueprint does not lock RGB
numbers, only that the table is fixed.

### Next task

T04: DEPOSIT, COAT, PATTERN, STRIP.
## P1 / T04 / 2026-10-23

### Changed files

- `src/silicon_csi/core/geometry.py`: `GeometryError`, column-wise `deposit()`,
  `coat()`, `pattern()`, and `strip()` with atomic preflight validation.
- `src/silicon_csi/core/steps.py`: typed dispatch from validated step models to
  the four primitives; INIT remains simulator-owned.
- `tests/unit/test_steps.py`: 39 tests covering thickness, non-overwrite,
  RESIST shielding, opening preservation, mask shifts, truncation, and negative
  inputs.

### Minimal runnable commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Real test result

```text
209 passed in 0.35s
All checks passed!
58 files already formatted
```

`tests/unit/test_steps.py` alone collects 39 tests.

### Positive and negative evidence

- Positive: on a 12x8 grid with Si from `z=8`, `deposit(OXIDE, 3)` fills exactly
  `z=5..7` and leaves `z<5` AIR and `z>=8` SI. `pattern([(2,5)])` after a 3-cell
  coat clears RESIST only in columns 2..4 and leaves columns 0..1 and 5..7
  intact.
- Negative: a two-cell deposit on a column with one free AIR cell raises
  `GeometryError("...exceed the top boundary")` and the preflight leaves the
  entire grid byte-identical; zero-thickness coat and an out-of-bounds shifted
  opening are also rejected.

### Deviations from the blueprint

- `PATTERN` scans from each column's first non-AIR cell, then removes the
  contiguous RESIST run. Scanning literally from `z=0` would stop on the AIR
  cap and never open the coated recipe; blueprint 6.2 defines the surface as the
  first non-AIR cell, so this follows that definition.
- `COAT` rejects any pre-existing RESIST grid-wide, matching 6.3's "only on an
  initial surface with no other RESIST" wording.

### External code used

NONE.

### Next task

T05: ETCH, CMP, shielding, and boundary/protected-material tests.
## P1 / T05 / 2026-10-23

### Changed files

- `src/silicon_csi/core/geometry.py`: `etch()` with RESIST shielding, depth
  limiting, allowed lower-material overetch, and per-column blocking hook;
  `cmp_planar()` with strict `stop_z` bounds and a hard SI prohibition.
- `src/silicon_csi/core/steps.py`: ETCH and CMP dispatch, including the
  non-public `blocked_columns` hook reserved for T08 particle faults.
- `tests/unit/test_steps.py`: 74 tests total, adding depth, overetch,
  protection, boundary, blocked-column, and CMP tests.

### Minimal runnable commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Real test result

```text
244 passed in 0.35s
All checks passed!
58 files already formatted
```

`tests/unit/test_steps.py` alone collects 74 tests.

### Positive and negative evidence

- Positive: with OXIDE `z=10..13`, RESIST `z=8..9`, and opening columns 3..6,
  `etch([OXIDE, SI], 6)` clears OXIDE and then two SI cells (`z=14..15`) only in
  the opening; shielded columns keep OXIDE. `cmp_planar(stop_z=5)` removes METAL
  at `z=2..4` and leaves METAL at `z=6`.
- Negative: `cmp_planar(..., target_materials=[METAL, SI])` raises
  `GeometryError("target_materials must not include SI")`; ETCH depth `0` and a
  `stop_z` of `height+1` are rejected; a column whose surface is RESIST is not
  etched.

### Deviations from the blueprint

- ETCH clips at the bottom array edge when `depth` exceeds the remaining cells,
  because 6.3 says "at most `depth` cells". It never indexes past `H`; it does
  not silently clip horizontally or at the top.
- The public `etch()` signature has an optional `blocked_columns` argument. T05
  tests it directly; T08 will use it for `PARTICLE_BLOCK` without creating a
  second forward model.

### External code used

NONE.

### Next task

T06: the single `simulate()` entry point, per-step snapshots, and digests.
## P1 / T06 / 2026-10-23

### Changed files

- `src/silicon_csi/core/state.py`: deterministic shape-aware `grid_digest()`
  and a `Snapshot.digest` captured at construction.
- `src/silicon_csi/core/simulator.py`: the single `simulate()` entry point,
  `SimulationResult`, immutable per-step snapshots, and `StepOverride` (the
  future fault-injection boundary).
- `tests/unit/test_seed_replay.py`: 24 tests for snapshot counts, history
  isolation, digest repeatability, override immutability, and config checks.

### Minimal runnable commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Real test result

```text
268 passed in 0.45s
All checks passed!
58 files already formatted
```

`tests/unit/test_seed_replay.py` alone collects 24 tests.

### Positive and negative evidence

- Positive: two independent `simulate()` calls on the same 8-step recipe
  produce identical 9-snapshot digest tuples and identical final grids.
  `snapshots[0]` is the initial world, `snapshots[1]` is after INIT, and
  `snapshots[8]` is after S07.
- Negative: `simulate(recipe, config=SimulationConfig(width=64))` raises
  `ValueError("config must equal recipe.simulation...")`; writing to
  `result.final_grid` raises `ValueError: assignment destination is read-only`;
  an override key for an absent step is rejected before any grid mutation.

### Deviations from the blueprint

- Digests are `sha256:` hashes of `"{height}x{width}:" + C-order uint8 bytes`.
  The blueprint requires repeatability but does not lock a byte layout; the
  shape prefix prevents collisions between reshaped grids with equal byte
  strings.
- `simulate()` accepts `config=None` and additionally requires an explicit
  config to equal `recipe.simulation`. This avoids a split-brain world where
  PATTERN bounds were validated against a different width.
- `StepOverride.blocked_columns` is introduced in P1 to keep T08's particle
  fault inside `simulate()` instead of adding a second forward path.

### External code used

NONE.

### Next task

T07: `recipes/via_basic_v1.json`, golden geometry assertions, and PNG/timeline
export.
## P1 / T07 / 2026-10-23

### Changed files

- `recipes/via_basic_v1.json`: the blueprint 6.5 golden eight-step recipe.
- `src/silicon_csi/reporting/plots.py`: fixed-palette, fixed-scale grid
  rendering, the mandatory watermark, and timeline contact sheets.
- `src/silicon_csi/reporting/exporter.py`: final PNG, timeline PNG, JSON
  timeline, and non-overwrite version suffixes.
- `tests/integration/test_golden_recipe.py`: 17 golden geometry, digest, PNG,
  timeline, and negative-rendering tests.
- `assets/demo_images/via_basic_v1_final.png` and
  `via_basic_v1_timeline.png`: the first real exported artifacts.
- `README.md`, `app.py`, `docs/ARCHITECTURE.md`, `docs/API_CONTRACTS.md`,
  `docs/MODEL_ASSUMPTIONS.md`: status/API/assumption updates for P1.

### Minimal runnable commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -c "from silicon_csi.cases.recipes import load_recipe; from silicon_csi.core.simulator import simulate; from silicon_csi.reporting.exporter import export_simulation; r=load_recipe('recipes/via_basic_v1.json'); m=export_simulation(simulate(r), 'data/results/golden'); print(m.final_png, m.timeline_png, m.timeline_json)"
```

### Real test result

```text
285 passed in 0.86s
All checks passed!
58 files already formatted
```

`tests/integration/test_golden_recipe.py` alone collects 17 tests.

### Positive and negative evidence

- Positive: the real gate command printed `snapshots 9`,
  `digest_equal True`,
  `digest sha256:8bedffb65e6d2bab45bfabc809bf54f020b44117f2c0ac89a2dbcfe59afa37f0`,
  `shape_dtype (96, 128) uint8`,
  `metal_bounds [52, 48] [63, 79] metal_cells 384`, `si_intact True`,
  `no_resist True`, and counts
  `AIR=6656, SI=4096, OXIDE=1152, METAL=384, RESIST=0`.
- Export artifacts: `final.png` 4,911 bytes, `timeline.png` 15,555 bytes,
  `timeline.json` 2,248 bytes, all under `data/results/golden/`; the two PNGs
  were copied to `assets/demo_images/`. SHA-256 of `final.png` is
  `63CBB1F47B5A411BA905EB2754054E15D6F0107FDE141B8458EBE067870A5172`.
- Negative: rendering a grid containing material code `5` raises
  `ValueError: grid contains invalid material codes: [5]`; exporting twice
  without overwrite writes `final-v2.png`, `timeline-v2.png`, and
  `timeline-v2.json` instead of overwriting.

### Deviations from the blueprint

NONE. The extra `timeline.json` is a manifest for the exported timeline; it
contains only public recipe/config/snapshot metadata, never fault truth.

### External code used

NONE. Rendering uses the already-declared Pillow dependency; no external code
was copied.

### Next task

P1 Gate review, then P2 / T08: four `FaultSpec` overrides that reuse
`simulate()` and leave the source recipe unchanged.