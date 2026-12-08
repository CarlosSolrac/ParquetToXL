"""Gate: measure the uncompressed bytes one worksheet cell costs, per converted dtype.

Plan-time enforcement of a workbook's uncompressed-size target needs a model of what a column costs
before the workbook exists. This harness writes real workbooks through ``write_workbook`` -- the
production path, so the writer's settings are the ones measured -- and reports the marginal bytes
per cell, taken as the difference between two row counts so that the workbook's fixed members
(content types, styles, the header row) cancel.

Run from the repository root::

    uv run python -m gates.gate_byte_model
"""

from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path
from typing import Final
from zipfile import ZipFile

import polars as pl
from pqx_common.paths import ZPath
from pqx_excel.workbook import write_workbook

SMALL: Final[int] = 20_000
LARGE: Final[int] = 40_000


def _uncompressed(frame: pl.DataFrame, scratch: Path, label: str) -> int:
    """Write one single-sheet workbook and return the sum of its ZIP members' uncompressed sizes."""
    path: Path = scratch / f"{label}_{frame.height}.xlsx"
    write_workbook([("data", frame)], ZPath(str(path)))
    archive: ZipFile
    with ZipFile(path) as archive:
        return sum(member.file_size for member in archive.infolist())


def _marginal(make: pl.Expr, name: str, scratch: Path, *, columns: int = 1) -> float:
    """Return the bytes one additional row of ``columns`` columns of this shape costs."""
    small: pl.DataFrame = pl.DataFrame({"i": range(SMALL)}).select(*(make.alias(f"v{n}") for n in range(columns)))
    large: pl.DataFrame = pl.DataFrame({"i": range(LARGE)}).select(*(make.alias(f"v{n}") for n in range(columns)))
    return (_uncompressed(large, scratch, name) - _uncompressed(small, scratch, name)) / (LARGE - SMALL)


def _const(value: object, dtype: pl.DataType | None = None) -> pl.Expr:
    """Return an expression repeating one value for every row; a bare literal would be a one-row column."""
    return pl.when(pl.col("i") >= 0).then(pl.lit(value, dtype=dtype))


def main() -> None:
    """Print the marginal cost of each shape the converted frame can carry."""
    cases: list[tuple[str, pl.Expr]] = [
        ("float_int_1digit", (pl.col("i") % 10).cast(pl.Float64)),
        ("float_int_5digit", (pl.col("i") + 10_000).cast(pl.Float64)),
        ("float_int_9digit", (pl.col("i") + 100_000_000).cast(pl.Float64)),
        ("float_fraction", pl.col("i").cast(pl.Float64) * 1.1),
        ("float_long_fraction", pl.col("i").cast(pl.Float64) / 7.0),
        ("string_len_1", _const("a")),
        ("string_len_10", _const("a" * 10)),
        ("string_len_100", _const("a" * 100)),
        ("string_len_1000", _const("a" * 1000)),
        ("string_distinct_20", pl.col("i").cast(pl.String).str.pad_start(20, "0")),
        ("string_xml_escaped_10", _const("&<>\"'" * 2)),
        ("string_non_ascii_10", _const("é" * 10)),
        ("date", _const(dt.date(2025, 3, 1))),
        ("datetime", _const(dt.datetime(2025, 3, 1, 12, 30, 15))),  # noqa: DTZ001
        ("time", _const(dt.time(12, 30, 15))),
        ("null_float", _const(None, pl.Float64())),
        ("null_string", _const(None, pl.String())),
    ]
    scratch: Path
    raw: str
    with tempfile.TemporaryDirectory() as raw:
        scratch = Path(raw)
        name: str
        make: pl.Expr
        for name, make in cases:
            one: float = _marginal(make, name, scratch)
            two: float = _marginal(make, f"{name}_x2", scratch, columns=2)
            # one = row + cell and two = row + 2 * cell, so the row's own markup and the cell's separate.
            print(f"{name:<24} cell={two - one:8.2f}  row_overhead={2 * one - two:8.2f}")


if __name__ == "__main__":
    main()
