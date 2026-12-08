"""The byte model against the writer it describes.

The estimate is only useful if it tracks what ``write_workbook`` really produces, so every case here
writes a real workbook and compares the ZIP directory's uncompressed sizes with the model.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING
from zipfile import ZipFile

import polars as pl
import pytest
from pqx_common.paths import ZPath
from pqx_excel.size import ColumnCost, column_costs, estimate_sheet_bytes, estimate_workbook_bytes
from pqx_excel.workbook import write_workbook

if TYPE_CHECKING:
    from pathlib import Path

    from upath import UPath


def _actual(frame: pl.DataFrame, tmp_path: Path) -> int:
    """Write one single-sheet workbook and return its members' uncompressed bytes."""
    path: UPath = ZPath(str(tmp_path / "book.xlsx"))
    write_workbook([("data", frame)], path)
    archive: ZipFile
    with ZipFile(str(path)) as archive:
        return sum(member.file_size for member in archive.infolist())


def _estimated(frame: pl.DataFrame) -> int:
    """Return the model's figure for the same workbook."""
    return estimate_workbook_bytes((estimate_sheet_bytes(tuple(frame.columns), column_costs(frame), frame.height),))


def _mixed(rows: int) -> pl.DataFrame:
    """A frame of every dtype the conversion produces, with nulls, escapes and non-ASCII text."""
    index: pl.Series = pl.Series("i", range(rows))
    return pl.DataFrame(
        {
            "id": index.cast(pl.Float64),
            "amount": index.cast(pl.Float64) / 7.0,
            "whole": (index % 10).cast(pl.Float64),
            "note": index.map_elements(lambda value: f"item &<> é {value} " + "x" * (value % 50), return_dtype=pl.String),
            "sparse": pl.Series([None if value % 3 else float(value) for value in range(rows)], dtype=pl.Float64),
            "day": pl.Series([dt.date(2025, 3, 1) + dt.timedelta(days=value % 400) for value in range(rows)]),
            "moment": pl.Series([dt.datetime(2025, 3, 1, 12, 30, 15) + dt.timedelta(seconds=value) for value in range(rows)], dtype=pl.Datetime("us")),  # noqa: DTZ001
            "clock": pl.Series([dt.time(12, 30, 15) for _ in range(rows)]),
            "blank": pl.Series([None] * rows, dtype=pl.String),
        },
    )


@pytest.mark.parametrize("rows", [1, 9, 10, 99, 100, 5_000, 20_000])
def test_the_estimate_tracks_the_writer_without_undershooting(rows: int, tmp_path: Path) -> None:
    # Upper-biased on purpose: an estimate under the truth would let a workbook past its target.
    frame: pl.DataFrame = _mixed(rows)
    ratio: float = _estimated(frame) / _actual(frame, tmp_path)
    assert 1.0 <= ratio <= 1.10


def test_a_wide_sheet_pays_for_two_letter_column_names(tmp_path: Path) -> None:
    frame: pl.DataFrame = pl.DataFrame({f"c{index}": pl.Series(range(500), dtype=pl.Float64) for index in range(60)})
    ratio: float = _estimated(frame) / _actual(frame, tmp_path)
    assert 1.0 <= ratio <= 1.05


def test_text_dominates_and_is_counted_in_bytes_not_characters(tmp_path: Path) -> None:
    frame: pl.DataFrame = pl.DataFrame({"t": ["é" * 500] * 200})
    assert column_costs(frame)[0].value_bytes == 200 * 1000
    assert 1.0 <= _estimated(frame) / _actual(frame, tmp_path) <= 1.05


def test_a_sample_stands_in_for_a_large_numeric_column(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pqx_excel.size.SAMPLE_LIMIT", 100)
    exact: int = column_costs(pl.DataFrame({"n": pl.Series(range(100), dtype=pl.Float64) + 1000.0}))[0].value_bytes
    strided: int = column_costs(pl.DataFrame({"n": pl.Series(range(10_000), dtype=pl.Float64) + 1000.0}))[0].value_bytes
    assert exact == 100 * 4
    assert 10_000 * 4 <= strided <= 10_000 * 5


def test_an_all_null_column_costs_nothing_beyond_its_header() -> None:
    cost: ColumnCost = column_costs(pl.DataFrame({"x": pl.Series([None, None], dtype=pl.Float64)}))[0]
    assert cost == ColumnCost("empty", 0, 0)


def test_costs_add_across_disjoint_row_sets() -> None:
    assert ColumnCost("text", 2, 10) + ColumnCost("text", 3, 7) == ColumnCost("text", 5, 17)


def test_costs_of_unlike_columns_do_not_add() -> None:
    with pytest.raises(ValueError, match="cannot add"):
        assert ColumnCost("text", 1, 1) + ColumnCost("number", 1, 1) is not None


def test_a_dtype_the_conversion_never_produces_is_refused() -> None:
    with pytest.raises(ValueError, match="never produces"):
        column_costs(pl.DataFrame({"x": pl.Series([[1]], dtype=pl.List(pl.Int64))}))


def test_names_and_costs_must_describe_the_same_columns() -> None:
    with pytest.raises(ValueError, match="cannot describe one sheet"):
        estimate_sheet_bytes(("a", "b"), (ColumnCost("empty", 0, 0),), 1)
