# Generic ordered transactional carry-set manager (FR #12 candidate)

This repository is isolated external tooling for the ordered FR #6 -> FR #7 -> FR #9 carry candidate. It packages reviewed protected-source contributions against frozen upstream `e444d165807f489b5c1ab8e4a612c8d09c2e67a2` without installing or activating them. Its updater integration is derived from the exact live managed-Node baseline and preserves `/root/.hermes/node/bin/node` 22.23.1 plus `/root/.hermes/node/bin/npm` 10.9.8. See `RUNBOOK.md`, `VERIFICATION.md`, `ACTIVATION_MANIFEST.json`, and `ROLLBACK.md`.

The implementation stage is not production acceptance. Independent QA is required, and activation/restart/canaries remain separately authorized.
