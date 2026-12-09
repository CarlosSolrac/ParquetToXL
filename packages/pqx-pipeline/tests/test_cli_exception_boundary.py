"""Regression tests for keeping one profile's domain refusal inside the CLI loop."""

from __future__ import annotations

import datetime as dt
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from pqx_calendar.errors import CalendarError
from pqx_common import PqxError
from pqx_common.names import PortableNameError
from pqx_pipeline.bucketing import BucketingError
from pqx_pipeline.cli import EXIT_REFUSED, VERBS, Invocation, main
from pqx_pipeline.ingest import IngestError
from pqx_pipeline.run import OwnershipError
from pqx_plan.capacity import CapacityError
from pqx_plan.config import ProfileSettings
from pqx_plan.semantics import ConfigSemanticError
from pqx_staging.errors import StagingError

RUN_AT: dt.datetime = dt.datetime(2026, 11, 27, 12, 0, tzinfo=dt.UTC)
PROJECT_ERROR_ROOTS: tuple[type[Exception], ...] = (
    PortableNameError,
    CalendarError,
    StagingError,
    CapacityError,
    ConfigSemanticError,
    OwnershipError,
    IngestError,
    BucketingError,
)


def test_each_package_refusal_root_uses_the_shared_exception_base() -> None:
    """Every package refusal must be catchable at the shared CLI boundary."""
    assert all(issubclass(error_type, PqxError) for error_type in PROJECT_ERROR_ROOTS)


def _source_definition(path: Path) -> dict[str, Any]:
    """Return one registered date source definition."""
    return {"path": str(path), "date_columns": {"booked": {"type": "date"}}}


def _profile_definition(name: str, source_alias: str) -> dict[str, Any]:
    """Return one minimal annual profile for a single source."""
    return {
        "name": name,
        "output_subdirectory": name,
        "limits": {"max_data_rows_per_worksheet": 100, "max_cells_per_workbook": 10_000, "target_uncompressed_bytes_per_workbook": None, "max_uncompressed_bytes_per_workbook": None},
        "partitioning": {
            "algorithm": "calendar_greedy",
            "base_period": "year",
            "period_order": "ascending",
            "year_split_months": [6, 4, 3, 2, 1],
            "oversized_period": "balanced_rows",
            "null_dates": "separate",
        },
        "naming": {
            "workbook": "{profile}_{period_label}_{workbook_index:03d}.xlsx",
            "worksheet": "{source} {period_label}",
            "single_worksheet": "{source} Data",
            "overflow_worksheet": "{source} {period_label}_p{part_index:02d}",
            "month_format": "numeric",
            "worksheet_prefix": "",
            "sheet_collision": "error",
        },
        "sheets": [{"source": source_alias, "partition_column": "booked", "sort": []}],
    }


def _write_configuration(tmp_path: Path, sources: dict[str, Any], profiles: list[dict[str, Any]]) -> Path:
    """Write a minimal valid configuration for CLI boundary tests."""
    document: dict[str, Any] = {
        "config_version": 1,
        "config_id": "cfg-errors",
        "config_modified_utc": "2026-11-01T00:00:00Z",
        "output_directory": str(tmp_path / "out"),
        "sidecar_location": {"kind": "beside_source"},
        "scratch_root": None,
        "excel": {"writer": "rustpy-xlsxwriter", "options": {}},
        "sources": sources,
        "profiles": profiles,
    }
    config_path: Path = tmp_path / "export.json"
    config_path.write_text(json.dumps(document), encoding="utf-8")
    return config_path


def _raise_value_error(_invocation: Invocation, _profile: ProfileSettings) -> int:
    """Simulate an unexpected programming error in a CLI verb."""
    raise ValueError("unexpected programming error")


def test_an_unreadable_source_refuses_its_profile_and_runs_the_next_one(tmp_path: Path) -> None:
    """A domain error for one source must not abort later profiles in the same CLI call."""
    bad_source: Path = tmp_path / "bad.parquet"
    bad_source.write_bytes(b"not a parquet file")
    valid_source: Path = tmp_path / "valid.parquet"
    pl.DataFrame({"booked": [dt.date(2025, 1, 1)], "amount": [1]}).write_parquet(str(valid_source))
    config_path: Path = _write_configuration(
        tmp_path,
        sources={"bad": _source_definition(bad_source), "valid": _source_definition(valid_source)},
        profiles=[_profile_definition("bad", "bad"), _profile_definition("valid", "valid")],
    )
    stream: io.StringIO = io.StringIO()

    code: int = main(
        ["--config", str(config_path), "run", "--scratch-root", str(tmp_path / "scratch")],
        stream=stream,
        now=RUN_AT,
    )
    output: str = stream.getvalue()

    assert code == EXIT_REFUSED
    assert "profile 'bad'" in output
    assert "profile 'valid'" in output
    assert "outcome: published" in output
    assert list((tmp_path / "out" / "valid").glob("*.xlsx"))


def test_bare_value_error_escapes_instead_of_becoming_a_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI must not hide an unexpected programming error as an ordinary refusal."""
    config_path: Path = _write_configuration(
        tmp_path,
        sources={"source": _source_definition(tmp_path / "source.parquet")},
        profiles=[_profile_definition("profile", "source")],
    )
    verb: Callable[[Invocation, ProfileSettings], int] = _raise_value_error
    monkeypatch.setitem(VERBS, "run", verb)

    with pytest.raises(ValueError, match="unexpected programming error"):
        main(["--config", str(config_path), "run"], stream=io.StringIO(), now=RUN_AT)
