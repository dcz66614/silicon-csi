# Architecture

Status: P0 skeleton. The authoritative architecture contract is in
`docs/spec/Silicon_CSI_Engineering_Blueprint.md` sections 5 and 9.

Layer direction:

- `core` owns the single authoritative forward simulator.
- `cases` creates public cases and private truth.
- `diagnostics` may read `PublicCase` and observations only.
- `evaluation` is the only layer allowed to reveal `PrivateTruth`.
- `reporting` and the UI consume application results.
