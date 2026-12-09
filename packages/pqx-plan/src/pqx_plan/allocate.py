"""Ordering a profile's sheets across its sources, and packing them into workbooks.

Two steps, and the first is the one the specs leave implicit. ``plan_calendar_sheets`` plans one
source at a time, because capacity is per source: ``R_s`` depends on ``C_s``, so one source's 2025
may fit a sheet while another's is split into quarters. Something then has to decide the order the
profile's sheets take *across* sources, and that order is what allocation consumes.

The packing itself is deliberately simple: append the next whole sheet if it fits the remaining
budget, otherwise open the next workbook. It is deterministic ordered packing, not a claim of
optimal packing, and it never splits a fitting sheet to fill a workbook's remaining capacity --
which may leave capacity unused, and is what preserves meaningful calendar boundaries.

An optional :class:`ByteBudget` adds a second trigger, the workbook's estimated uncompressed size.
This package does not measure bytes -- that needs the frames and the writer's byte model -- so the
caller passes one estimate per sheet and the constant every workbook carries.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from pqx_calendar.periods import PeriodOrder

from pqx_plan.capacity import CapacityError, SourceShape, balanced_split, minimum_balanced_workbooks, minimum_sheets, sheet_cells
from pqx_plan.config import ProfileLimits
from pqx_plan.partition import PlannedSheet, plan_balanced_sheets

__all__ = ["AllocatedWorkbook", "ByteBudget", "allocate_balanced_workbooks", "allocate_workbooks", "order_profile_sheets"]


@dataclass(frozen=True, slots=True)
class ByteBudget:
    """The soft band on a workbook's estimated uncompressed bytes.

    A band rather than a limit: a workbook that has *reached* ``target`` takes no further sheet, and
    no sheet is added that would carry it *past* ``ceiling``. A sheet whose own estimate is over the
    ceiling still gets a workbook to itself -- the cell budget, not this band, is what bounds a
    sheet, and refusing the run would leave a valid source unexportable.

    Attributes:
        target: ``target_uncompressed_bytes_per_workbook``.
        ceiling: ``max_uncompressed_bytes_per_workbook``.
        fixed: The bytes every workbook carries before any sheet is added.
    """

    target: int
    ceiling: int
    fixed: int


@dataclass(frozen=True, slots=True)
class AllocatedWorkbook:
    """One workbook and the sheets it holds, in order.

    Attributes:
        index: One-based workbook index within the profile. Used in filenames even when there is
            only one workbook, so a filename rule does not change when the dataset grows.
        sheets: The sheets, in the order they will be written.
    """

    index: int
    sheets: tuple[PlannedSheet, ...]

    def cells(self, widths: Mapping[str, int]) -> int:
        """Return this workbook's cell cost, summed across its sheets.

        Args:
            widths: ``C_s`` per source alias.

        Returns:
            The total cells, every header row included.
        """
        return sum(sheet_cells(widths[sheet.source_alias], sheet.rows) for sheet in self.sheets)


def order_profile_sheets(per_source: Sequence[tuple[int, Sequence[PlannedSheet]]], period_order: PeriodOrder) -> tuple[PlannedSheet, ...]:
    """Interleave each source's planned sheets into the profile's single output order.

    **Period first, then source.** ``partitioning-spec.md`` does not state this ordering outright,
    but it states the consequence that only this ordering produces: that a calendar bucket whose
    combined cost across the profile's sources exceeds the budget makes *the period* span
    workbooks, and that "a workbook may hold only some of the profile's sources for a period". That
    is only true if a period's sheets from every source are adjacent. Grouping by source instead
    would make each *source* span workbooks and put no two sources' 2025 near each other.

    Sheets are ordered by the start of their coverage, in the profile's ``period_order``, then by
    the position of their sheet entry in the profile, then by their order within that source. The
    undated bucket sorts after everything, whichever direction the dated sheets run.

    Balanced sheets carry no coverage, so they fall back to source order and then slice order,
    which is the only meaningful arrangement for slices of a sorted sequence.

    Args:
        per_source: ``(sheet entry position, that source's planned sheets)`` pairs, in the order
            the sheet entries appear in the profile.
        period_order: The profile's direction for dated sheets.

    Returns:
        Every sheet, in final output order.
    """
    descending: bool = period_order == "descending"
    ranked: list[tuple[tuple[int, int, int, int, int, int], PlannedSheet]] = []
    position: int
    sheets: Sequence[PlannedSheet]
    for position, sheets in per_source:
        index: int
        sheet: PlannedSheet
        for index, sheet in enumerate(sheets):
            if sheet.coverage is None:
                # Undated sheets sort last; balanced sheets sort first, by source then slice.
                ranked.append(((1 if sheet.kind == "undated" else 0, 0, 0, 0, position, index), sheet))
                continue
            year: int
            month: int
            day: int
            year, month, day = sheet.coverage.first.sort_key
            sign: int = -1 if descending else 1
            ranked.append(((0, sign * year, sign * month, sign * day, position, index), sheet))
    ranked.sort(key=lambda entry: entry[0])
    return tuple(sheet for _, sheet in ranked)


def allocate_balanced_workbooks(shapes: Sequence[SourceShape], limits: ProfileLimits, *, at_least: int = 1) -> tuple[AllocatedWorkbook, ...]:
    """Spread every source evenly over the fewest workbooks, for ``balance_across: workbooks``.

    Packing is not sequential in this mode: workbook ``k`` holds the ``k``-th contiguous share of
    every source, so the workbooks come out the same size rather than full-then-short. Each share is
    then divided into the fewest sheets of at most ``L`` rows -- the documented exception to ``R_s``
    -- with row counts differing by at most one. A source with fewer rows than workbooks has no
    share in the later ones; an empty source still gets its header-only sheet, in the first.

    Args:
        shapes: Every source the profile draws from, in profile order.
        limits: The profile's ceilings.
        at_least: Spread over at least this many workbooks, for a caller that needs more than the
            cell budget does -- the byte band. A count above the largest source's rows leaves the
            surplus workbooks empty, and they are not produced.

    Returns:
        The workbooks, indexed from one.

    Raises:
        CapacityError: No workbook count fits the cell budget.
    """
    count: int = max(minimum_balanced_workbooks(shapes, limits), at_least)
    per_workbook: list[list[PlannedSheet]] = [[] for _ in range(count)]
    shape: SourceShape
    for shape in shapes:
        index: int
        share: int
        for index, share in enumerate(balanced_split(shape.rows, count)):
            if share == 0 and not (index == 0 and shape.rows == 0):
                continue
            per_workbook[index].extend(plan_balanced_sheets(replace(shape, rows=share), minimum_sheets(share, limits.max_data_rows_per_worksheet)))
    return tuple(AllocatedWorkbook(index=position + 1, sheets=tuple(sheets)) for position, sheets in enumerate(per_workbook) if sheets)


def allocate_workbooks(
    sheets: Sequence[PlannedSheet],
    widths: Mapping[str, int],
    budget: int,
    *,
    byte_budget: ByteBudget | None = None,
    sheet_bytes: Sequence[int] = (),
) -> tuple[AllocatedWorkbook, ...]:
    """Pack sheets into workbooks in order, opening a new one whenever the next will not fit.

    Year boundaries alone do not force a new workbook, and an oversized year may span several.
    **The budgets are what trigger another workbook**, and nothing else: the cell budget, and the
    byte band when one is given.

    Args:
        sheets: Every sheet the profile produces, in final output order.
        widths: ``C_s`` per source alias.
        budget: ``max_cells_per_workbook``.
        byte_budget: The byte band, or ``None`` to allocate by cells alone.
        sheet_bytes: Each sheet's estimated uncompressed bytes, aligned with ``sheets``. Read only
            when ``byte_budget`` is given.

    Returns:
        The workbooks, indexed from one. An empty sheet list produces no workbooks: there is
        nothing to name, and an empty workbook would be a file Excel cannot open.

    Raises:
        CapacityError: One sheet does not fit an empty workbook. Planning used ``R_s``, which is
            derived from this same budget, so reaching this means the sheets were planned against
            different limits from the ones being allocated under.
        ValueError: A byte band was given with a different number of estimates from sheets.
    """
    message: str
    if byte_budget is not None and len(sheet_bytes) != len(sheets):
        message = f"{len(sheet_bytes)} byte estimates cannot describe {len(sheets)} sheets"
        raise ValueError(message)
    sizes: Sequence[int] = sheet_bytes if byte_budget is not None else (0,) * len(sheets)
    fixed: int = byte_budget.fixed if byte_budget is not None else 0
    workbooks: list[AllocatedWorkbook] = []
    current: list[PlannedSheet] = []
    used: int = 0
    used_bytes: int = fixed
    sheet: PlannedSheet
    size: int
    for sheet, size in zip(sheets, sizes, strict=True):
        cost: int = sheet_cells(widths[sheet.source_alias], sheet.rows)
        if cost > budget:
            message = f"a sheet of {sheet.rows} rows from source {sheet.source_alias!r} costs {cost} cells, over the whole workbook budget of {budget}; it was planned against different limits"
            raise CapacityError(message)
        full: bool = used + cost > budget
        if byte_budget is not None:
            full = full or used_bytes >= byte_budget.target or used_bytes + size > byte_budget.ceiling
        if current and full:
            workbooks.append(AllocatedWorkbook(index=len(workbooks) + 1, sheets=tuple(current)))
            current, used, used_bytes = [], 0, fixed
        current.append(sheet)
        used += cost
        used_bytes += size
    if current:
        workbooks.append(AllocatedWorkbook(index=len(workbooks) + 1, sheets=tuple(current)))
    return tuple(workbooks)
