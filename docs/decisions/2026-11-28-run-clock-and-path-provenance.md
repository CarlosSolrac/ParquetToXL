# Run clock and path provenance

The same timestamp cannot describe when a run started, when it described its sources, when it
finished publishing, and when it finished reporting. Passing one precomputed instant through all
four stages made every report duration zero and made the lease's run-length TTL impossible to
expire during a real run.

| Choice | Reason |
| --- | --- |
| Inject a `Callable[[], datetime]` into the CLI and run boundary | Tests can advance time deterministically; production samples time only when a lifecycle event occurs. |
| Sample the shared sidecar timestamp after staging | It represents the describe phase, while preserving one T2 value for every sidecar in a run. |
| Sample export time immediately before checking the lease | The lease protects reconciliation, so its expiry decision must use the current time after workbooks have been published. |
| Require the CLI's actual config path to flow into published records | Neither `ExportConfig` nor the output directory can infer where a validated in-memory model was loaded from. |
| Use `<in-memory>` when a direct run has no config path | A truthful marker is preferable to recording the unrelated output directory. |
| Give selection the configured sidecar directory | Source mtime is read from the original source, while the description is read from the location where the run wrote it. |

`main(now=...)` remains a fixed-clock convenience for callers that need deterministic timestamps.
Callers that need to exercise elapsed lifecycle time inject `clock=` instead.
