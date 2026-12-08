"""Tests for the Excel memory experiment's synthetic fixture."""

from __future__ import annotations

from typing import TYPE_CHECKING
from zipfile import ZipFile

import polars as pl
import pytest
from pqx_common.paths import ZPath
from pqx_excel.fast_reader import fast_excel_reader

from gates.gate_excel_memory_fixture import write_fixture

if TYPE_CHECKING:
    from pathlib import Path


def test_fixture_contains_numeric_and_text_values_across_sheets(tmp_path: Path) -> None:
    path: Path = tmp_path / "fixture.xlsx"
    write_fixture(path, rows_per_sheet=3, sheets=2)
    archive: ZipFile
    with ZipFile(path) as archive:
        assert sum(item.file_size for item in archive.infolist()) > 0
    result: pl.DataFrame = fast_excel_reader(
        ZPath(str(path)),
        sheet_names=["sheet001", "sheet002"],
        schema={"id": pl.Float64(), "amount": pl.Float64(), "category": pl.String(), "description": pl.String()},
        expected_rows=6,
    )
    assert result.height == 6
    assert result["id"].to_list() == [0, 1, 2, 3, 4, 5]
    assert result["amount"].to_list() == [0.0, 1.5, 3.0, 4.5, 6.0, 7.5]
    assert result["category"].to_list() == ["alpha", "beta", "alpha", "beta", "alpha", "beta"]
    assert result["description"][0] == "item-0000000000-" + "x" * 1024


def test_fixture_refuses_to_overwrite_existing_files(tmp_path: Path) -> None:
    path: Path = tmp_path / "existing.xlsx"
    path.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        write_fixture(path, rows_per_sheet=1, sheets=1)
    assert path.read_bytes() == b"existing"


@pytest.mark.parametrize(("rows", "sheets"), [(0, 1), (1, 0), (1_048_576, 1)])
def test_fixture_refuses_invalid_sheet_dimensions(tmp_path: Path, rows: int, sheets: int) -> None:
    with pytest.raises(ValueError, match="sheet count must be positive"):
        write_fixture(tmp_path / "fixture.xlsx", rows_per_sheet=rows, sheets=sheets)
