# Measure Excel opening text-heavy workbooks

The user proposed a 6-8 GiB uncompressed workbook limit as a way to fit Excel on a 16 GiB
computer. The two experiments below do **not** establish such a limit: neither workbook finished
opening before the agreed system-memory safety floor was reached.

## User-selected target

On 2026-12-06, the user selected **3 GiB (3,221,225,472 bytes) of uncompressed ZIP member
data per workbook** as the target. This is a target, not a proven Excel memory limit or a
guarantee that a workbook opens on a 16 GiB computer. The pipeline records uncompressed bytes
after writing; it does not plan, split, warn, or refuse workbooks against this target.

The user reported that opening the 8.273 GiB sample reached 22 GB of memory and the
5.026 GiB sample used 17.8 GB. These are user observations; the exact memory metric and
measurement conditions were not recorded. A 3.015 GiB sample was generated for the user to
open, but no memory result for that sample has been reported.

## Fixture and environment

The fixture uses the project's `rustpy_xlsxwriter` engine with autofit and string deduplication
disabled, matching the workbook writer. Each row has an integer, a floating-point number, one
short repeated string, and a distinct string containing a 1024-character repeated suffix.
This intentionally text-heavy synthetic dataset is not a representative sample of production
files and is highly compressible. Worksheets contain 900,000 data rows each.

Measurements were taken on 2026-12-04 using 64-bit Excel 16.0.20527.20194 on Windows, with
31.95 GiB installed RAM. The user set a 20 GiB Excel-process limit and a 4 GiB minimum
available-system-memory floor. The monitoring process sampled free memory and Excel private
bytes; working set is the process high-water mark as observed at the last sample. Sampling
cannot guarantee the floor is never briefly crossed. The machine was shared and was not a
16 GiB environment.

| Uncompressed bytes | Compressed bytes | Rows / sheets | Excel peak working set | Sampled peak private bytes | Result |
| --- | --- | --- | --- | --- | --- |
| 6,661,132,962 (6.204 GiB) | 159,405,572 | 5,400,000 / 6 | 10,194,640,896 (9.494 GiB) | 10,551,205,888 (9.827 GiB) | Stopped after 94.30 seconds when available RAM fell to 4,283,187,200 bytes (3.989 GiB) |
| 8,882,657,358 (8.273 GiB) | 212,541,718 | 7,200,000 / 8 | 9,885,224,960 (9.206 GiB) | 10,236,932,096 (9.534 GiB) | Stopped after 83.58 seconds when available RAM fell to 4,287,180,800 bytes (3.993 GiB) |

Both memory figures are **lower bounds reached before opening completed**, not peak memory for a
successfully opened workbook. Do not compare the two as completed workloads or claim the 8 GiB
case is cheaper. An initial 6 GiB attempt stopped because the monitor's 32-bit accumulator
overflowed above 2 GiB; its data was discarded, the accumulator was corrected to 64 bits, and
the recorded attempt above was rerun.

A separate 10,000-row smoke workbook opened successfully, with 12,193,630 uncompressed bytes,
445,857,792 bytes peak working set, and 305,160,192 bytes sampled peak private memory. It proves
the automation path worked, not that large workbooks would open.

## Reproduction

Run on Windows from the repository root, with a writable scratch directory and a dedicated
Excel instance. Files must not already exist. These experiments can consume substantial CPU,
memory, disk space and time; choose limits appropriate for the host.

```powershell
& .\gates\gate_excel_generate_guarded.ps1 -Workbook <scratch>\six.xlsx -RowsPerSheet 900000 -Sheets 6 -MinFreeGiB 4
& .\gates\gate_excel_open_memory.ps1 -Workbook <scratch>\six.xlsx -MaxExcelGiB 20 -MinFreeGiB 4
& .\gates\gate_excel_generate_guarded.ps1 -Workbook <scratch>\eight.xlsx -RowsPerSheet 900000 -Sheets 8 -MinFreeGiB 4
& .\gates\gate_excel_open_memory.ps1 -Workbook <scratch>\eight.xlsx -MaxExcelGiB 20 -MinFreeGiB 4
```

The generator is exercised by `tests/test_excel_memory_fixture.py`; the opening gate checks
that it owns the Excel process before closing it. The generated workbooks are experiment data,
not checked into the repository.

Before treating the 3 GiB target as a 16 GiB safety rule, test completed opens on a dedicated
target environment with multiple realistic numeric/string distributions and repetitions. No
limit is enforced by this experiment.
