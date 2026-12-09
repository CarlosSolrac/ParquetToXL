"""A byte model of the worksheet XML ``write_workbook`` produces, evaluated before anything is written.

A workbook's uncompressed size is dominated by its worksheet members, and those are text: every
cell is a tag plus its value. Cell count is therefore a poor proxy for size, because a text cell
costs ten to a thousand times what a number does. This module prices a sheet from per-column
statistics instead, so a planner can honour a byte target without writing a workbook to find out.

The constants were measured by ``gates/gate_byte_model.py`` against the production writer, as the
marginal bytes of one cell or row, so the workbook's fixed members cancel. They describe the
writer's settings -- ``DEDUPE_STRINGS`` off, so text is written inline rather than shared; with it
on, repeated text would cost less than modelled and the model would overestimate, the safe way.

Estimates are deliberately **upper-biased** where exactness would be expensive: temporal values are
priced at their longest text, and numbers use the mean text length of a bounded sample. Control
characters that XML must escape beyond ``& < >`` are not modelled.

The statistics are additive: two buckets' :class:`ColumnCost` values sum to the cost of both, which
is what lets a plan price a sheet from bucket totals without reading a row.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

import polars as pl

from pqx_excel.writer import EXCEL_MAX_COLUMNS

__all__ = ["WORKBOOK_FIXED", "ColumnCost", "column_costs", "estimate_sheet_bytes", "estimate_workbook_bytes"]

type CellKind = Literal["number", "text", "date", "datetime", "time", "empty"]
"""How a column's cells are written: ``empty`` is an all-null column, which writes no cells at all."""

ROW_FIXED: Final[int] = 16
"""Bytes of ``<row r=""></row>`` around a row's cells, before the row number's own digits."""

CELL_FIXED: Final[dict[CellKind, int]] = {"number": 21, "text": 42, "date": 27, "datetime": 27, "time": 27, "empty": 0}
"""Bytes of one cell's markup, before its column letters, its row number's digits and its value."""

TEMPORAL_VALUE: Final[dict[CellKind, int]] = {"number": 0, "text": 0, "date": 5, "datetime": 17, "time": 23, "empty": 0}
"""Value text of a temporal cell, priced at the longest it takes: a serial date, then a fractional day."""

SHEET_FIXED: Final[int] = 600
"""Bytes of one worksheet member outside its rows: the XML prologue, dimensions and views."""

WORKBOOK_FIXED: Final[int] = 12_500
"""Bytes of a workbook's members other than its worksheets: content types, relationships, theme, styles and properties."""

SAMPLE_LIMIT: Final[int] = 100_000
"""Most non-null numbers whose text length is sampled per column; more rows are strided over."""

XML_EXTRA_AMPERSAND: Final[int] = 4
XML_EXTRA_ANGLE: Final[int] = 3
"""Bytes an escaped ``&`` (``&amp;``) and an escaped ``<`` or ``>`` (``&lt;``, ``&gt;``) add."""


@dataclass(frozen=True, slots=True)
class ColumnCost:
    """What one column contributes to a sheet's size, independent of how many rows it is spread over.

    Attributes:
        kind: How the column's cells are written.
        non_null: Cells actually written. A null is written as nothing at all.
        value_bytes: Total bytes of the written values' text, escaped as the XML will carry them.
    """

    kind: CellKind
    non_null: int
    value_bytes: int

    def __add__(self, other: ColumnCost) -> ColumnCost:
        """Return the cost of two disjoint row sets of the same column.

        Raises:
            ValueError: The columns are not of one kind, which would mean summing unlike things.
        """
        if self.kind != other.kind:
            message: str = f"cannot add a {self.kind!r} column to a {other.kind!r} one"
            raise ValueError(message)
        return ColumnCost(self.kind, self.non_null + other.non_null, self.value_bytes + other.value_bytes)


def _column_letters(index: int) -> int:
    """Return how many letters Excel's name for the zero-based column ``index`` has: ``A`` is 1, ``AA`` is 2."""
    length: int = 1
    span: int = 26
    remaining: int = index
    while remaining >= span:
        remaining -= span
        span *= 26
        length += 1
    return length


def _digits_through(last: int) -> int:
    """Return the digits of the data-row numbers ``2`` through ``last``, row 1 being the header."""
    total: int = 0
    low: int = 1
    width: int = 1
    while low <= last:
        total += (min(last, low * 10 - 1) - low + 1) * width
        low *= 10
        width += 1
    return total - 1


def _text_bytes(column: pl.Series) -> int:
    """Return the escaped UTF-8 size of a text column's values."""
    present: pl.Series = column.drop_nulls()
    length: int = int(present.str.len_bytes().sum())
    ampersands: int = int(present.str.count_matches("&", literal=True).sum())
    angles: int = int(present.str.count_matches("[<>]").sum())
    return length + XML_EXTRA_AMPERSAND * ampersands + XML_EXTRA_ANGLE * angles


def _number_bytes(column: pl.Series) -> int:
    """Return the size of a numeric column's values, from the mean text length of a bounded sample.

    The writer emits the shortest text that round-trips, without the ``.0`` Polars appends to a
    whole float, so that suffix is not counted.
    """
    present: pl.Series = column.drop_nulls()
    stride: int = max(1, -(-present.len() // SAMPLE_LIMIT))
    text: pl.Series = present.gather_every(stride).cast(pl.String)
    lengths: pl.Series = text.str.len_bytes() - 2 * text.str.ends_with(".0").cast(pl.UInt32)
    return round(sum(lengths.to_list()) / present.gather_every(stride).len() * present.len()) if present.len() else 0


def column_costs(frame: pl.DataFrame) -> tuple[ColumnCost, ...]:
    """Return the per-column cost statistics of a converted frame.

    Text is measured exactly, from byte lengths Polars already holds, with no string allocation.
    Numbers are sampled, because their text exists only once it is formatted.

    Args:
        frame: The frame the writer will receive: the output of the ToExcel conversion, so its
            columns are only ``Float64``, text, ``Date``, ``Datetime`` and ``Time``.

    Returns:
        One cost per column, in order.

    Raises:
        ValueError: A column has a dtype the conversion never produces.
    """
    costs: list[ColumnCost] = []
    name: str
    for name in frame.columns:
        column: pl.Series = frame.get_column(name)
        dtype: pl.DataType = column.dtype
        non_null: int = column.len() - column.null_count()
        if non_null == 0:
            costs.append(ColumnCost("empty", 0, 0))
        elif dtype == pl.Float64:
            costs.append(ColumnCost("number", non_null, _number_bytes(column)))
        elif dtype == pl.String:
            costs.append(ColumnCost("text", non_null, _text_bytes(column)))
        elif dtype == pl.Date:
            costs.append(ColumnCost("date", non_null, 0))
        elif isinstance(dtype, pl.Datetime):
            costs.append(ColumnCost("datetime", non_null, 0))
        elif dtype == pl.Time:
            costs.append(ColumnCost("time", non_null, 0))
        else:
            message: str = f"column {name!r} is {dtype}, which the conversion to Excel never produces"
            raise ValueError(message)
    return tuple(costs)


def _header_bytes(names: tuple[str, ...]) -> int:
    """Return the bytes of a sheet's header row: one text cell per column, in row 1."""
    return ROW_FIXED + 1 + sum(CELL_FIXED["text"] + _column_letters(index) + 1 + _text_bytes(pl.Series([name])) for index, name in enumerate(names))


def estimate_sheet_bytes(names: tuple[str, ...], costs: tuple[ColumnCost, ...], rows: int) -> int:
    """Return the estimated uncompressed bytes of one worksheet member.

    Args:
        names: The column names, which are the header row's text.
        costs: One cost per column, summed over exactly the ``rows`` this sheet holds.
        rows: The sheet's data rows, header excluded.

    Returns:
        The estimate, including the header row and the member's own markup.

    Raises:
        ValueError: The names and costs disagree in number, or there are more columns than a sheet holds.
    """
    if len(names) != len(costs) or len(names) > EXCEL_MAX_COLUMNS:
        message: str = f"{len(names)} names and {len(costs)} costs cannot describe one sheet"
        raise ValueError(message)
    row_digits: int = _digits_through(rows + 1)
    total: int = SHEET_FIXED + _header_bytes(names) + rows * ROW_FIXED + row_digits
    index: int
    cost: ColumnCost
    for index, cost in enumerate(costs):
        if cost.non_null == 0:
            continue
        # A null cell is not written, so only the non-null share of the row numbers appears in cell references.
        share: float = cost.non_null / rows
        per_cell: int = CELL_FIXED[cost.kind] + TEMPORAL_VALUE[cost.kind] + _column_letters(index)
        total += cost.non_null * per_cell + cost.value_bytes + round(share * row_digits)
    return total


def estimate_workbook_bytes(sheets: tuple[int, ...]) -> int:
    """Return the estimated uncompressed bytes of a workbook from its sheets' estimates.

    Args:
        sheets: :func:`estimate_sheet_bytes` for each sheet.

    Returns:
        The sheets' sum plus the members every workbook carries.
    """
    return WORKBOOK_FIXED + sum(sheets)
