"""Generate a mixed numeric and text workbook for a manual Excel memory experiment.

The project writer's Rust engine is used with the same autofit and string-deduplication
settings. Rows are streamed so fixture generation does not materialize the whole workbook.
The 1024-character text values intentionally describe one text-heavy synthetic shape, not
the distribution of any particular production dataset.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from pathlib import Path
from typing import Final
from zipfile import ZipFile

import rustpy_xlsxwriter
from pqx_excel.workbook import AUTOFIT, DEDUPE_STRINGS
from pqx_excel.writer import EXCEL_MAX_ROWS

TEXT: Final[str] = "x" * 1024


def _rows(start: int, count: int) -> Iterator[dict[str, int | float | str]]:
    """Yield the synthetic mixed-type rows for one sheet."""
    index: int
    for index in range(start, start + count):
        yield {
            "id": index,
            "amount": index * 1.5,
            "category": "alpha" if index % 2 == 0 else "beta",
            "description": f"item-{index:010d}-{TEXT}",
        }


def write_fixture(path: Path, *, rows_per_sheet: int, sheets: int) -> None:
    """Write a synthetic workbook without overwriting an existing file."""
    if path.exists():
        message: str = f"refusing to overwrite {path}"
        raise FileExistsError(message)
    if not 1 <= rows_per_sheet < EXCEL_MAX_ROWS or sheets < 1:
        message = "sheet count must be positive and rows per sheet must fit with a header"
        raise ValueError(message)
    book: rustpy_xlsxwriter.FastExcel = rustpy_xlsxwriter.FastExcel(str(path), autofit=AUTOFIT)
    sheet: int
    for sheet in range(sheets):
        book = book.sheet(f"sheet{sheet + 1:03d}", _rows(sheet * rows_per_sheet, rows_per_sheet), dedupe_strings=DEDUPE_STRINGS)
    book.save()


def main() -> None:
    """Create the requested fixture and print its exact ZIP-directory sizes."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--rows-per-sheet", required=True, type=int)
    parser.add_argument("--sheets", required=True, type=int)
    args: argparse.Namespace = parser.parse_args()
    write_fixture(args.path, rows_per_sheet=args.rows_per_sheet, sheets=args.sheets)
    archive: ZipFile
    with ZipFile(args.path) as archive:
        uncompressed: int = sum(member.file_size for member in archive.infolist())
    print(f"file_bytes={args.path.stat().st_size} uncompressed_bytes={uncompressed}")


if __name__ == "__main__":
    main()
