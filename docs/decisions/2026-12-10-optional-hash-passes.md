# Optional hashing passes

**Status:** decided 2026-12-10.

## Context

Hashing is about 85% of a run (1M rows: 192 s under cProfile, of which `hash_dataframe` 98 s and
the sidecar's description 65 s). A run hashes the same rows five times:

1. the source frame as read, into the sidecar;
2. the converted frame, into the sidecar's ToExcel record;
3. every sheet at write time, into `Fragment.expected`;
4. the arranged converted frame at write time, into `SourceFragments.expected_whole`;
5. every sheet read back, by verification.

#2 and #5 are the proof. #1 feeds nothing: no code reads the source frame's digests. #4 always
equals #2, because the digest is a sum over rows and arranging only reorders them.

## Decision

`pqx_pipeline.hash_passes.HashPasses` holds three switches, carried by `RunOptions.hashes` and the
CLI's `--[no-]hash-source`, `--[no-]hash-fragments` and `--[no-]hash-whole`. The defaults are the
production setting:

| Pass | Switch | Production | When off |
| --- | --- | --- | --- |
| #1 | `source` | off | The sidecar records the source's columns with empty `hashes` and `dataframe_hashes` |
| #3 | `fragments` | **on** | Each fragment carries `UNSEALED` until `seal_source` records its read-back digest |
| #4 | `whole` | off | `expected_whole` is the sidecar's ToExcel `dataframe_hashes[0]` |

The code for every pass stays; `HashPasses.every()` turns them all on for tests, which assert that
every setting publishes the same digests.

Library functions keep their old behaviour by default (`build_sidecar(hash_source=True)`,
`write_profile(digest_fragments=True, digest_whole=True)`); only the run applies the production
setting.

## Why #3 stays on

Turning it off was offered and declined. Without it:

- a failure says the source does not add up, not which sheet is wrong;
- a row written to the wrong sheet of the right source still adds up, so a partitioning bug passes.

The switch exists, and works, for a run that accepts that trade.

## How a run without #3 verifies

`pqx_verify.fragments.seal_source` reads every sheet back, digests it, and records that digest as
the fragment's `expected`. It then checks the sum against `expected_whole`. The manifest is built
from the sealed fragments, so a later `pqx verify` checks the published export sheet by sheet as
usual.

The two sides stay independent: the read-back digests come from the workbooks, and the
whole-source digest from the sidecar's description of the source before it was arranged or written.

`UNSEALED` is the digest of no rows rather than an `Optional` on `Fragment.expected`. The manifest
model stays as strict as it was, and a placeholder that leaked into a published manifest would fail
closed: verification would find rows where it claims none. For an empty sheet it is the true digest.

## Alternatives rejected

- **Deleting the passes.** The user asked to keep them for tests.
- **Configuration fields.** They would change the resolved configuration hash and rebuild every
  export, for a choice that changes no published digest.
- **`Optional` fragment digests.** Every reader of a manifest would have to handle a digest that a
  published manifest must never lack.

## Consequences

- A production sidecar no longer carries source-frame digests. Nothing reads them; selection and
  validation read only the ToExcel record.
- The run hashes three times instead of five: #2, #3 and #5.
