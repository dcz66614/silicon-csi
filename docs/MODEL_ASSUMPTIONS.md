# Silicon CSI: Model Assumptions and Scientific Boundaries

Status: Stage P5 Complete — Release Candidate (v0.1.0-rc1)  
Reference Specification: `docs/spec/Silicon_CSI_Engineering_Blueprint.md` (Sections 6, 7, 14, 16)

---

## 1. Geometric and Spatial Assumptions

1. **Discrete 2D Cross-Sectional Grid:**
   - The simulation domain is represented as a 2D matrix `grid[z, x]`, where index `x` is horizontal (columns, left-to-right) and index `z` is vertical (rows, top-to-bottom, depth into the wafer).
   - Origin $(0, 0)$ is fixed at the top-left corner.
   - The default contact via world dimensions are locked at $128 \times 96$ cells ($\text{width} = 128$, $\text{height} = 96$).
2. **Dimensionless Abstract Grid Units:**
   - Units of distance and thickness are discrete cell counts (`simulation_units = cell`).
   - The model does not map directly to nanometres or physical feature pitches. All geometric operations operate on integral cell increments.
3. **Substrate Baseline:**
   - The silicon wafer substrate occupies all rows $z \ge substrate\_start\_z$ (default $z \ge 64$).
   - Rows $z < substrate\_start\_z$ initially contain ambient environment (`AIR`).
4. **Surface Profile (`surface_z`):**
   - The surface elevation for column $x$ is defined as the minimum row index $z$ such that $\text{grid}[z, x] \neq \text{AIR}$.
   - If an entire column consists of `AIR`, its surface index is formally defined as the grid height.

---

## 2. Material System Assumptions

The simulation supports exactly five mutually exclusive material codes:

| Code | Name | Physical Analog | Rendering Color (RGB) |
| --- | --- | --- | --- |
| `0` | `AIR` | Ambient vacuum / atmosphere | Dark Charcoal `(18, 22, 28)` |
| `1` | `SI` | Single-crystal silicon substrate | Indigo `(54, 84, 134)` |
| `2` | `OXIDE` | Silicon dioxide ($\text{SiO}_2$) dielectric | Slate Cyan `(127, 182, 196)` |
| `3` | `METAL` | Tungsten (W) / Aluminum (Al) plug | Amber Bronze `(235, 130, 60)` |
| `4` | `RESIST` | Organic photoresist mask | Plum Crimson `(190, 75, 110)` |

Assumptions:
- **Zero Phase Mixture:** Every cell contains exactly one pure material code (stored as `numpy.uint8`). There are no fractional volumes, mixed boundary elements, or chemical gradients.
- **Substrate Inviolability:** Silicon (`SI`) is permanent substrate material. It can never be targeted or removed by standard CMP operations.

---

## 3. Process Kinematics and Primitive Operations

Silicon CSI implements six discrete column-wise process primitives:

### 3.1 `DEPOSIT` (Vertical Column Fill)
- Adds a specified cell thickness of target material upwards from the existing surface in each column:
  $$\text{grid}[z, x] \leftarrow \text{material} \quad \text{for } z \in [\text{surface}_z[x] - \text{thickness}, \text{surface}_z[x])$$
- **Non-Conformal:** Deposition is purely vertical and unidirectional. There is zero sidewall coverage, zero shadowing, and zero precursor gas transport modeling.
- **Atomic Preflight:** If depositing material would violate the top boundary ($z < 0$), the entire operation fails atomically with `GeometryError`.

### 3.2 `COAT` (Resist Spin-Coating)
- A specialized application of `DEPOSIT` using `RESIST`.
- Invariant: Requires that the grid contains zero pre-existing resist cells across all columns prior to coating.

### 3.3 `PATTERN` (Lithographic Window Opening)
- Models ideal 1D photolithographic exposure and development.
- For each specified mask interval $[x_{\text{start}} + \text{shift}, x_{\text{end}} + \text{shift}]$, the continuous run of `RESIST` extending down from the surface is cleared to `AIR`.
- **Zero Optical Physics:** Does not compute Fresnel diffraction, aerial image intensity distributions, partial coherence, or photoactive compound diffusion. Mask edges are perfectly binary.

### 3.4 `ETCH` (Directional Reactive Ion Etching)
- For every unshielded column (columns where the top surface material is NOT `RESIST`):
  - Traverses downward from $\text{surface}_z[x]$, removing up to `depth` contiguous cells whose material matches the etch target list.
  - Halts immediately upon encountering any material not in the target list (e.g., stopping at the underlying substrate).
- **Infinite Selectivity:** Photoresist provides 100% etch resistance (zero resist erosion). Etch rate is infinite vertically and zero horizontally (ideal anisotropic profile with $90^\circ$ vertical sidewalls).

### 3.5 `STRIP` (Resist Ashing)
- Globally replaces every cell of `RESIST` with `AIR`.
- 100% selective: Perfectly preserves all underlying oxide, silicon, and metal without chemical degradation.

### 3.6 `CMP` (Chemical-Mechanical Planarization)
- Models ideal horizontal geometric planarization:
  $$\text{grid}[z, x] \leftarrow \text{AIR} \quad \forall z < \text{stop\_z} \text{ where } \text{grid}[z, x] \in \text{target\_materials}$$
- **Ideal Cutoff:** Zero dishing over wide metal plugs, zero dielectric erosion, zero pattern-density dependence, and zero slurry kinetics.

---

## 4. Anomaly and Fault Injection Assumptions

1. **Single-Fault Axiom:**
   - In accordance with standard failure analysis (FA) baseline protocols, each abnormal case is generated by exactly one unintended deviation occurring at a single fabrication step.
2. **Four Modeled Fault Classes:**
   - **`MASK_SHIFT`:** Photolithography stepper alignment drift on S03. Mask openings are shifted laterally by $\Delta x \in [-12, +12]$ cells ($\Delta x \neq 0$).
   - **`OVERETCH`:** Extended plasma etch on S04. Etch depth exceeds nominal thickness by $\Delta d \in [1, 16]$ cells, piercing into the underlying silicon substrate.
   - **`UNDERDEPOSIT`:** Dielectric PECVD deposition shortfall on S01. Oxide thickness is reduced by $\Delta t \in [1, 12]$ cells.
   - **`PARTICLE_BLOCK`:** Parasitic particulate contamination during S04 etch. A rectangular mask block of width $w \in [2, 10]$ cells centered at $x \in [48, 80]$ shields the oxide, preventing contact via opening.
3. **Nominal Null ($H_0$):**
   - Represents unperturbed fabrication where all steps execute with nominal recipe parameters.

---

## 5. Sensor Observation and Noise Assumptions

1. **Public Cross-Section Micrograph:**
   - Simulated scanning electron microscope (SEM) cross-section downsampled to the simulation grid.
   - Discrete label-flip noise: Each cell material code is randomly altered with probability $p = 0.02$ to simulate imaging artifacts and edge roughness.
2. **Surface Height Profile:**
   - Non-destructive profilometry scan measuring top surface elevation $z(x)$.
   - Perturbed by zero-mean Gaussian noise with standard deviation $\sigma = 1.0$ cell:
     $$\tilde{z}(x) = z_{\text{true}}(x) + \epsilon, \quad \epsilon \sim \mathcal{N}(0, 1.0)$$
3. **Controlled Probing Budget:**
   - Physical inspections carry non-zero resource costs (credit budget = 8.0 units). Probing is limited to enforce realistic industrial trade-offs between diagnosis confidence and metrology cost.

---

## 6. Causality and Counterfactual Validation Logic

Silicon CSI adheres strictly to the interventionist definition of causality (Pearl / arXiv:2406.08106):
- **Necessity:** A candidate hypothesis must provide high predictive likelihood against the observed anomaly in forward simulation.
- **Sufficiency:** Under common random numbers (CRN), intervening to remove or reverse the hypothesized fault in virtual simulation must restore the nominal target contact structure ($\text{TargetError} \approx 0.0, \text{MetalIoU} \approx 1.0$).
- Merely predicting the correct fault class is insufficient; the diagnoser must verify that the counterfactual trajectory closes the defect loop.

---

## 7. Scientific Boundaries and Limitations

1. **Not Industrial TCAD:**
   - Silicon CSI is not a replacement for continuum TCAD simulators (e.g., Synopsys Sentaurus, Silvaco Victory, or ViennaPS).
   - It does not solve partial differential equations (PDEs), Navier-Stokes fluid flows, level-set topography evolution, or kinetic Monte Carlo particle transport.
2. **No Electrical or Yield Predictions:**
   - The model does not compute transistor $I$-$V$ curves, parasitic contact resistances, gate leakage, or wafer die yield.
3. **Mandatory Disclaimer:**
   - All visual outputs, plots, and reports produced by this software are marked with:
     `SIMULATED DATA / NOT A REAL MICROGRAPH`.
   - The software is intended solely for algorithmic research, benchmark evaluation, and educational demonstration of failure analysis workflows.
