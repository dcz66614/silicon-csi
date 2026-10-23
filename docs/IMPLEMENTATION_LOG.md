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
