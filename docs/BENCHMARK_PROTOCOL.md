# Silicon CSI: Benchmark Protocol and Experimental Results

Status: Stage P5 Complete — Release Candidate (v0.1.0-rc1)  
Reference Specification: `docs/spec/Silicon_CSI_Engineering_Blueprint.md` (Sections 7.4, 11, 15)

---

## 1. Benchmark Protocol and Partition Isolation

To guarantee scientific validity and eliminate data leakage, Silicon CSI enforces a strict three-tier partition protocol using fixed PRNG seeds:

| Split | Seed Range | Size | Case ID Format | Ground Truth Access | Intended Purpose |
| --- | --- | --- | --- | --- | --- |
| **DEV** | 0 – 199 | 50 (Batch 0–49) | `DEV-000` .. `DEV-049` | Permitted for algorithm debugging | Initial hypothesis space design, unit testing |
| **VAL** | 10000 – 10099 | 100 | `VAL-001` .. `VAL-100` | Blind to diagnoser; revealed by evaluator | Hyperparameter tuning, freeze verification |
| **TEST** | 20000 – 20099 | 100 | `TEST-001` .. `TEST-100` | Blind to diagnoser; frozen evaluator | Final one-time acceptance evaluation |

### 1.1 Parameter Freezing (`configs/frozen_v1.yaml`)

All parameters were frozen at ticket T22 following the completion of VAL benchmarking:
- Grid Resolution: $128 \times 96$ cells
- Maximum Candidate Simulation Budget: 300
- Inspection Credit Budget: 8.0 units
- Image Observation Noise (Label Flip Rate): $p = 0.02$
- Height Profile Measurement Noise: $\sigma = 1.0$ cell
- Nominal Prior ($H_0$): $p_0 = 0.10$
- Out-of-Model Image Disagreement Threshold: 0.15
- Height Slack: 2.0 cells
- Ambiguous Posterior Gap Threshold: 1.0 height cell equivalent

**Refusal Policy:** Any benchmark execution targeting seeds 20000–20099 with modified parameters, custom seed ranges, or subsetting is rejected at startup with exit code 2.

---

## 2. Evaluation Methods and Metrics

### 2.1 Evaluated Methods

1. **H0 Null:** Trivial null predictor. Always predicts no fault and does not simulate. The TEST report records its accuracy and does not record a runtime.
2. **B0 Random Prior:** Samples candidates at random according to the category-balanced prior distribution.
3. **B1 Image-Only:** Evaluates candidate likelihoods using only the 2D cross-section public image (zero height profilometry or active inspection probes).
4. **Full (Silicon CSI):** The complete Bayesian diagnoser with cross-section likelihood, height profilometry, and active information-gain inspection probing.

### 2.2 Core Performance Metrics

- **Top-1 Accuracy:** Proportion of cases where the true fault matches rank-1 candidate (exact type, step, and parameters).
- **Top-3 Accuracy:** Proportion of cases where the true fault is within the top-3 ranked candidates.
- **Type Accuracy:** Proportion where the predicted fault type matches ground truth.
- **Step Accuracy:** Proportion of faulty cases where the predicted step ID matches ground truth.
- **Parameter MAE:** Mean absolute error of fault parameters across correct-type predictions.
- **False Alarm Rate:** Proportion of nominal cases incorrectly diagnosed as faulty.
- **Inspection Cost:** Mean, median, and quartiles of inspection credits consumed.
- **Runtime:** Mean simulation and ranking elapsed time in milliseconds per case.
- **Calibration:** Brier score and Expected Calibration Error (ECE).
- **Bootstrap 95% Confidence Intervals:** $B = 1000$ case-level bootstrap resamples with fixed seed `20261023`. A bootstrap interval of [1.00, 1.00] does not mean the true accuracy is 100%.
- **Binomial 95% Intervals:** Wilson and exact Clopper-Pearson intervals computed from the same hit counts. They are reported beside the bootstrap intervals. Paired differences stay on the case bootstrap.

---

## 3. Official Experimental Results (100-Case Frozen TEST Split)

### 3.1 Disclosure of TEST v1 and TEST v2 Executions

**TEST v2 is not a blind test.** TEST v1 had already been seen, and TEST v2 reused the same seeds (20000–20099). No diagnoser parameter was changed between the two runs. Matching Top-1 counts are not a second unseen trial.

**Scope of 100/100.** Full Top-1 is 100/100 only inside the synthetic distribution of the four known fault families (MASK_SHIFT, OVERETCH, UNDERDEPOSIT, PARTICLE_BLOCK). It is not a measurement of real wafers or of unseen fault families.

- **TEST v1** was executed once on 2026-10-25 at commit `a6bad30a...` before case-ID anonymization and identifiability tagging were implemented. The full local artifacts remain in `data/results/test_report_v1/` and are not committed. The redacted summary is `docs/results/test_v1.json`.
- Following T23 code review, the generator was updated to write opaque IDs (`TEST-001` .. `TEST-100`) and forward-compute `identifiability_tag` (`identifiable` vs `nonidentifiable`). No diagnoser logic, thresholds, priors, or frozen parameters were modified.
- **TEST v2** was then executed on 2026-10-25 at commit `6e301a75...` on the same 100 seeds. The full local artifacts remain in `data/results/test_report/` and are not committed. The redacted summary is `docs/results/test_v2.json`. VAL at the same commit is `docs/results/val.json`.

### 3.2 Main Performance Table (TEST v2, n=100)

Runtime Environment: AMD64, 13th Gen Intel Core i7-13650HX (20 logical cores), Windows 10.0.26200, Python 3.11.15. Total wall clock time: 312.5 s.

| Metric | H0 Null | B0 (Random Prior) | B1 (Image-Only) | Full (Silicon CSI) |
| --- | --- | --- | --- | --- |
| **Top-1 Accuracy** | 0.20 (20/100) [0.12, 0.28] | 0.04 (4/100) [0.01, 0.09] | 0.84 (84/100) [0.76, 0.91] | **1.00 (100/100) [1.00, 1.00]** |
| **Top-3 Accuracy** | 0.20 (20/100) [0.12, 0.28] | 0.16 (16/100) [0.09, 0.23] | **1.00 (100/100) [1.00, 1.00]** | **1.00 (100/100) [1.00, 1.00]** |
| **Type Accuracy** | 0.20 (20/100) | 0.21 (21/100) | **1.00 (100/100)** | **1.00 (100/100)** |
| **Step Accuracy** | N/A | 0.35 (28/80) | **1.00 (80/80)** | **1.00 (80/80)** |
| **Parameter MAE** | N/A | 4.74 (n=19) | 0.20 (n=80) | **0.00 (n=80)** |
| **False Alarm Rate** | 0.00 (0/20) | 0.90 (18/20) | **0.00 (0/20)** | **0.00 (0/20)** |
| **Inspect Cost (mean)** | 0.0 | 0.0 | 0.0 | 5.74 credits (median: 8.0) |
| **Runtime (mean/case)**| not recorded | 0.675 ms | 1449.97 ms | 1623.34 ms (1.623 s) |
| **Brier Score** | N/A | 0.0362 | 0.0650 | **0.0000** |
| **ECE** | N/A | 0.0042 | 0.0300 | **0.0000** |

The bracketed intervals above are bootstrap percentiles. Wilson and exact Clopper-Pearson 95% intervals from the same counts:

| Method | Top-1 Wilson | Top-1 Clopper-Pearson | Top-3 Wilson | Top-3 Clopper-Pearson |
| --- | --- | --- | --- | --- |
| **Full** | [0.9630, 1.0000] | [0.9638, 1.0000] | [0.9630, 1.0000] | [0.9638, 1.0000] |
| **B1** | [0.7558, 0.8990] | [0.7532, 0.9057] | [0.9630, 1.0000] | [0.9638, 1.0000] |
| **B0** | [0.0157, 0.0984] | [0.0110, 0.0993] | [0.1010, 0.2442] | [0.0943, 0.2468] |
| **H0** | [0.1334, 0.2888] | [0.1267, 0.2918] | [0.1334, 0.2888] | [0.1267, 0.2918] |

A bootstrap interval of [1.00, 1.00] does not mean the true accuracy is 100%. Every resample of an all-correct sample is also all correct, so the percentile interval collapses to a point. The Wilson lower bound for 100/100 is 0.9630 and the Clopper-Pearson lower bound is 0.9638.

*Note on TEST v1 comparison:* TEST v1 recorded the same Top-1 / Top-3 hit counts (Full 100/100, B1 84/100, B0 4/100, H0 20/100), so the binomial intervals above are the same. In v1, `identifiable_subset` had $n=0$ because identifiability tagging defaulted to `requires_validation`. In v2, forward identifiability tagged 74 cases as `identifiable` and 26 as `nonidentifiable`. Full was correct on 74/74 and 26/26. Those bootstrap intervals are both [1.00, 1.00]. The 74/74 Wilson interval is [0.9507, 1.0000] and the Clopper-Pearson interval is [0.9514, 1.0000]. The 26/26 Wilson interval is [0.8713, 1.0000] and the Clopper-Pearson interval is [0.8677, 1.0000].

### 3.3 Paired Difference Statistics (Left minus Right, n=100, 1000 Bootstrap CIs)

| Comparison | $\Delta$ Top-1 Accuracy [95% CI] | $\Delta$ Top-3 Accuracy [95% CI] | Statistical Significance |
| --- | --- | --- | --- |
| **Full − B0** | **+0.96 [+0.91, +0.99]** | **+0.84 [+0.77, +0.91]** | Top-1 interval excludes 0 |
| **Full − B1** | **+0.16 [+0.09, +0.24]** | 0.00 [0.00, 0.00] | Top-1 interval excludes 0 |
| **B1 − B0** | **+0.80 [+0.72, +0.88]** | **+0.84 [+0.77, +0.91]** | Top-1 interval excludes 0 |
| **Full − H0** | **+0.80 [+0.72, +0.88]** | **+0.80 [+0.72, +0.88]** | Top-1 interval excludes 0 |

### 3.4 In-Depth Error Analysis of B1 Baseline

The Full system achieved 100/100 Top-1 hits. Baseline B1 scored 84/100, suffering exactly 16 Top-1 errors:
- **UNDERDEPOSIT Misses (8 cases):** `TEST-014`, `TEST-019`, `TEST-029`, `TEST-044`, `TEST-049`, `TEST-059`, `TEST-064`, `TEST-079`.
- **PARTICLE_BLOCK Misses (8 cases):** `TEST-015`, `TEST-020`, `TEST-030`, `TEST-050`, `TEST-070`, `TEST-085`, `TEST-090`, `TEST-100`.

**Root Cause of B1 Misses:**
In all 16 cases, B1 correctly identified the defect category and the affected step ID (`TypeAcc` = 1.0, `StepAcc` = 1.0, `Top3` = 1.0), but misestimated the fault parameter by exactly 1.0 cell ($\text{ParamMAE} = 16 / 80 = 0.20$).
A 1-cell error in metal thickness or particle width is a small change on the downsampled public image. Full's mean inspection cost on this split is 5.74 credits, and Full's Top-1 is a hit on every one of these 16 rows. The case rows record `probe_cost_spent`. They do not record the probe column.

---

## 4. Blueprint Section 11.4 Acceptance Decision

| Gate | Blueprint Requirement | Observed TEST Result | Status |
| --- | --- | --- | --- |
| **Gate 1** | Full Top-1 $\ge 0.65$ | **1.000 (100/100)** | **PASSED** |
| **Gate 2** | Full Top-3 $\ge 0.80$ | **1.000 (100/100)** | **PASSED** |
| **Gate 3** | Full Top-1 above random B0 | **1.000 vs 0.040** (`top1_above_random_baseline`: true) | **PASSED** |
| **Gate 4** | Per-case runtime under 15 s | **mean 1.623 s; slowest Full case 2.679 s** | **PASSED** |

**Final Official Decision: GO**  
The system satisfies all engineering criteria for the Release Candidate (v0.1.0-rc1).
