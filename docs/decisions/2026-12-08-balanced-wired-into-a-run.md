# Wiring `balanced` into a run

**Status:** decided 2026-12-08.

## Decision

`run_profile` plans `balanced` profiles instead of refusing them.

- `balance_across: worksheets`: each source is cut into the fewest sheets of at most `R_s` rows with
  counts differing by at most one, ordered by source then slice, and packed sequentially.
- `balance_across: workbooks`: `minimum_balanced_workbooks` picks `K`; workbook `k` holds the `k`-th
  contiguous share of every source, each share cut into sheets of at most `L` rows
  (`allocate_balanced_workbooks`). A source with fewer rows than `K` has no share in later
  workbooks; an empty source keeps its header-only sheet in the first.
- Every source is ordered globally by its sheet `sort` (`sort_arrangement`), source ordinal last.
- `{period_label}` renders `Data`, as the user chose. Fragments record `period_label: None`.

## Consequences

- The writer's per-source cursor needs no change: both modes emit each source's slices in
  increasing order across the plan.
- Sheets of one source in one workbook share a rendered name. `sheet_collision: suffix` resolves it;
  `error` refuses the profile, which the CLI reports per profile.
- The 150M-cell ceiling (backlog item 3) is still unenforced.
