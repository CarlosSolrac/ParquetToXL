# Copilot instructions — ParquetToXL

Converts Parquet sources into Excel workbooks whose contents can be *proved* to match the source after the source is gone. A uv workspace of eleven `pqx-*` packages under `packages/`. Read `docs/backlog.md` first: it lists what is left and what has been decided.

## Build, test, lint

Run all three before calling work done (they are exactly what `.github/workflows/ci.yml` runs):

```bash
uv sync --locked --all-groups --all-packages   # fails if uv.lock drifted from a pyproject
uv run pre-commit run --all-files              # ruff, format, declarations, pyright, mypy
uv run pytest --cov --cov-report=term-missing --cov-branch --cov-fail-under=100
```

- Single package / test while iterating: `uv run pytest packages/<name> -q`, or `uv run pytest path/to/test_file.py::test_name -q`. The full sweep takes ~75s.
- Individual tools: `uv run ruff check . && uv run ruff format .`; `uv run python -m tools.check_declarations packages tools`; `uv run pyright`; `uv run mypy packages tools` (the declaration checker and mypy need explicit paths).
- Coverage must be 100% statement and branch. The gate is the CLI flag (no `fail_under` in `pyproject.toml`). An unreachable branch should be deleted, not exempted.
- CI runs only on `pull_request` and pushes to `main`, so the local run is the only signal on a feature branch.

## Architecture

Dependency flow: `pqx-common` → `pqx-frame` / `pqx-excel` / `pqx-calendar` / `pqx-staging` → `pqx-sidecar`, `pqx-plan` → `pqx-verify`, `pqx-report` → `pqx-pipeline` (staleness, ingest, bucketing, write, orchestrator, `pqx` CLI). `pqx-testing` is dev-only (shared pytest plugin/fixtures) and deliberately outside `coverage.source`.

Ideas the code assumes:
- **Additive identity**: fragment digests sum (mod 2^128) to the whole-source digest. So partitioning must be total and disjoint, row filters/column projection are out of scope, and a temporary column must never reach exported data.
- **Four timestamps** (T1 source mtime, T2 sidecar written, T3 config modified, T4 export completed): compare with `!=` where a restore could move a clock backwards, always via `truncate_to_second`.
- **Two independent markers**: the sidecar means *described*, the receipt means *exported*. Never let one claim the other's work.
- **Ownership before deletion**: reconciliation deletes unclaimed files in a profile's output dir only because the receipt proves ownership, the lease is held, and `delete_names` accepts only single path segments.
- **Verify before publish**, from scratch, with sources already deleted.

Specs: `docs/export-pipeline-spec.md` (pipeline, phases), `docs/partitioning-spec.md`, `docs/library-spec.md`, `docs/export-config.schema.json` (Pydantic models must agree; `tools/build_config_corpus.py` regenerates `docs/export-config-corpus.json`), `docs/decisions/*.md`. Tests marked "Frozen tests" in their module docstring are the spec: if one looks wrong, stop and report rather than editing it. After finishing work, annotate the spec section and add a decision record for non-obvious choices.

## Conventions no linter states

- **Annotate every variable before its first binding**, enforced by `tools/check_declarations.py`. Includes instance attributes (`total: int` in the class body) and loop targets (`row: Row` before `for row in rows`). Exempt: comprehension/generator targets, `except ... as`, walrus, imports, `def`/`class`, parameters.
- **Closed vocabularies are `Literal` + `Final`, never `Enum`.**
- **Pydantic config goes in class keywords**, not `model_config`: `class Thing(BaseModel, extra="forbid", frozen=True)`, repeated on every subclass.
- **Regexes anchor with `\A` and `\Z`**, never `^`/`$`.
- **Clocks are injected**: no library code calls `datetime.now()`; instants arrive as required keyword args. Only `pqx_pipeline.cli.main` reads the clock (and takes `now=`).
- **Paths are `UPath`, built with `ZPath` from `pqx_common.paths`** (destination may be SMB/Azure Blob). Excel writers and `fast_excel_reader` are local-only (`str(path)`).
- **No `print`** outside `tools/` and `gates/`; output goes to an injected `TextIO`.
- Style: 220-char lines, Google docstrings, double quotes; everything documented and strictly typed. Untyped dependencies get a stub under `stubs/`.

## Git

Commit messages are imperative prose explaining *why* (look at `git log`). Never put a model identifier in commits, PR bodies, or code comments. Don't open a PR unless asked.
