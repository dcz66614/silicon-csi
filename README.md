# Silicon CSI

Silicon CSI is a local, CPU-only teaching and research prototype for simulated
semiconductor process forensics. It combines a 2D x-z process simulator, hidden
single-fault case generation, limited noisy observations, and counterfactual
replay. Every image produced by this project is synthetic.

> **SIMULATED DATA / NOT A REAL MICROGRAPH**
>
> This project does not predict real wafer yield, real nanometre dimensions, or
> industrial manufacturability. Geometry is expressed in abstract grid cells.

## Status

P1 process kernel. The repository skeleton, strict schemas, material/state
model, seven deterministic process steps, the single `simulate()` entry point,
immutable snapshots/digests, `recipes/via_basic_v1.json`, and PNG/timeline
export are implemented. Case generation, diagnostics, the CLI, and the full UI
are planned for later tasks in the engineering blueprint.

## Requirements

- Windows 10/11
- Python 3.11 or 3.12 (3.11 recommended)
- `uv` for the locked development environment

## Setup

```powershell
uv sync --extra dev
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

## Run the placeholder UI

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The UI is only a P0 placeholder until the investigation workflow is implemented.

## Layout

The authoritative directory contract is in
`docs/spec/Silicon_CSI_Engineering_Blueprint.md` section 9.1. Source code lives
under `src/silicon_csi`; tests live under `tests`.

## Security and truth isolation

`PublicCase` and `PrivateTruth` are separate schemas. Diagnostic code must never
import or read private truth. See the blueprint sections 5, 7, and 17.

## License

License selection is pending. See `LICENSE`.
