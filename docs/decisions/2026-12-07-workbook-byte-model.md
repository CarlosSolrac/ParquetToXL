# Price a workbook in bytes before writing it

## Decision

`pqx_excel.size` estimates the uncompressed bytes of a worksheet from per-column statistics, so a
planner can honour a byte target (and replace the unenforced 150M-cell ceiling) without writing a
workbook to find out. Step 1 of the plan: the model and its calibration. Nothing plans against it
yet; the sidecar field, the `ProfileLimits` field and the planner changes are separate steps.

## Why bytes, not cells

`gates/gate_byte_model.py` measures marginal bytes through the production writer. A number costs
28-41 bytes, a date 38, a datetime 49, a time 56, and a text cell `48 + its escaped UTF-8 length`
(a 1,000-byte string costs 1,048). Every row adds 16 bytes plus the digits of its row number, and
every cell reference carries those digits and the column letters again. A cell count cannot
express a 40x spread between columns.

## How it stays fast

Text is measured from byte lengths Polars already holds (`len_bytes`, `count_matches`), with no
string allocation. Numbers are priced from the mean text length of a strided sample of at most
100,000 values. Temporal cells are constants. Measured: 5M rows x 4 columns in about 0.35 s.
`ColumnCost` values are additive, so a later step can store them per bucket and price any sheet
from bucket totals without reading a row.

## Bias

The model is upper-biased where exactness is costly: temporal values at their longest text, and a
fixed workbook overhead rounded up. Tests assert estimate/actual in `[1.0, 1.10]` for a frame of
every converted dtype. Not modelled: control characters XML escapes beyond `& < >`; and
`DEDUPE_STRINGS=True`, which would make the model overestimate repeated text.

## Remaining

The post-write check against the measured `uncompressed_bytes`; the sidecar field for per-bucket
costs, which is not yet justified (see below). Built since: `balanced` wiring with the `Data` label
(`2026-12-08-balanced-wired-into-a-run.md`), and the byte band in `ProfileLimits` with planner
enforcement (`2026-12-09-workbook-byte-band.md`). A per-source bytes ceiling was folded into the
band: a sheet is bounded by cells, and the band only decides where workbooks break.

A per-bucket cost cache in the sidecar saves nothing today: every run that plans reads and converts
each source in full, and pricing the converted frame costs a fraction of that read. It earns its
place only if a plan-without-read path is ever built.
