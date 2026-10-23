# Architecture

Status: P1 process kernel. The authoritative architecture contract is in
`docs/spec/Silicon_CSI_Engineering_Blueprint.md` sections 5 and 9.

Implemented now:

- `core/materials.py`: material codes and the fixed rendering palette.
- `core/state.py`: `WorldState`, immutable `Snapshot`, initial world, digests.
- `core/geometry.py`: deterministic column-wise process primitives.
- `core/steps.py`: typed dispatch from validated steps to primitives.
- `core/simulator.py`: the single `simulate()` entry, overrides, snapshots.
- `reporting/plots.py` and `reporting/exporter.py`: fixed-scale PNG and
  timeline export.

Still pending: `cases` generation/storage, `diagnostics`, `evaluation`, CLI,
and the Streamlit workbench.

Layer direction:

- `core` owns the single authoritative forward simulator.
- `cases` creates public cases and private truth.
- `diagnostics` may read `PublicCase` and observations only.
- `evaluation` is the only layer allowed to reveal `PrivateTruth`.
- `reporting` and the UI consume application results.
