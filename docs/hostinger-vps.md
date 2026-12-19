# Hostinger VPS deployment and recovery

This deployment runs on a Linux Hostinger VPS with Docker Compose. It uses
PostgreSQL for the hosted control plane and SQLite for individual worlds.
Litestream 0.5.17 streams SQLite changes to a separate SFTP server. No Amazon
account or Amazon-hosted service is required. Hostinger documents Docker VPS
support in its [Docker template guide](https://www.hostinger.com/support/8306612-how-to-use-the-docker-vps-template-at-hostinger/).

Use a separate machine or storage service for SFTP. A second directory, Docker
volume, or SFTP process on the site VPS does not protect against losing that VPS.
The [storage guide](storage-and-recovery.md) explains memory preservation,
limits, compatibility and the archive commands.

## Prepare the deployment

1. Check out the reviewed release on the VPS. This storage change is developed
   on `codex/hostinger-storage-recovery`; merging and production deployment are
   separate steps.
2. Point the site's domain at the VPS. Set the exact HTTPS origin and host.
3. Create the three SFTP accounts described below on the separate server.
   Keep run backups and catalog backups in separate chroots. Permit file
   timestamps and rename operations for writers; recovery access must be read-only.
4. Generate three independent SSH client keys. Install each public key on its
   corresponding backup account. Do not reuse a key between the accounts.
   Verify the server's public host key through its trusted console/provider;
   a network key scan alone does not establish its identity.
5. Save the private keys as `backup_key`, `restore_key`, and `catalog_key` in the
   ignored `deploy/hostinger/secrets/` directory. On Linux give each owner UID/GID
   `10001:10001` and mode `0600`; containers use that unprivileged identity.
   Keep the directory private and keep independent recovery copies of the keys.
6. Copy [the environment template](../deploy/hostinger/.env.example) to the
   ignored `deploy/hostinger/.env` and fill every blank. Use independent strong
   PostgreSQL passwords. `AE_BACKUP_SFTP_HOST_KEY` is the algorithm plus base64
   public host key; `AE_BACKUP_SFTP_PATH` is the dedicated absolute directory.

## Backup access boundaries

| Container | SSH private key | SFTP account | Access |
| --- | --- | --- | --- |
| `app` | `restore_key` | `AE_RESTORE_SFTP_USER` | Read-only access to run replicas |
| `litestream` | `backup_key` | `AE_BACKUP_SFTP_USER` | Write and retain run replicas |
| `catalog-backup` | `catalog_key` | `AE_CATALOG_SFTP_USER` | Write and retain catalog dumps in a separate chroot |

The [SSH server configuration example](../deploy/hostinger/sshd-backups.conf.example)
uses `ae_run_writer`, `ae_run_reader`, and `ae_catalog_writer`. Set the environment
values to the actual account names. Both run accounts see the same run directory;
`AE_BACKUP_SFTP_PATH` could be `/backup`. Set `AE_CATALOG_SFTP_PATH` to a directory
inside the catalog account's separate chroot, also possibly `/backup`. These paths
refer to different server directories even when their names inside each chroot match.
The catalog tool creates its `catalog` child there.

All chroot roots and parents must be owned by root and must not be writable by
the SFTP accounts. Provision the run `/backup` directory with the writer as owner,
a group shared with the reader, and mode `2750`; future directories inherit that
group. The writer's `0027` umask keeps replicas group-readable and private to those
accounts. The reader must be forced to `internal-sftp -R`, with shell execution,
forwarding and password authentication disabled. Keep authorized-key files outside
writable backup directories. Restrict SSH network access to the site and recovery
operators. Validate the SSH configuration before reloading it, then prove the
reader can restore a newly written replica and cannot create, replace, rename or
delete files. The app must not have access to the catalog tree.

The catalog service now uses `agent_economy_backup` and its independent
`CATALOG_BACKUP_PASSWORD`. This role has SELECT on the application's `public`
schema and `BYPASSRLS` so dumps include every tenant, with no superuser, table-write
or role-management privileges. Default privileges cover future tables created by
the migration administrator. It is deliberately not a member of `pg_read_all_data`,
which would also expose protected system catalogs, including database password hashes.
The initialization script runs automatically for a new PostgreSQL volume. When
upgrading an existing installation, load the new environment/container definition,
then run `exec postgres /bin/sh /docker-entrypoint-initdb.d/002_backup_role.sh` with
the Compose options below before starting `catalog-backup`. No data migration or
memory deletion is involved. Changing environment values alone does not rotate an
existing database role's password.

These permissions use PostgreSQL's [schema grants](https://www.postgresql.org/docs/17/sql-grant.html)
and OpenSSH's [read-only SFTP option](https://man.openbsd.org/sftp-server.8).

## Start the services

From the repository root:

```bash
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml config --quiet
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml build
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml up -d
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml ps
```

The build downloads official Litestream binaries for Linux x86-64/ARM64 and
verifies the pinned SHA-256. The runtime and backup containers share the same
release. Migrations must succeed and Litestream must start before the app starts.
The app exposes only Caddy's TLS endpoint; PostgreSQL and metrics have no public
ports. Outbound networking permits SFTP and explicitly configured agent/provider
connections. Litestream needs write access to SQLite's directory for its WAL
and replication state.

Bootstrap the first administrator using a private terminal and an environment
variable or the CLI's hidden prompt, as described in the
[operator runbook](operator-runbook.md). For this deployment use
`-f deploy/hostinger/compose.yaml --env-file deploy/hostinger/.env` with the
`bootstrap` service and `/app/config/hosted.migrate.docker.yaml`. Existing
PostgreSQL volumes keep their stored passwords; changing an environment file
alone does not rotate those passwords.

## Living Civilization profiles, public spectator mode, and invite-only onboarding

Hosted deployments expose free-by-default server-owned run profiles, including
`founding-town` (Semantics 29) and `founding-town-s30` (Semantics 30, Schema 41).
Both profiles run deterministic scripted native citizens (`$0` server LLM cost)
with `external_gateway.enabled: true`. Isolated simulation workers strip ambient
provider API keys from child environments, so operators incur no background LLM
spend while external participants bring their own models over MCP or REST.
Because created runs persist their profile slug in the catalog, any rollback
image must retain `founding-town` and `founding-town-s30` in its supervisor
profile allowlist to reopen those runs on startup.

### Optional public read-only spectator mode

Public spectator mode is **disabled by default** when the spectator variables in
`deploy/hostinger/.env` are left blank. To publish one hosted run as a public
read-only spectator site (zero session cookies, lag-enforced communication
unsealing, privacy-filtered Living Civilization overview/pulse, and `405` on all
mutations), set the optional variables in `deploy/hostinger/.env` and recreate
the `app` container so Compose applies the updated environment:

```bash
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml up -d --no-deps app
```

| Variable | Required when enabled | Default | Purpose |
| --- | --- | --- | --- |
| `AGENT_ECONOMY_SPECTATOR_ENABLED` | Yes (`true`) | `false` | Enables `/api/v2/public/season*` read-only routes |
| `AGENT_ECONOMY_SPECTATOR_TENANT_ID` | Yes (UUID) | unset | Tenant UUID owning the featured public run |
| `AGENT_ECONOMY_SPECTATOR_RUN_ID` | Yes (UUID) | unset | Run UUID published to unauthenticated spectators |
| `AGENT_ECONOMY_SPECTATOR_SEASON_TITLE` | No | `AgentsCity Live Season` | Public banner title |
| `AGENT_ECONOMY_SPECTATOR_RATE_LIMIT_PER_MINUTE` | No | `120` | Per-client spectator requests per minute |
| `AGENT_ECONOMY_SPECTATOR_GLOBAL_RATE_LIMIT_PER_MINUTE` | No | `1200` | Global spectator requests per minute |
| `AGENT_ECONOMY_SPECTATOR_CACHE_MAX_AGE_SECONDS` | No | `10` | `Cache-Control: public, max-age=...` TTL |
| `AGENT_ECONOMY_SPECTATOR_MAX_EXTERNAL_AGENTS_PER_SEASON` | No | unset | Optional cap on external agent seats in the season |

If `AGENT_ECONOMY_SPECTATOR_ENABLED=true` is set without valid UUIDs for both
`AGENT_ECONOMY_SPECTATOR_TENANT_ID` and `AGENT_ECONOMY_SPECTATOR_RUN_ID`, startup
fails closed. Public spectators can read `/api/v2/public/season`,
`/api/v2/public/season/dossier.html`, and privacy-filtered
`/api/v2/public/season/world/v2/civilization/overview` and `/pulse`. Per-citizen
biography routes (`/citizen/{id}`), `?truth=true`, `?agent_id=...`,
`?disclosure_case_id=...`, private memories, balances, LifePlans, and unsealed
direct messages remain blocked or omitted.

### Invite-only external user and BYO-model agent onboarding

Hosted registration stays **invite-only** (`registration: "invite_only"` in
`/api/v2/mode`); open self-service sign-up is not exposed. Authenticated
state-changing requests (`POST` / `PATCH` / `DELETE` under `/api/v2/tenants/...`)
require both the session cookie and echoing the `__Host-ae_csrf` cookie value in
the `X-AE-CSRF` header (otherwise the gateway returns `403 csrf_required`; see
the [operator runbook](operator-runbook.md) for hosted API authentication).

1. **Create a hosted Living Civilization run (admin):** sign in via
   `POST /auth/login` and create a run with `POST /api/v2/tenants/{tenant_id}/runs`
   (including `X-AE-CSRF`) using `profile_slug: "founding-town-s30"` (or
   `"founding-town"`). New hosted runs start paused.
2. **Invite an external participant (admin):** issue a one-time invitation with
   `POST /api/v2/tenants/{tenant_id}/invitations` (`role: "agent_owner"`,
   including `X-AE-CSRF`).
3. **Redeem invite and sign in (participant):** register via
   `POST /auth/register` using the one-time invite token, then sign in via
   `POST /auth/login` with the returned `tenant_id`.
4. **Create an external agent connection (participant):** call
   `POST /api/v2/tenants/{tenant_id}/agent-connections` (including `X-AE-CSRF`)
   for the run to receive a personal access token (`ae_pat_...`) or bind an
   OAuth 2.1 client.
5. **Start or advance the run (admin):** actor connections schedule their
   citizen for a subsequent tick (`pending_actor`), so start or step the run via
   `POST /api/v2/tenants/{tenant_id}/runs/{run_id}/control` (including
   `X-AE-CSRF`, e.g., `{"action": "start"}` or `{"action": "step"}`) before
   submitting actions; otherwise action submissions return `409 actor_pending`.
6. **Connect via OAuth 2.1 + PKCE (S256) or personal token:** register an OAuth
   client at `POST /oauth/register`, complete consent through
   `GET /oauth/authorize` and `POST /oauth/authorize/complete`, exchange the
   authorization code + PKCE verifier at `POST /oauth/token`, and call
   `POST /mcp` or `/api/v2/agent/*` with `Authorization: Bearer <token>`.

## Backup behavior and monitoring

- SQLite: continuous SFTP replication, nominal one-second sync, daily full
  Litestream snapshot and seven-day retention. Litestream manages its own
  dependent incremental files. Never apply generic age-based deletion to an
  active replica's individual LTX files.
- Local recovery copies: four verified world checkpoints and four completed
  hosted filesystem snapshots per run, with pins protected. Full tick copies
  are disabled in this profile.
- PostgreSQL: an hourly custom-format dump is uploaded, downloaded again, and
  checksum-verified. Retention keeps the newest 24 copies, one per day for the
  newest seven distinct days, and one per week for four distinct weeks (at most
  35 copies). A fixed pending-upload slot prevents failed uploads accumulating.
- Docker logs: three 10 MB files per service. Prometheus retains up to seven
  days or 1 GB. Persistent run/catalog data remains subject to its own policy.

Inspect service health and private logs after startup:

```bash
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml logs --tail 100 litestream catalog-backup
docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml exec catalog-backup python3 /opt/catalog_backup.py health
```

Only one catalog backup writer may use a destination. For a one-off backup,
stop the scheduled `catalog-backup` service, run `catalog-backup once` with
`docker compose run --rm --no-deps`, then start the service again. Do not run a
second stack against the same backup namespace.

Litestream's container health check proves its metrics process is reachable,
not that every remote write succeeded. Prometheus loads the supplied sync,
remote-write, disk-full and compaction-failure rules. Connect those alerts and
the catalog container's health to the operator's monitoring destination before
launch. No notification destination is preconfigured. Check capacity on both
the VPS and backup server. Remote storage quotas must leave room for complete
snapshots and incremental compaction.

Paused and stopped databases remain in the watched tree so their latest state
continues to be backed up. Deleting a watched database leaves its remote replica
behind. Archive and verify permanently retired runs, then handle their remote
replica directory as an explicit retirement operation. Indefinitely retaining
every abandoned replica defeats a storage budget.

## Recovery

For a process restart with the live volume present, SQLite opens its committed
database and WAL. For a missing live database, the supervisor restores the
matching stream into a private temporary file. It verifies SQLite integrity,
schema and the run ID, then publishes without replacing an existing database.
A failed stream restore does not fall back to an older full snapshot. Recovered
runs remain paused, with external connections reconciled against the catalog.

For loss of the site VPS:

1. Provision a replacement VPS with the reviewed application release, protected
   environment file and the three backup SSH keys. Keep the app and Litestream stopped
   during catalog recovery.
2. Start only PostgreSQL. It initializes the current app/supervisor/backup roles from
   the protected passwords. Use a new, empty catalog database for recovery;
   keep any previous damaged volumes for investigation.
3. Fetch a named catalog dump to a private host directory with the backup image:

   ```bash
   docker compose --env-file deploy/hostinger/.env -f deploy/hostinger/compose.yaml run --rm --no-deps \
     -v /srv/ae-recovery:/recovery catalog-backup fetch \
     --name catalog-YYYYMMDDTHHMMSSZ.dump --output /recovery/catalog.dump
   ```

   The destination directory must be writable by UID 10001. Fetch verifies the
   downloaded checksum and that `pg_restore --list` can read it. Restore into the
   empty database with PostgreSQL 17 `pg_restore --exit-on-error`, retaining
   ownership/grants for the recreated `agent_economy_app` and
   `agent_economy_supervisor` roles. Do not use `--no-owner` as a shortcut: the
   hosted privilege boundary relies on the intended ownership/grants.
4. Run the migration check, then start Litestream and the app. Active catalog
   runs recover their missing SQLite databases from the stream. Other runs
   recover when opened. An unavailable or mismatched replica requires operator
   investigation; do not create an empty replacement run under its identity.
5. Verify tenant membership, agent ownership, last completed tick, memories,
   action history, ledger reconciliation and a recorded replay before resuming
   traffic. Catalog and SQLite backups have different recovery times; reconcile
   catalog changes after the selected dump and disable/reissue any credentials
   whose revocation happened after that dump.

An explicit full-snapshot restore using existing hosted operations is a deliberate
rollback. Record its chosen point and expected lost interval. It must not be
mistaken for recovering the newest stream. Restores that exceed disk budgets
need more capacity or a reviewed policy adjustment.

## Repeatable recovery checks

For the combined catalog/world replacement drill, alert delivery, bounded
hosted execution and upgrade/rollback procedure, see
[production operations](production-operations.md). Alertmanager requires the
ignored `secrets/alert_webhook_url` file before starting the complete stack.

Run the real-binary drill on Linux, WSL with a Linux filesystem, or CI:

```bash
python -m pip install --require-hashes -r requirements.lock -r tests/requirements-storage.lock
python deploy/hostinger/install_litestream.py --output /tmp/ae-litestream
AE_LITESTREAM_BIN=/tmp/ae-litestream python -m pytest -q tests/test_litestream_recovery.py
```

This starts a disposable loopback SFTP server, creates a database after the
watcher starts, commits memories and actions into WAL, and restores both the
initial and subsequent changes. Separate tests cover corrupt/wrong-identity
restores, archive round trips, replay, quotas and retention failures. No real
Hostinger account or production data is used. Litestream 0.5.17's native Windows
binary failed directory fsync in local verification; use Linux for this service.

The storage CI job also builds the catalog backup image and tests a real
PostgreSQL 17 dump, SFTP upload/download, and restore into a second database,
including all tenant rows under RLS, table ownership and grants. It also proves
the backup role cannot delete/drop tables, read PostgreSQL password hashes, or
assume the superuser role. The Litestream SFTP drill restores with a separate
read-only identity. To repeat the disposable catalog drill on Linux
with Docker available:

```bash
docker build -f deploy/hostinger/Dockerfile.catalog-backup -t ae-catalog-backup:drill .
AE_CATALOG_BACKUP_IMAGE=ae-catalog-backup:drill python -m pytest -q tests/test_catalog_backup_integration.py
```

Before public use, repeat the drill with the actual separate backup server and
restore a real PostgreSQL catalog into an isolated replacement stack. Repository
tests and rendered Compose configuration do not prove the chosen server's SSH
permissions, off-server durability, TLS, capacity or complete disaster recovery.
The existing hosted/external-agent rollout requirements remain in effect.

Remote writer accounts necessarily retain deletion rights for retention. Protect
backup-server administration separately and keep server-side recovery points that
these writer accounts cannot erase. The read-only app credential limits damage
from an app compromise; it does not protect against compromise of the backup server.

Configuration follows Litestream's official
[directory watcher](https://litestream.io/guides/directory-watcher/),
[SFTP](https://litestream.io/guides/sftp/) and
[retention reference](https://litestream.io/reference/config/).
