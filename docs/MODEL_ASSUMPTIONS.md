# Model Assumptions

Status: P1 process kernel implemented (T03-T07). All images are synthetic.

Locked geometric assumptions from blueprint 6:

- 2D `grid[z, x]` cell grid with the origin at the top-left; `x` increases to
  the right and `z` increases downward. Images use this same full-grid range and
  never auto-crop or auto-rescale between frames.
- Five materials: `0=AIR`, `1=SI`, `2=OXIDE`, `3=METAL`, `4=RESIST`. One cell has
  exactly one material. Units are abstract cells (`simulation_units=cell`), not
  nanometres.
- The default world is 128 wide by 96 high with AIR at `z<64` and SI at
  `z>=64`.
- `surface_z[x]` is the first non-AIR row in a column, or the grid height for an
  empty column.
- `DEPOSIT` fills AIR cells vertically above each column's surface. It is not a
  conformal model and never overwrites a non-AIR cell. Insufficient headroom is
  an error, not a silent crop.
- `COAT` is `DEPOSIT(RESIST)` and requires no pre-existing RESIST.
- `PATTERN` shifts intervals in `x`, then removes the contiguous top RESIST run
  inside each opening. It has no diffraction or resist-kinetics model.
- `ETCH` starts at the surface of each unshielded column, removes at most
  `depth` cells whose material is listed as etchable, and stops at RESIST or any
  other non-target material. A RESIST surface shields the whole column.
- `STRIP` changes every RESIST cell to AIR and changes nothing else.
- `CMP` sets target materials to AIR for every cell with `z < stop_z`. It is an
  ideal geometric cut, not a polishing-rate model, and it can never target SI.
- `INIT` cannot be repeated or overridden. The initial state and the recipe
  simulation configuration must agree.

Snapshot and hash assumptions:

- `snapshots[0]` is the initial world; `snapshots[i]` is an immutable deep copy
  taken after step `i`. Stored history never aliases the working grid.
- A grid digest is `sha256:` plus the SHA-256 of `"{height}x{width}:"` followed
  by the C-order `uint8` material bytes. The digest includes the shape and does
  not depend on wall-clock time, UI order, or process-global state.

Known MVP limits: no crystallography, chemistry, dopants, diffraction, particle
transport, sidewall coverage, or real process rates. These are V2 topics, not
silent changes to the P1 engine.
