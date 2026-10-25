# Redacted benchmark summaries

These files are the committed record of the local benchmark reports. A clean clone does not contain `data/results/`.

| File | Source report | Split |
| --- | --- | --- |
| `test_v2.json` | `data/results/test_report/report.json` | TEST v2, commit `6e301a75007e626c18346a8c3a6e81565094b6e3` |
| `test_v1.json` | `data/results/test_report_v1/report.json` | TEST v1, commit `a6bad30a3975bfe38f12d393720555eb77b83e99` |
| `val.json` | `data/results/val_report/report.json` | VAL, commit `6e301a75007e626c18346a8c3a6e81565094b6e3` |

`scripts/make_demo.py` reads `test_v2.json` for the benchmark slide. The GIF and PNG files under `assets/` are demo images built from real run data. They are not Streamlit captures.

## How the files were produced

The script reads the three gitignored `report.json` files and writes this directory. It does not rerun TEST, VAL, or any diagnosis.

```powershell
$env:PYTHONPATH = "$PWD\src"
python scripts/export_redacted_results.py
```

Kept fields are summary metrics, baselines, paired differences, the frozen-config pointer and seed range, the runtime environment, and the commit. Confusion counts stay because they are aggregates.

Dropped fields are the per-case rows and the seed list. That removes per-case seed, category, true type, and identifiability tag. `full_top1_misses` is replaced by `full_top1_miss_count`.

Wilson and exact Clopper-Pearson 95% intervals are computed at export time by `binomial_ci` from the hit counts already stored in each report. The bootstrap `low` and `high` values are copied unchanged. A bootstrap interval of [1.00, 1.00] does not mean the true accuracy is 100%.

The source reports on this machine were not modified.
