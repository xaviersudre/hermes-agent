# FR #15 updater/executor receipt interface

This directory defines fixture-only JSON response interfaces consumed by the local release state manager. It contains no updater, remote client, deployment logic, service control, or executable adapter.

## Binding

The external orchestrator constructs an authority document for exactly one candidate. Canonical JSON means UTF-8 JSON with sorted keys and separators `,` and `:`. The response `request_sha256` is SHA-256 over those canonical authority-document bytes.

A remote-promotion response must identify the fixed fork and exact `refs/heads/fr15/candidate-<candidate_commit>` ref. An activation response must identify the fixed protected target, exact candidate, successful gateway and WebUI canaries, and preserved rollback evidence. The manager performs additional cross-field checks beyond JSON Schema, including candidate/ref and request/authority equality.

The example files under `fixtures/` are inert schema fixtures. Their identities are test values, not authority, receipts from real operations, or permission to execute an operation.

Authority documents are accepted only when their canonical SHA-256 equals a separately configured trust anchor (`FR15_TRUSTED_REMOTE_AUTHORITY_SHA256` or `FR15_TRUSTED_ACTIVATION_AUTHORITY_SHA256`), and their authority-ID UTC must exactly match the corresponding promotion or activation-readiness record time. Kind-bound authority tokens are separate inputs, passed to the CLI only through `FR15_REMOTE_AUTHORITY_TOKEN` or `FR15_ACTIVATION_AUTHORITY_TOKEN`; state stores the authority document and receipt for full semantic journal revalidation but never the token. Missing, mismatched, placeholder, stale, or candidate-mismatched trust anchors, authority, tokens, and receipts fail closed.
