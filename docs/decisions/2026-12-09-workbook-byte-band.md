# A soft byte band on each workbook

**Status:** decided 2026-12-09.

## Decision

`ProfileLimits` gains two required, nullable fields:

- `target_uncompressed_bytes_per_workbook`: the example configuration uses 3 GiB;
- `max_uncompressed_bytes_per_workbook`: the example configuration uses 4 GiB.

Both must be set, or both must be `null`; `null` turns the band off. The semantic validator refuses
a half-set band and a target above the ceiling.

`pqx-plan` stays free of `pqx-excel`. The pipeline prices each planned sheet with
`pqx_excel.size.estimate_sheet_bytes` over the rows that sheet will hold, walking a per-source
cursor exactly as the writer slices. It passes the estimates and a `ByteBudget` to the allocator.

- **Sequential allocation** (calendar, `balanced` worksheets) opens a new workbook when the current
  one has reached the target, or when the next sheet would carry it past the ceiling. The cell
  budget still applies.
- **A sheet over the ceiling on its own** goes to the next workbook and stays there alone.
- **The single-sheet shortcut** requires that the whole export also fits one banded workbook.
- **`balanced` workbooks**: `K` starts at `max(cell minimum, ceil(estimated total / target))`.
  It grows until the largest workbook is at or below the ceiling, or until `K` reaches the tallest
  source's row count.

## Alternatives rejected

- **One hard limit.** The user said a workbook between 3 and 4 GiB is where to start a new one,
  not a rule that it must stay under 3. A single limit would either waste the band or exceed it.
- **Optional fields with defaults.** A forgotten field and a deliberate "off" would be the same
  document; required-but-nullable writes the choice down, as `partition_column` does.
- **Refusing a sheet over the ceiling.** That would make a valid source unexportable. Splitting it
  by bytes would make `R_s` depend on data, not only on the cell budget.
- **Caching per-bucket costs in the sidecar.** Every run that plans already reads and converts each
  source, and pricing the converted frame is cheap next to that.

## Consequences

- Estimates are upper-biased, so a workbook tends to break early rather than late against the
  ceiling.
- Changing either field changes the resolved configuration hash, so existing exports rebuild.
- Nothing yet compares the written workbook's measured bytes with the estimate.
