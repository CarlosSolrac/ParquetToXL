# Shared project error boundary

Expected refusals from separate packages need one stable type for the CLI to catch per profile.
Without it, the handler either names every package exception and must change whenever a new one
appears, or catches `Exception`/`ValueError` and hides programming defects.

| Option | Assessment |
| --- | --- |
| Catch every known package exception in `pqx_pipeline.cli` | Rejected: the orchestration layer must track every package's error vocabulary. |
| Catch a broad built-in exception | Rejected: programming mistakes can become ordinary exit-3 refusals. |
| Share a project base in `pqx-common` | Chosen: every package root derives from `PqxError`, and the CLI catches it at the profile boundary. |

`pqx-calendar` now depends on `pqx-common` only for this base exception. It remains free of Polars,
frame types and I/O; no calendar logic moves into the common package. The CLI continues to catch
`NotImplementedError` explicitly because balanced planning is intentionally not wired into a run.
It no longer catches bare `ValueError`.
