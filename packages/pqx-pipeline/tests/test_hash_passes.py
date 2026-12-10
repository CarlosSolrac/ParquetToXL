"""The optional hashing passes: what each switch spares, and that no setting changes the proof.

Every test compares a setting against the one with every pass performed, because the claim each
switch makes is that the digests a run publishes do not depend on it.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

import polars as pl
from pqx_common.paths import ZPath
from pqx_pipeline.cli import _schema_of, build_parser
from pqx_pipeline.hash_passes import HashPasses
from pqx_pipeline.run import Preview, RunInstants, RunOptions, RunOutcome, preview_profile, run_profile
from pqx_pipeline.write import UNSEALED
from pqx_plan.config import ExportConfig, ProfileSettings
from pqx_sidecar.document import SidecarDocument
from pqx_verify.fragments import ManifestVerdict, SourceVerdict, seal_source, verify_manifest

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from pqx_frame.hashing import HashedDataframe
    from pqx_plan.manifest import RunManifest, SourceFragments
    from upath import UPath

NOON: dt.datetime = dt.datetime(2026, 9, 15, 12, 0, tzinfo=dt.UTC)
INSTANTS: RunInstants = RunInstants.at(NOON)
RUN_ID: str = "2026-09-15T12-00-00Z-hashes"


def _config(tmp_path: Path) -> ExportConfig:
    """One source spanning three years, too long for one sheet, so it is cut into several."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    source: UPath = ZPath(str(tmp_path / "sales.parquet"))
    pl.DataFrame(
        {
            "id": pl.Series(list(range(40)), dtype=pl.Int64),
            "customer": pl.Series([f"c{index % 7}" for index in range(40)], dtype=pl.String),
            "booked": pl.Series([dt.date(2024, 1, 1) + dt.timedelta(days=index * 20) for index in range(40)], dtype=pl.Date),
        },
    ).write_parquet(str(source))
    return ExportConfig.model_validate(
        {
            "config_version": 1,
            "config_id": "cfg-hashes",
            "config_modified_utc": "2026-09-01T00:00:00Z",
            "output_directory": str(tmp_path / "out"),
            "sidecar_location": {"kind": "beside_source"},
            "scratch_root": None,
            "excel": {"writer": "rustpy-xlsxwriter", "options": {}},
            "sources": {"sales": {"path": str(source), "date_columns": {"booked": {"type": "date"}}}},
            "profiles": [
                {
                    "name": "annual",
                    "output_subdirectory": "annual",
                    "limits": {"max_data_rows_per_worksheet": 25, "max_cells_per_workbook": 10_000_000, "target_uncompressed_bytes_per_workbook": None, "max_uncompressed_bytes_per_workbook": None},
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
                    "sheets": [{"source": "sales", "partition_column": "booked", "sort": [{"column": "customer", "direction": "ascending", "nulls": "last"}]}],
                },
            ],
        },
    )


def _run(tmp_path: Path, hashes: HashPasses) -> tuple[ExportConfig, RunOutcome]:
    """Run the profile once under ``hashes``."""
    config: ExportConfig = _config(tmp_path)
    profile: ProfileSettings = config.profiles[0]
    outcome: RunOutcome = run_profile(config, profile, run_id=RUN_ID, instants=INSTANTS, options=RunOptions(scratch_root=ZPath(str(tmp_path / "scratch")), hashes=hashes))
    assert outcome.valid, outcome.report.failure
    return config, outcome


def _digests(manifest: RunManifest | None) -> list[tuple[str, str | None]]:
    """Every digest a manifest publishes, whole sources first, in manifest order."""
    assert manifest is not None
    wholes: list[tuple[str, str | None]] = [(source.expected_whole.digest_hex, source.expected_whole.row_digest_hex) for source in manifest.sources]
    fragments: list[tuple[str, str | None]] = [(fragment.expected.digest_hex, fragment.expected.row_digest_hex) for source in manifest.sources for fragment in source.fragments]
    return wholes + fragments


def _sidecar(config: ExportConfig) -> SidecarDocument:
    """The sidecar the run wrote beside the source."""
    return SidecarDocument.model_validate_json(ZPath(config.sources["sales"].path + ".json").read_text(encoding="utf-8"))


def test_the_production_setting_publishes_the_same_digests_as_every_pass(tmp_path: Path) -> None:
    every: RunOutcome = _run(tmp_path / "every", HashPasses.every())[1]
    production: RunOutcome = _run(tmp_path / "production", HashPasses())[1]
    assert len(_digests(production.manifest)) == 3
    assert _digests(production.manifest) == _digests(every.manifest)


def test_the_whole_source_digest_is_the_sidecars_converted_digest_when_not_recomputed(tmp_path: Path) -> None:
    config: ExportConfig
    outcome: RunOutcome
    config, outcome = _run(tmp_path, HashPasses())
    assert outcome.manifest is not None
    described: HashedDataframe = _sidecar(config).metadata.column_metadata_of_conversions[0].dataframe_hashes[0]
    assert outcome.manifest.sources[0].expected_whole == described


def test_the_source_frame_is_described_without_digests_unless_asked(tmp_path: Path) -> None:
    unhashed: SidecarDocument = _sidecar(_run(tmp_path / "off", HashPasses())[0])
    hashed: SidecarDocument = _sidecar(_run(tmp_path / "on", HashPasses(source=True))[0])
    assert unhashed.metadata.source_columns_metadata.dataframe_hashes == []
    assert all(column.hashes == [] for column in unhashed.metadata.source_columns_metadata.columns)
    assert len(hashed.metadata.source_columns_metadata.dataframe_hashes) == 1
    # The converted record is what the proof rests on, and it is written either way.
    assert unhashed.metadata.column_metadata_of_conversions == hashed.metadata.column_metadata_of_conversions


def test_a_run_that_does_not_digest_fragments_publishes_the_digests_it_read_back(tmp_path: Path) -> None:
    config: ExportConfig
    sealed: RunOutcome
    config, sealed = _run(tmp_path / "sealed", HashPasses(fragments=False))
    digested: RunOutcome = _run(tmp_path / "digested", HashPasses.every())[1]
    assert _digests(sealed.manifest) == _digests(digested.manifest)
    assert sealed.manifest is not None
    assert all(fragment.expected != UNSEALED for source in sealed.manifest.sources for fragment in source.fragments)

    # What was published is a manifest a later ``verify`` checks in full, sheet by sheet.
    destination: UPath = ZPath(config.output_directory) / config.profiles[0].output_subdirectory
    schema: dict[str, pl.DataType] = _schema_of(destination / sealed.manifest.sources[0].sidecar_path)
    later: ManifestVerdict = verify_manifest(destination, sealed.manifest, {"sales": schema})
    assert later.valid
    assert all(verdict.kind == "valid" and verdict.expected_digest is not None for verdict in later.sources[0].fragments)


def _unsealed(tmp_path: Path) -> tuple[Preview, SourceFragments, dict[str, pl.DataType]]:
    """Write the workbooks without fragment digests and keep them, for sealing by hand."""
    config: ExportConfig = _config(tmp_path)
    options: RunOptions = RunOptions(scratch_root=ZPath(str(tmp_path / "scratch")), keep_scratch=True, hashes=HashPasses(fragments=False))
    preview: Preview = preview_profile(config, config.profiles[0], run_id=RUN_ID, instants=INSTANTS, options=options, write=True)
    source: SourceFragments = preview.produced.sources[0]
    return preview, source, dict(preview.produced.observations["sales"].frame.schema)


def test_unsealed_fragments_carry_the_digest_of_no_rows(tmp_path: Path) -> None:
    source: SourceFragments = _unsealed(tmp_path)[1]
    assert len(source.fragments) == 2
    assert all(fragment.expected == UNSEALED for fragment in source.fragments)


def test_sealing_fails_when_the_sheets_do_not_add_up_to_the_whole(tmp_path: Path) -> None:
    preview: Preview
    source: SourceFragments
    schema: dict[str, pl.DataType]
    preview, source, schema = _unsealed(tmp_path)
    elsewhere: SourceFragments = source.model_copy(update={"expected_whole": source.fragments[0].expected.model_copy(update={"digest_hex": "1" * 32})})
    verdict: SourceVerdict = seal_source(preview.scratch, elsewhere, schema)[1]
    assert all(fragment.valid for fragment in verdict.fragments)
    assert verdict.reassembly is not None
    assert verdict.reassembly.kind == "digest-mismatch"
    assert not verdict.valid


def test_sealing_reports_the_sheet_it_could_not_read_and_records_nothing(tmp_path: Path) -> None:
    preview: Preview
    source: SourceFragments
    schema: dict[str, pl.DataType]
    preview, source, schema = _unsealed(tmp_path)
    misheaded: SourceFragments = source.model_copy(update={"fragments": [source.fragments[0].model_copy(update={"column_names": ["nope"]}), source.fragments[1]]})
    returned: SourceFragments
    verdict: SourceVerdict
    returned, verdict = seal_source(preview.scratch, misheaded, schema)
    assert [fragment.kind for fragment in verdict.fragments] == ["columns-differ", "valid"]
    assert verdict.fragments[0].expected_digest is None
    assert verdict.reassembly is None
    assert not verdict.valid
    assert returned is misheaded


def test_the_command_line_defaults_to_the_production_setting() -> None:
    parsed: argparse.Namespace = build_parser().parse_args(["--config", "c.json", "run"])
    assert HashPasses(source=parsed.hash_source, fragments=parsed.hash_fragments, whole=parsed.hash_whole) == HashPasses()


def test_the_command_line_switches_every_pass() -> None:
    parsed: argparse.Namespace = build_parser().parse_args(["--config", "c.json", "--hash-source", "--no-hash-fragments", "--hash-whole", "run"])
    assert HashPasses(source=parsed.hash_source, fragments=parsed.hash_fragments, whole=parsed.hash_whole) == HashPasses(source=True, fragments=False, whole=True)
