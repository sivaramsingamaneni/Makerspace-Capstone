# Portable Inventory Fixture Package (`inventory-fixtures-v1`)

This HTTP-only package seeds the approved **initial dataset lifetime** of
`makerspace-v2-local-integration`. The manifest is pinned to SHA-256
`95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`.
A replacement dataset requires a new approved dataset identity and handles.
Do not copy an old journal into a replacement environment.

The package contains the approved manifest, the CLI, and mock-only tests.
Independent offline reacceptance and a separately approved fresh live run are
pending. macOS instructions are source-supported and have not been executed.

## Prerequisites

Use a fresh, separately approved integration cluster and apply its approved
migration revision `d5e2a8c1f409` and runtime grants. The client uses exactly
`http://127.0.0.1:8000/api/v1` with Origin `http://127.0.0.1:3000`.
It cannot attest the physical PostgreSQL database. Start only through the
guarded integration entrypoint.

Seed the synthetic auth actors **before** starting the integration server.
The seed and server share the integration operator lock. From the repository
root, with the applicable private integration environment exported:

```sh
uv --directory backend run --no-sync --no-env-file python -m app.cli.integration seed-auth --target integration
uv --directory backend run --no-sync --no-env-file python -m app.cli.integration serve --target integration --port 8000
```

Use the one-shot seed only on the freshly provisioned environment. Supply
synthetic administrator and optional student passwords through the private
interactive prompts. A terminal that cannot provide non-echoing input is refused.

## Commands

These single-line examples work in PowerShell and POSIX shells, once the
locked backend environment is available:

```sh
uv --directory backend run --no-sync --no-env-file python -m app.cli.inventory_fixtures plan --target integration --dataset-id makerspace-v2-local-integration
uv --directory backend run --no-sync --no-env-file python -m app.cli.inventory_fixtures run --target integration --dataset-id makerspace-v2-local-integration
uv --directory backend run --no-sync --no-env-file python -m app.cli.inventory_fixtures recover --target integration --dataset-id makerspace-v2-local-integration
uv --directory backend run --no-sync --no-env-file python -m app.cli.inventory_fixtures verify --target integration --dataset-id makerspace-v2-local-integration --verify-student
```

- **plan** verifies the pinned manifest and, when present, the local journal.
  It does not authenticate or contact the backend. `--manifest` may select
  a byte-identical copy. `--expected-manifest-sha256` can assert the approved
  digest; supplying a different digest cannot authorize execution.
- **run** verifies empty Inventory collections and absence of prior Inventory
  audit events before fresh execution. Before a partial resume it verifies the
  committed prefix and its W11 results. An already completed run rechecks the
  full current fixture and original W11 snapshots without redispatching completed
  operations. Any unresolved operation halts further business dispatch.
- **recover** is business-state read-only. It accepts a committed W11 result
  only when the original response matches the expected operation and handle.
  Unknown, conflicting, or malformed outcomes halt. Interrupted non-W10
  operations remain unresolved for manual reconciliation, even if an object
  happens to match the expected slug, SKU, or activity state. The runner
  provides no override, replacement key, automatic mutation replay, or reset.
- **verify** is business-state read-only. With a complete compatible journal it
  checks exact fixture entities and relationships, movements, Inventory audit
  evidence, classifications and reports, and all 18 W11 snapshots. Without a
  journal it explicitly reports partial verification; original handles and
  outcomes remain unverified. `--verify-student` checks active student catalog
  identities. HTTP does not prove database-internal ACLs, retention flags,
  direct row counts, or physical database identity.

Authentication in these commands may create session and auth audit rows.
Use fresh acceptance infrastructure for `run`. The populated persistent
integration dataset is outside fresh-run scope.

## Journal, locking, and durability

The default is
`~/.makerspace-v2-integration/private/fixture-journals/inventory_fixture_journal.json`.
`--journal` can select a different JSON filename in that same dedicated
directory. Journal v2 binds the authenticated actor, exact ordered operations,
canonical handles, alias provenance, and original verified snapshots. A v1
journal or inconsistent evidence is refused and kept intact.

There is one dataset lock for that directory, independent of journal filename.
The runner uses `msvcrt.locking` on Windows and `fcntl.flock` on POSIX and
holds the lock across authenticated execution, recovery, and verification.
Use one local OS account and one operator. This is not distributed coordination
and independent API writers can still change the dataset.

Keep the directory private to the operator. POSIX checks owner permissions on
the directory and files. Windows requires a user-only NTFS ACL supplied and
verified by the operator. The runner does not set Windows ACLs. It rejects
detectable file aliases and unsafe file types.

Journal writes use unique exclusive temporary files, file flush and fsync,
atomic replacement, and POSIX directory fsync where supported. A persistence
error halts execution. These checks support conservative recovery after a
process crash. Windows has no portable directory fsync through this runner,
and power-loss durability depends on the filesystem and storage device.

## Fresh live acceptance options

The existing guards require PostgreSQL at `127.0.0.1:5434`, database
`makerspace_v2_integration`, owner `makerspace_v2_integration_user`, and
runtime `makerspace_v2_integration_runtime`. Port `5435` is unsupported.
Reserve HTTP port `8000`. Use PostgreSQL 15 and the approved private extension
schema, migration and ACL setup. Both options require separate authorization.

1. Prefer a disposable host or VM with its own loopback namespace, private
   credentials, storage/index directories, volume, and new journal. Confirm
   ports and capacity for the database, one backend worker, and fixture logs.
   Use the pinned identity only for this isolated initial lifetime.
2. For same-host acceptance, obtain explicit outage and exclusive port-reuse
   approval. Inventory original container, volume, health, and configuration
   before stopping services. Preserve the original volume and use a distinct
   temporary container and volume, private credentials, journal, and
   storage/index paths under a separate OS home if needed. Restore by stopping
   only temporary services, restarting the original container and guarded
   backend with the original configuration, and independently verifying the
   original environment. Approval must cover setup, dispatch, restoration,
   and any cleanup.

Keep V1, main V2, regression test databases, and the populated persistent
integration dataset outside the acceptance run.
