# Record workbook bytes without scanning cells

The user requested a fast approximation of bytes written, prioritizing speed over accuracy, and
approved recording both compressed XLSX bytes and uncompressed ZIP bytes in workbook reports.

After the writer closes a local scratch workbook, read its size with `stat()` and sum `file_size`
from `ZipFile.infolist()`. This reads the central directory only: no ZIP member is opened or
decompressed, no values are scanned, and no distinct-value calculation is performed. Work is
proportional to the number of ZIP members, not the number of cells or expanded data bytes.

`file_bytes` includes the ZIP container overhead. `uncompressed_bytes` includes every member,
including worksheets, shared strings when present, styles and package metadata. These counts
describe the generated file, not Excel's RAM requirement or a guarantee that it opens on a 16 GB
computer. A calibrated RAM model and any capacity refusal based on bytes remain out of scope.

Record the counts in JSON, Markdown and HTML reports without changing manifests, digests or
planning. Keep report version 1 with optional nonnegative fields: existing version-1 reports still
load, and unknown historical counts render as `-`, not zero. Older readers that reject new fields
must be updated to read newly generated reports.

Rejected alternatives: per-cell XML estimates and distinct-value statistics add work to the
critical path; decompressing XML obtains no additional size information because ZIP metadata
already records expanded sizes. Compression ratios are not assumed to predict RAM.
