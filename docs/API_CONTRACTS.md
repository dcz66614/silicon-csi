# API Contracts

Status: P0 schemas implemented; simulator and diagnosis APIs are pending.

The P0 schemas are defined in `src/silicon_csi/cases/schema.py` and
`src/silicon_csi/config.py`. They reject unknown fields, incompatible schema
versions, and invalid material or fault parameters.
