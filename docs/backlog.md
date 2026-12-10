# Backlog — what is left, and what has already been decided about it

As of 2026-11-28. Every phase of `docs/export-pipeline-spec.md` is built. The latest full local
verification passed 1,741 tests over 3,317 statements at 100% statement and branch coverage.

Items 1–8 are not defects. Each is either a deliberate debt with a recorded reason, a decision
nobody has made yet, or a gate that needs infrastructure. Item 9 is the exception: defects found by
the 2026-10-08 design audit. Read the linked decision record before
starting one — the alternatives have usually been weighed already.

---

## 1. The per-row date decode — **done and merged**

Bucketing decoded one value at a time, so a forty-million-row source paid forty million Python
calls on the run's critical path.

**It was not solved the way this entry proposed.** The entry called for a Polars expression built
in `pqx-calendar` beside the scalar path. What shipped instead decodes the column's **distinct
values** through the existing scalar decoder — a date column repeats, so forty million rows hold a
few hundred distinct months. That satisfies the *intent* of `2026-09-15-phase-b.md` §4, one
statement of the century-window rule, more completely than the expression would have: there is no
second implementation at all, and no Polars dependency in `pqx-calendar`. Measured at 50x–80x over
two million rows.

The same work removed a defect found beside it: a source was converted for Excel **twice** per run,
once to describe it and once to hand the writer a frame, with the first conversion's frame thrown
away.

Full reasoning, including the reproduction of the Polars/`zoneinfo` disagreement that decides which
timestamp columns may be collapsed, is in `docs/decisions/2026-09-15-distinct-value-bucketing.md`.

Staging the converted frame to Parquet was investigated and deliberately not built — see item 3
for the measurements, and `docs/decisions/2026-09-16-lazy-frames.md` for the scope question it ran
into, which is now settled.

---

## 2. `balanced` planning — wired into a run; the cell ceiling (item 3) is not

Both `balance_across: worksheets` and `workbooks` now run. `plan_profile` branches on the
algorithm: `worksheets` cuts each source into `minimum_sheets(rows, R_s)` even sheets and packs them
sequentially; `workbooks` uses `allocate_balanced_workbooks`, which gives workbook `k` the `k`-th
contiguous share of every source. `observe_sources` orders each source globally by its sheet `sort`
(`sort_arrangement`) with no date.

Decided: balanced sheets render `{period_label}` as `Data` (no refusal, no new token), and fan-in
order is source then slice. Several sheets from one source share a name, so a balanced profile needs
`sheet_collision: suffix` or a template with `{sheet_index}`; `error` refuses it, per profile.

---

## 3. The 150M-cell ceiling is a proposal, not an enforcement

Gate 0d measured the global-sort memory curve and decided "`balanced` ships behind a per-source
cell ceiling". `docs/partitioning-spec.md` records it as a marked note and
`docs/decisions/2026-09-15-phase-0.md` §12 records the number. **Nothing enforces it.**
`ProfileLimits` has `max_data_rows_per_worksheet` and `max_cells_per_workbook` only.

Ships with item 2 — it is the `balanced` path that sorts globally, so the ceiling is unreachable
until that path exists. When you add it: a per-source field refused at planning, with a message
that quotes the measurement (150M cells ≈ 3.5 GiB on the measured mix; ~400M is the last shape that
survives 16 GB; 800M is OOM-killed).

The number itself is a judgement, not a measurement — it is the one item on this list worth
confirming with a human before coding.

### Staging the converted frame was investigated and not built

The obvious way to bound residency is to write each source's converted frame to Parquet in scratch
and have `_slices` read each sheet back, instead of holding `Observation.frame` from planning until
the last workbook is written. It was taken far enough to measure and to prove the properties it
needs, then stopped for two reasons.

**It bounds the write phase, not the peak.** The conversion *produces* the whole converted frame in
memory; staging happens after that. So the peak is unchanged, and what staging removes is holding
the frame *while also* building workbooks, across the long part of the run. Worth having, but it is
not what makes the ceiling reachable — bounding the peak needs a streaming conversion.

**Reading a sheet back by offset needs `pl.scan_parquet(...).slice(...)`, a lazy frame**, and
`docs/decisions/2026-09-16-lazy-frames.md` settled that the exclusion stands — on grounds that have
nothing to do with sorting, so the ambiguity that raised this twice is closed. Read it before
proposing a lazy read anywhere.

That record also names the eager alternative for this case: the plan, and therefore every sheet's
row count, is known before the writer needs a slice, so a staged file whose row groups are aligned
to planned sheets can be read a row group at a time with no lazy frame at all. `pyarrow` is already
in `uv.lock`. Unbuilt and unmeasured, and `row_group_size` in Polars is a single integer, so
per-sheet groups would likely need pyarrow's writer.

Measured resident cost of a converted frame, which is what any of this is trading against:

| Shape | bytes/cell | 150M cells | 400M cells |
| --- | --- | --- | --- |
| Narrow: 4 numeric-ish columns | 7.00 | 0.98 GiB | 2.61 GiB |
| Wide: 20 columns, 11 of free text | 25.40 | 3.55 GiB | 9.46 GiB |

The second row reproduces gate 0d's recorded "150M cells ≈ 3.5 GiB on the measured mix" almost
exactly, which is worth knowing: **the ceiling is a property of the column mix, not of the cell
count.** A narrow source is nowhere near it at 150M cells; a text-heavy one passes it well before.
A single number cannot express that, so a ceiling expressed in cells will be wrong in one direction
for most sources.

`packages/pqx-pipeline/tests/test_staged_parquet.py` already proves what the approach would need:
Parquet round-trips every dtype ToExcel emits, preserves row order, preserves the digest of each
positional slice, and `DataFrameHasherBinaryAggregateHash.combine` lets `expected_whole` be taken
over chunks so the whole frame is never resident for it. Those tests stand on their own.

---

## Workbook uncompressed-size target — planned against, not checked after writing

The user selected **3 GiB (3,221,225,472 bytes) of uncompressed ZIP member data per workbook**
as the target for Excel on a 16 GiB computer, with **4 GiB** as the ceiling of a soft band: a run
landing between the two starts a new workbook. Planning enforces the band from per-sheet estimates
(`pqx_excel.size`, `docs/decisions/2026-12-07-workbook-byte-model.md`,
`docs/decisions/2026-12-09-workbook-byte-band.md`). It remains unvalidated as a 16 GiB safety
guarantee; see `docs/decisions/2026-12-04-excel-open-memory.md`.

Left:

- **A post-write check.** Reports record the measured uncompressed bytes; nothing compares them with
  the estimate or warns when a written workbook exceeds the ceiling.
- **A sheet over the ceiling on its own** gets a workbook to itself and exceeds the band. Splitting
  such a sheet by bytes would change `R_s`, which the cell budget alone derives today.
- **The sidecar cost cache** is deferred: it saves nothing while every run reads every source.

---

## Hashing dominates a run — two passes switched off, more remain

Measured 2026-12-10 on one workstation, 5M rows × 7 columns (Int64, Float64, Int32, two text,
Date, Datetime):

| Step | Time |
| --- | --- |
| Read Parquet | 0.2 s |
| ToExcel conversion | 0.8 s |
| Hash the source frame | 51 s |
| Hash the converted frame | 59 s (about 6 s a column; the Datetime column 19 s) |
| `column_costs` over the whole frame | 0.84 s |
| `_sheet_bytes` over 8 sheets | 1.18 s |
| Write 500k rows to xlsx | 8.9 s (about 89 s projected for 5M) |

A full `run_profile` over 1M rows under cProfile took 192 s: **hashing about 85%** (five full
passes), the xlsx write about 10%, byte pricing 0.4 s. The hasher is pure Python per cell
(`xxh3_128_digest` in a loop over `encode_series`), about 10 s per million rows × 7 columns.

Where the five passes are, and what each feeds:

```text
 Parquet ──read──► frame ──#1 source hash──────────────► sidecar.source_columns_metadata  (nothing reads it)
                     │
                     └─ToExcel─► converted ──#2────────► sidecar ToExcel record  ◄── the whole-source proof
                                    │
                         arrange + slice
                                    │
                 ┌──────────────────┼───────────────────┐
                 ▼                  ▼                   ▼
            sheet frames ──#3──► Fragment.expected   #4 whole ──► SourceFragments.expected_whole (== #2)
                 │
              write xlsx ──read back──#5──► compared with #3; Σ#3 compared with #4
```

**Done (2026-12-10):** `HashPasses` switches #1, #3 and #4; production turns #1 and #4 off and
keeps #3. See `docs/decisions/2026-12-10-optional-hash-passes.md`.

Left:

- **A rebuild of the export alone still re-hashes every source** (#2), contrary to
  `export-pipeline-spec.md` § "The two markers are independent". Reusing a current sidecar's
  digest needs the run to trust that the staged bytes are the ones described — T1 and size match —
  which is what selection already decided.
- **The hasher itself.** Vectorising `encode_series` + xxh3 (a Polars plugin, or hashing Arrow
  buffers in batches) is the only change that shortens #2 and #5, the passes the proof needs.
- **`_sheet_bytes` runs twice** per balanced/banded plan (the shortcut check and the ordered path).
  0.4 s per million rows; not worth complicating until the hash passes are gone.

---

## 4. `pqx verify` cannot reach an Azure destination

`fast_excel_reader` and the Excel writers hand `str(path)` to libraries that open **local
filenames**. So `pqx verify` works against a local or SMB-mounted destination and fails against
`abfs://`. The spec already lists "re-verifying after publish" as out of scope for this reason; the
verb partially closes it, but only for filesystem destinations.

Two ways forward: give `fast_excel_reader` a remote read path (download to scratch and read, or a
real remote reader), or document the constraint in the verb's help text.

**The second is done** on `vectorised-bucketing`. `pqx --help` ends with an epilog naming it, which
is where it had to go: `cli.py` uses argparse with no subparsers, so the verb is one positional
constrained by `choices` and there is no per-verb help to hang it from. A test asserts the text is
there — the first in the repository to assert on help output.

While doing it: `CLAUDE.md` claimed "the Excel writers and `fast_excel_reader` ... say so", and
none of the three did. All three now carry the constraint in their own docstrings.

**The remote read path is untouched**, so the constraint is now stated rather than removed.

---

## 5. `--dry-run` does not print the delete set

`docs/export-pipeline-spec.md`'s negative checks ask for it. Computing a delete set needs the
manifest, which needs the plan, which needs the sources staged and read — the one thing `--dry-run`
promises not to do.

Options: let `--dry-run` stage and say so in its help; or have `plan` read the published manifest
and subtract, which gives the same answer without changing what a documented switch means. The
second is recommended. Today the workaround is `pqx plan`, which names every workbook a run would
produce — anything in the destination not in that list and not bookkeeping is what would go.

**A third option surfaced while working on item 1, and it is cheaper than either.**
`plan_calendar_sheets(shape, counts, partitioning, limits)` takes **no frame** — bucket counts plus
`SourceShape` are the entire input to planning. Both are small: a few hundred dict entries and four
numbers. Persisting them beside the export would let `plan` and `--dry-run` produce a full plan, and
therefore a delete set, **without reading a single source**. That removes the premise this item
rests on rather than working around it. Nobody has costed the staleness question it raises: a
persisted count set describes the sources as they were at some T2, so it needs the same freshness
rule the sidecars have.

Recorded in `docs/decisions/2026-09-15-phases-e-h.md`.

---

## 6. Gates 0e and 0f have never been run

| Gate | Question | Needs |
| --- | --- | --- |
| 0e | Is the scratch root tmpfs? What does `tempfile.gettempdir()` resolve to on the Spark image? Decides whether the free-space precheck is also a memory precheck, and what `default_scratch_root` should be | The Spark image |
| 0f | Azure round trip: `stat().st_mtime` on a blob, a small JSON read, an `.xlsx` copy up, a delete by listing, with production's credential path | Azure credentials |

**0f is the higher risk of the two.** The entire freshness rule rests on `adlfs` surfacing a usable
`st_mtime`; if it does not, `sidecar_stale` needs a different source of truth and that is a design
change, not a fix. Nothing built so far assumes an answer from either gate.

`gates/` holds the harnesses for 0a and 0d as a pattern to copy.

---

## 7. Never exercised against real infrastructure

Every test drives real Parquet and real workbooks through `tmp_path`. None has touched an SMB
share, a blob container, or the Spark image. The spec's end-to-end checklist and its six negative
checks each now have a verb — see the table at the end of
`docs/decisions/2026-09-15-phases-e-h.md` — but they have only ever been run locally.

---

## 8. Housekeeping

- Every package is at `0.1.0`. No tags, no release process, no CHANGELOG.
- `reports/` accumulates one set per run forever. Documented as the operator's to manage, but
  nothing prunes it, and nothing warns.
- ~~There is no `README.md`.~~ Written. `CLAUDE.md` remains the working rules; the README is the
  front door for a human, and points at the specs, the decision records and this file.
- On `vectorised-bucketing`, `ordered_by_bucket` and `extract_metadata_from_dataframe` have no
  caller left in the workspace — the run moved to `bucket_arrangement` and `describe_dataframe`.
  Both are kept and both say so in their own docstrings, because the fifty frozen tests written
  against them read as statements of behaviour, and rewriting those to gather and unpack by hand
  would bury that behind mechanism. Worth revisiting if a third entry point ever appears.

---

## 9. Defects found by the 2026-10-08 design audit

Two independent design audits (`docs/claude-design-evaluation-ParquetToXL.md` and
`docs/design-evaluation-2026-10-08.md`) surfaced these while reviewing design. Each is a behaviour
bug, not a design preference. **Confirmed** means the code was read and the claim holds at
`533c281`; **unconfirmed** means one audit's probe or reading found it and nobody has reproduced it
since. Each fix needs a failing test first.

### 9.1 Data refusals crash `pqx` and skip the remaining profiles — fixed

The original per-profile boundary at `pqx_pipeline/cli.py:461` caught
`(OwnershipError, StagingError, NotImplementedError, ValueError)`. Eight project exceptions derive
directly from `Exception`, so `IngestError`, `BucketingError`, `CalendarError` (and
`DateDecodeError`), `CapacityError`, and `PortableNameError` escape `main`: no refusal is printed,
no report is published, and the profiles after it never run. This contradicts the comment above
the loop ("each profile is refused on its own account") and `run_profile`'s "a failure is a value
here". `RunReport`'s `planning-failed` and `write-failed` outcomes are never produced.

Reproduced three ways: the Claude audit (a `20251399` value under `YYYYMMDD`), the second audit's
probe (an unreadable Parquet source), and `e2e/RESULTS.json`, whose `null_dates_refused` case exits
`-1` with `"escaped": "BucketingError: ..."`.

The audits agreed on the fix: one project base exception that every package's root subclasses,
caught once per profile, so the catch no longer includes bare `ValueError` (which also turned
programming errors into exit 3 without a traceback).

**Fixed:** `pqx_common.PqxError` is the shared base for all eight package roots, and the CLI catches
it once per profile while preserving the explicit `NotImplementedError` refusal for balanced
planning. Bare `ValueError` is no longer caught. A CLI regression test proves an unreadable Parquet
source refuses its own profile and the next valid profile still publishes.

### 9.2 The lease TTL can never expire a run, and every report says `0s` — fixed

The CLI now injects a clock and samples it at run start, after staging for the shared sidecar
timestamp, immediately before the lease-expiry check, and at run completion. A long run can now
exceed the lease TTL and is refused before reconciliation; reports record elapsed time instead of
always saying `0s`. `now=` still pins the clock for deterministic callers.

Regression tests use a stepping clock to prove both non-zero report duration and refusal when the
lease expires during a run.

### 9.3 `config_path` records the output directory — fixed

`Invocation.config_path` now reaches `run_profile`, and the published manifest and report record
the file path that was actually loaded. Direct runs with in-memory configurations record
`<in-memory>` rather than incorrectly claiming the output directory is the configuration path.

### 9.4 Descending greedy partitioning raises `CoverageError` — fixed

`_merged` built a merged span from the run's first and last groups, which are newest-first under
`period_order: descending`, so `CoverageSpan` refused it as running backwards. It now takes the
enclosing span with `CoverageSpan.over`, so ranges name the earlier endpoint first as
`docs/partitioning-spec.md:400–401` requires. Regression test:
`test_a_greedy_merge_under_descending_order_names_the_earlier_endpoint_first`.

`pqx_plan/partition.py:225` takes a group's coverage from the first and last groups' positional
endpoints, but the input can already be descending (`partition.py:303–308`). The second audit's
probe — ten rows each in January 2024 and January 2025, descending yearly greedy, capacity 100 —
raised `CoverageError`. `docs/partitioning-spec.md:400–401` requires the earlier endpoint first
regardless of sheet order. The e2e `by_month_descending` case passes, so the failure needs the
greedy grouping, not descending order alone.

### 9.5 A manifest mixing hasher versions raises instead of returning a verdict — fixed

`_reassembly` now catches the `ValueError` `combine` raises for records that disagree on hasher,
version or scope and returns an `unsupported-hasher` verdict, like every other judgement about a
manifest. Regression test: `test_a_manifest_mixing_hasher_versions_returns_a_verdict_rather_than_raising`.

`pqx_verify/fragments.py:142–146` returns `unsupported-hasher` for an unsupported fragment, but
`_reassembly` (`fragments.py:230`) then calls `combine`, whose mixed-version refusal escapes as
`ValueError` (`pqx_frame/hashing/binary_aggregate.py:169`). The second audit reproduced it with
versions 1 and 99. `docs/export-pipeline-spec.md:440–443` describes verification outcomes as
verdicts, so an internally inconsistent manifest should produce one.

### 9.6 Selection reads the sidecar beside the source, not from the configured directory — fixed

`select_profile` now passes the configured sidecar directory to `sidecar_stale`; source mtime
continues to come from the original source. A CLI acceptance test runs once with a configured
directory, then proves the next unchanged run finds the sidecar and does no work.

The clock and path-provenance choices are recorded in
`docs/decisions/2026-11-28-run-clock-and-path-provenance.md`.

---

## Explicitly out of scope — do not build these

From `docs/export-pipeline-spec.md`: a watcher or daemon, notifications, the web configuration
editor, row filters and column projection (they break the additive identity), `polars-xlsxwriter`
as a selectable writer, atomic publication and a true mutex (neither SMB nor Blob offers
compare-and-swap), report retention, nested dtypes, Excel formatting, `.xls`, lazy/streaming
frames.
