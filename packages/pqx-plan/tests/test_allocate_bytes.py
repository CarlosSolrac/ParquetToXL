"""Tests for the byte band on workbook allocation, and the extra count balanced workbooks accept."""

from __future__ import annotations

import pytest
from pqx_plan.allocate import AllocatedWorkbook, ByteBudget, allocate_balanced_workbooks, allocate_workbooks
from pqx_plan.capacity import SourceShape
from pqx_plan.config import ProfileLimits
from pqx_plan.partition import PlannedSheet

WIDTHS: dict[str, int] = {"sales": 2}
CELLS: int = 1_000_000
BAND: ByteBudget = ByteBudget(target=300, ceiling=400, fixed=10)


def _sheets(count: int) -> list[PlannedSheet]:
    """Balanced sheets of ten rows each, small enough that the cell budget never binds."""
    return [PlannedSheet(source_alias="sales", kind="period", rows=10) for _ in range(count)]


def _shape(sizes: tuple[AllocatedWorkbook, ...]) -> list[int]:
    """How many sheets each workbook holds."""
    return [len(book.sheets) for book in sizes]


def test_a_workbook_that_has_reached_the_target_takes_no_further_sheet() -> None:
    books: tuple[AllocatedWorkbook, ...] = allocate_workbooks(_sheets(4), WIDTHS, CELLS, byte_budget=BAND, sheet_bytes=(150, 150, 10, 10))
    assert _shape(books) == [2, 2]


def test_no_sheet_carries_a_workbook_past_the_ceiling() -> None:
    books: tuple[AllocatedWorkbook, ...] = allocate_workbooks(_sheets(3), WIDTHS, CELLS, byte_budget=BAND, sheet_bytes=(200, 200, 50))
    assert _shape(books) == [1, 2]


def test_a_sheet_over_the_ceiling_on_its_own_gets_a_workbook_to_itself() -> None:
    books: tuple[AllocatedWorkbook, ...] = allocate_workbooks(_sheets(3), WIDTHS, CELLS, byte_budget=BAND, sheet_bytes=(50, 900, 50))
    assert _shape(books) == [1, 1, 1]


def test_the_cell_budget_still_binds_under_a_band() -> None:
    books: tuple[AllocatedWorkbook, ...] = allocate_workbooks(_sheets(3), WIDTHS, 50, byte_budget=BAND, sheet_bytes=(1, 1, 1))
    assert _shape(books) == [2, 1]


def test_without_a_band_the_estimates_are_ignored() -> None:
    books: tuple[AllocatedWorkbook, ...] = allocate_workbooks(_sheets(3), WIDTHS, CELLS, sheet_bytes=(900, 900, 900))
    assert _shape(books) == [3]


def test_estimates_that_do_not_match_the_sheets_are_refused() -> None:
    with pytest.raises(ValueError, match="2 byte estimates cannot describe 3 sheets"):
        allocate_workbooks(_sheets(3), WIDTHS, CELLS, byte_budget=BAND, sheet_bytes=(1, 1))


def test_balanced_workbooks_spread_over_at_least_the_count_asked_for() -> None:
    limits: ProfileLimits = ProfileLimits(max_data_rows_per_worksheet=100, max_cells_per_workbook=CELLS, target_uncompressed_bytes_per_workbook=None, max_uncompressed_bytes_per_workbook=None)
    shapes: list[SourceShape] = [SourceShape(alias="sales", stem="sales", columns=2, rows=10)]
    assert len(allocate_balanced_workbooks(shapes, limits)) == 1
    assert [book.sheets[0].rows for book in allocate_balanced_workbooks(shapes, limits, at_least=3)] == [4, 3, 3]
