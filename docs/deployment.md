# Deployment

This page covers running and operating altero. For a first local test, [Getting started](getting-started.md) is shorter.

## Choose how to run altero

| Method          | Best for                                   | Database                               |
|-----------------|--------------------------------------------|----------------------------------------|
| Docker Compose  | Easiest evaluation and normal self-hosting | PostgreSQL                             |
| Source checkout | Development or direct Python deployment    | SQLite by default; PostgreSQL optional |

For a server used by several people, prefer PostgreSQL.

## Database requirements

The bundled container meets the requirements. For a source installation:

- SQLite must support FTS5 with the trigram tokenizer. Migrations report an unsupported SQLite installation before proceeding.
- PostgreSQL needs the `pg_trgm` and `btree_gin` extensions, usually provided by its contrib package.

Migrations create the PostgreSQL extensions when the database user has
permission. Otherwise, ask the database administrator to run these in altero's
database:

```sql
CREATE EXTENSION pg_trgm;
CREATE EXTENSION btree_gin;
```

Index creation can make a large library's first migration take longer and use
additional disk space. A missing database feature stops the migration with an error.

## Docker Compose

The image is published as `ghcr.io/eseifert/altero`, so running altero needs no checkout and no build. The Compose file on its own is the deployment:

```sh
mkdir altero && cd altero
curl -fsSLO https://raw.githubusercontent.com/eseifert/altero/master/docker/compose.yaml
docker compose up -d
docker compose exec altero altero user add <username>
docker compose exec altero altero user password <username>
```

From a repository checkout, name the file where it lives instead:

```sh
docker compose -f docker/compose.yaml up -d
docker compose -f docker/compose.yaml exec altero altero user add <username>
docker compose -f docker/compose.yaml exec altero altero user password <username>
```

The stack contains PostgreSQL, altero and persistent attachment storage.

`altero user add` creates the account without a password, so `altero user password` follows it. The alternative is to create the first account in the browser: registration is open while the instance has no accounts at all, and the account that claims it administers the instance. See [Accounts](web/account.md).

The default `latest` image includes prereleases. For controlled upgrades, set
`ALTERO_IMAGE_TAG` to your chosen release tag in `.env` beside the Compose file.
Use `dev` only if you intend to follow development builds. The documentation
site's `latest` alias is managed separately from the container tag.

The altero API is published on the loopback interface by default. Put a TLS terminator or reverse proxy in front of it rather than exposing the application port directly.

The Compose stack publishes container port 8000 at host port 8000. Set `ALTERO_PUBLISH_PORT` to change the host port; leave `ALTERO_PORT` unchanged unless you also update the container mapping.

### Production settings to change first

Before putting real data on the instance:

1. Set a real `POSTGRES_PASSWORD`.
2. Set `ALTERO_PUBLIC_URL` to the URL users will actually open.
3. Terminate TLS in front of altero.
4. Decide whether outgoing email is required; see [Email](email.md).
5. Name the reverse proxy in `ALTERO_FORWARDED_ALLOW_IPS`; see [Behind a reverse proxy](#behind-a-reverse-proxy).

Put settings in **`.env` beside your Compose file**: `docker/.env` when using the repository layout.

To see the values Compose resolved:

```sh
docker compose -f docker/compose.yaml config
```

### Upgrade altero

**Pulling altero does not update PostgreSQL.** Check for database security
updates as part of the same maintenance window. When an update is due, follow
[Update PostgreSQL within a major version](#update-postgresql-within-a-major-version):
back up, pull and recreate `db`, verify its running version and complete any
applicable repairs before resuming altero.

1. Read the [changelog](https://github.com/eseifert/altero/blob/master/CHANGELOG.md) for changes between your installed and target releases. For older installations, also check [historical upgrade notes](release-history.md#historical-upgrade-notes).
2. Back up the database, attachment storage and configuration together; see [Backups](#backups).
3. Update `ALTERO_IMAGE_TAG` if you pinned the image, then pull and recreate the application:

   ```sh
   docker compose pull altero
   docker compose up -d
   ```

4. Check the logs and `/health`, then sync a test client before resuming normal use.

Run these commands beside a downloaded Compose file. In a repository checkout,
add `-f docker/compose.yaml` to each Compose command.

Migrations run automatically when the container starts. On failure, the
application exits instead of serving an incompatible database. Source
installations must update dependencies, rebuild the browser interface and run
`uv run alembic upgrade head` before restarting.
A server started on a database that was not migrated to its release, or one
migrated by a newer release, exits and says which migration it needs.

SMTP requires `ALTERO_PUBLIC_URL`; configure it before starting with email
enabled. Single sign-on and passkeys also depend on a stable public address.

Some older upgrades rebuild search indexes or rename stored files. Allow time
and free disk space. A rollback may require restoring **both** the database and
storage backup; running an older image alone is not a recovery plan.

Roll back by restoring that backup, not with `alembic downgrade`: not every
migration can be undone. Collection share links are stored only as digests of
their addresses, and a database taken back past the migration that made them so
keeps the digests, which an older release reads as addresses: every share link
made before the rollback stops working. Links made after the backup was taken
are lost with the backup either way.

### Update PostgreSQL within a major version

The database has its own security updates; pulling only the altero image leaves
it unchanged. Compose uses the moving `postgres:18-alpine` tag. After backing up
the database and attachments, update it during a maintenance window:

```sh
docker compose stop altero
docker compose pull db
docker compose up -d --wait db
docker compose exec db psql -U altero -d altero -c 'SHOW server_version;'
```

Check the reported version against the release you intend to install before
starting altero with `docker compose up -d altero`. In a checkout, add
`-f docker/compose.yaml` to each command. Use your configured database user/name
if you changed the defaults. A cached image or a registry still publishing an
update can leave the database on an older version even after a pull. A minor
update keeps the existing volume and needs neither `pg_upgrade` nor a reload.

The [November 12, 2026 PostgreSQL update](https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/)
ships security and correctness fixes in 18.7, 17.12, 16.16, 15.20 and 14.25.
PostgreSQL 14 has reached end of life; plan a major upgrade if you still use it.
altero also works with PostgreSQL 19, but Compose stays on 18: the image for a
new major version does not start on an older version's data. To move, dump the
database and restore it into 19, or use `pg_upgrade`.

Review the [18.7 release notes](https://www.postgresql.org/docs/release/18.7/)
and the notes for your installed major version before restarting clients.
altero's attachment full-text search uses a GIN index with `gin_trgm_ops` and
`btree_gin`. If you suspect the GIN corruption described by upstream, rebuild
that index **after updating PostgreSQL**, while altero is stopped:

```sh
docker compose exec db psql -v ON_ERROR_STOP=1 -U altero -d altero \
    -c 'REINDEX INDEX ix_item_fulltext_library_content_trgm;'
```

Allow time and free disk space; this command blocks access to the table while
rebuilding. The shipped schema has no GiST trigram indexes, partitioned tables
or unconstrained `bpchar` columns, so those separate repair instructions apply
only if you added them. For `missing chunk number` errors, upstream prescribes
reindexing the affected table, including its TOAST index. If you use PostgreSQL
incremental backups, take a new full backup after updating and base subsequent
incrementals on it. These repairs are operator maintenance, not altero schema
migrations; updating alone does not repair an already damaged index.

### Upgrade PostgreSQL across a major version

altero's migrations do not upgrade PostgreSQL's own on-disk data format.

Moving a PostgreSQL volume to a new major version requires a dump and restore, for example with `pg_dump` from the old server and `psql` into the new one. The PostgreSQL image will refuse an incompatible data directory rather than silently adopting it.

### Build the image instead of pulling it

To deploy local changes, build an image using the additional Compose file: `docker/compose.build.yaml` adds the build to the same deployment:

```sh
docker compose -f docker/compose.yaml -f docker/compose.build.yaml up -d --build
```

The build refreshes the Python and Node images within their supported version
series. Update the database image separately during maintenance using the
[PostgreSQL upgrade steps](#update-postgresql-within-a-major-version).

The result is `altero:local`. It uses the same project and volumes as the pulled stack. Continue using both Compose files when operating a local build.

### Try the image on its own

For a quick single-user trial, the image runs without Compose or PostgreSQL:

```sh
docker run -d --name altero -p 127.0.0.1:8000:8000 -v altero-data:/data ghcr.io/eseifert/altero:latest
docker exec altero altero user add <username>
docker exec altero altero user password <username>
```

The SQLite database is kept on the `/data` volume, beside the attachments. `ALTERO_DATABASE_URL` selects another database, as the Compose stack does. For a server used by several people, use the Compose stack instead.

## Podman

The image runs under Podman unchanged. Three things differ from Docker.

**It runs as UID 10001.** `/data` inside the image belongs to that user. A named volume inherits the ownership; a bind mount arrives with the host's instead, and altero then cannot write attachments. Under rootless Podman, hand the directory to the mapped user before starting the container:

```sh
podman unshare chown -R 10001:10001 /srv/altero/storage
```

On SELinux systems, mount it with `:Z` so the container gets a matching label.

**The port is the one above.** The container's own health check follows `ALTERO_PORT`, so an instance that moves it stays healthy; publishing `8090:8000` on the host needs no `ALTERO_PORT` at all.

**The health check needs the Docker image format.** Podman reads a health check out of an image only in that format; an OCI image carries no such field, and `podman healthcheck run` then answers `has no defined healthcheck`. The published image uses the Docker format, but an image built locally does not unless it is asked to:

```sh
podman build --pull=always --format docker -f docker/Dockerfile .
```

`podman-compose` runs `docker/compose.yaml` as it is. For Quadlet, a systemd unit or a NixOS `virtualisation.oci-containers` module, the settings are the ones [Configuration](configuration.md) lists, plus `ALTERO_DATABASE_URL` pointing at the PostgreSQL container over a shared network.

A worked NixOS example, with altero and PostgreSQL as `virtualisation.oci-containers` units on a shared Podman network, is posted in [Discussion #5](https://github.com/eseifert/altero/discussions/5#discussioncomment-18404764). It is one contributor's running configuration rather than a reference deployment.

For the tested configuration and its limits, see the
[recorded rootless Podman run](testing-podman.md#recorded-run).
Use the same procedure to contribute another result.

## From a source checkout

Requirements:

- A supported Python installation and [uv](https://docs.astral.sh/uv/). The required Python range and minimum uv release are declared in `pyproject.toml`.
- Node and npm to build the browser interface. Use the Node release selected by `web/.nvmrc`.
- A database meeting the [requirements above](#database-requirements).

Use current security updates for these tools.

Source installations also need ICU development libraries, `pkg-config` and a
C++ compiler to build PyICU, used for duplicate PDF matching. On Debian or
Ubuntu, install `libicu-dev pkg-config g++` before `uv sync`. The Docker image
includes the ICU runtime. See [PyICU's installation instructions](https://pypi.org/project/PyICU/)
for other systems.

SQLite is the default. For PostgreSQL outside Docker, install the extra dependency:

```sh
uv sync --extra postgres
```

Check out your chosen release tag before installing; the default branch contains development work. For a basic SQLite installation:

```sh
git clone https://github.com/eseifert/altero.git
cd altero
git checkout <release-tag>
uv sync --locked
npm --prefix web ci
npm --prefix web run build
cp config.example.py config.py
uv run alembic upgrade head
uv run altero user add <username>
uv run altero user password <username>
uv run altero
```

The default address is:

```text
http://127.0.0.1:8000
```

You can create an API key directly if needed:

```sh
uv run altero key add <username> --name laptop
```

The key is printed once and cannot be displayed again.

## What a small instance costs

Plan capacity for the application, database and growing attachment storage.
Memory use depends on traffic and library size; account for PostgreSQL
separately from the application process.

Attachment files are stored once per content digest even when several libraries
use them. **Administration → Storage** shows physical disk use, library totals
and missing files. Monitor free space and leave room for backups and migrations.

## Attachment storage

Use a normal filesystem that supports atomic renames for
`ALTERO_STORAGE_PATH`. Local disks and suitable NFS or SMB mounts can provide this.

> [!WARNING]
> Do not use object storage mounted through s3fs, goofys or rclone as the attachment directory. Uploads rely on atomic renames, which these mounts do not provide. Back up a filesystem-based store to object storage instead.

If startup reports that a destination already contains different bytes during
a legacy attachment upgrade, check the two paths named in the server log.
The migration leaves both files in place. Back up the database and attachment
store together before repairing the files. Verify which attachments reference
each path before restarting the upgrade.

## Health check

`GET /health` returns `200` and `status: "ok"` when the database is reachable.
The response also reports the application, API and schema versions and migration
revision. Use it for readiness monitoring. `jsonBackend` is `native` when esjson's
compiled library is in use; `fallback` means it could not be loaded and JSON is
handled more slowly by Python's own implementation. Set `ESJSON_REQUIRE_NATIVE=1`
to refuse to start instead.

An unavailable database returns `503` with `{"status": "error"}`. Inspect the
server logs for details.

## Configuration

Settings come from three places, in increasing order of precedence: the built-in defaults, a `config.py` module, and `ALTERO_`-prefixed environment variables.

```sh
cp config.example.py config.py                  # a source installation
ALTERO_PORT=9000 ALTERO_DEBUG=true uv run altero  # or a one-off override
```

In the Compose stack, every `ALTERO_` setting in `docker/.env` reaches the container.

[Configuration](configuration.md) lists every setting with its default, and how to set it in each of those places.

## Public URL

`ALTERO_PUBLIC_URL` should be the stable external URL of the instance, for example:

```text
https://altero.example.org
```

API object links and attachment upload/download URLs use this address, including
its HTTPS scheme, even when a reverse proxy connects to altero over HTTP. When
it is unset, those URLs use the request's address instead.

It becomes required in practice when you use features that generate callbacks or bind credentials to a host:

- OpenID Connect or SAML sign-in;
- passkeys;
- the authorization server, which refuses to serve its endpoints rather than guess the `iss` claim — see [Connecting other applications](oauth.md);
- SMTP, which refuses to start without it so account links cannot use an untrusted request host.

Changing the **host** of `ALTERO_PUBLIC_URL` invalidates existing passkeys. Changing only the scheme or port does not.

## Outgoing email

Email uses:

- `ALTERO_SMTP_URL`;
- `ALTERO_MAIL_FROM`; and
- `ALTERO_PUBLIC_URL`.

Without an SMTP relay, most messages are written to the log instead. Self-service password reset and approval-based registration require a relay and a public URL; their links never fall back to server logs.

See [Email](email.md) for relay URLs, Docker details, security notices and group digests.

## Single sign-on

OpenID Connect and SAML 2.0 providers are configured in **Administration → Sign-in providers**.

Set `ALTERO_PUBLIC_URL` first. The callback/redirect address shown in the administration screen is built from that value and must match the address registered with the identity provider.

See [Administration](administration.md#sign-in-providers).

## Group notifications

Group notifications are opt-in per member and per group.

Two settings control digest delivery:

```sh
ALTERO_GROUP_DIGEST_QUIET_PERIOD=900
ALTERO_GROUP_DIGEST_INTERVAL=60
```

`ALTERO_GROUP_DIGEST_INTERVAL=0` disables delivery. Activity is still recorded, so it can be delivered after the feature is re-enabled.

See [Email](email.md#group-notifications).

## Behind a reverse proxy

Configure your proxy to:

- Accept attachment uploads at least as large as `ALTERO_MAX_UPLOAD_MB` (1 GiB by default). A smaller proxy limit produces `413` errors.
  altero holds every other request body to what its route needs (64 KiB for signing in, registering and OAuth, 8 MiB for the rest of the browser interface, 128 MiB for the API), compressed or inflated, and answers `413` beyond it. Compressed bodies being inflated share 512 MiB per process, beyond which they get `503` with `Retry-After`; a library archive being restored is not limited, though what it unpacks to is. Limit request header size at the proxy, which altero does not do.
- Pass WebSocket upgrades for `/stream`, used by Zotero Desktop.
- Stream `/web/libraries/<id>/events` without buffering, used for live browser updates. Allow idle connections for at least a minute.
- Preserve altero's security headers and cache directives. Dynamic responses use `Cache-Control: no-store` by default because the same URL can return different accounts' data. Allow revalidation of `/app/sw.js` and `/app/manifest.webmanifest` on each visit.
- Pass the external `Host`, and overwrite `X-Forwarded-For` with the actual client address. With an `https://` `ALTERO_PUBLIC_URL`, a request for that host gets `Secure` cookies even when the proxy's forwarded scheme is not trusted.

Set `ALTERO_PUBLIC_URL` to the external HTTPS address. Set
`ALTERO_FORWARDED_ALLOW_IPS` to the connecting proxy's address so client IPs
and schemes are recognized. Trust only a proxy that overwrites client-supplied
forwarded headers. In a container network, this is usually a network address,
not `127.0.0.1`.

Run a **single application process** when using live updates: the desktop and
browser notification brokers are process-local.

The examples below show routing. Configure your TLS certificates and security
policy, including HSTS, at the proxy.

### nginx

```nginx
server {
    listen 443 ssl;
    server_name zotero.example.org;

    # Attachments. The default is 1m, which rejects most PDFs with 413.
    client_max_body_size 1024m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        # Overwritten, not appended: $proxy_add_x_forwarded_for would carry a
        # client-supplied header through, and altero believes this one.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # The streaming API. Same upstream, but the upgrade has to be passed on
    # explicitly and the connection lives longer than a request.
    location /stream {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
    }
}
```

### Caddy

```caddy
zotero.example.org {
    reverse_proxy 127.0.0.1:8000 {
        # Caddy appends the client to an X-Forwarded-For it was handed;
        # replacing it is what makes trusting the header safe.
        header_up X-Forwarded-For {remote_host}
    }
}
```

Caddy needs nothing said about WebSockets or body size: it passes an upgrade through as it stands and imposes no limit of its own.

### Traefik

```yaml
labels:
  - traefik.enable=true
  - traefik.http.routers.altero.rule=Host(`zotero.example.org`)
  - traefik.http.routers.altero.entrypoints=websecure
  - traefik.http.routers.altero.tls.certresolver=letsencrypt
  - traefik.http.services.altero.loadbalancer.server.port=8000
```

Traefik proxies the WebSocket without configuration and imposes no body limit. It replaces `X-Forwarded-For` with the address the connection came from unless `forwardedHeaders.trustedIPs` is set on the entry point, which is the behavior to keep.

Reaching altero by container name means both containers share a network, and the `ports:` publication in `docker/compose.yaml` is then unnecessary — remove it rather than exposing the application port beside the proxy.

### Tailscale

```sh
tailscale serve --bg 8000
```

`tailscale serve` terminates TLS for the machine's tailnet name, passes `Host` through, and sets `X-Forwarded-Proto` and `X-Forwarded-For` itself rather than appending to what the client sent. It connects from `127.0.0.1`, so:

```sh
ALTERO_FORWARDED_ALLOW_IPS=127.0.0.1
ALTERO_PUBLIC_URL=https://<machine>.<tailnet>.ts.net
```

Under Docker Compose, altero sees the Docker network's gateway instead of `127.0.0.1`; the access log shows the address to name.

## Rate limiting

The optional general request limiter is off by default. Password and
second-factor sign-in have separate, always-on protection described below.

Example: allow 600 requests per 60 seconds per API key:

```sh
ALTERO_RATE_LIMIT=600 ALTERO_RATE_LIMIT_WINDOW=60 uv run altero
```

Requests over the limit receive `429` with a whole-second `Retry-After`, which Zotero understands.

Unauthenticated requests are counted per client address. So are requests with a key that has not authenticated in the current window, as well as per key: made-up keys share their address's allowance. `/health` is never rate limited.

Streaming connections are limited separately and always, to 1,000 at once by default. A limit per client address is available but off by default, because clients behind one proxy or NAT share an address. See [Rate limiting and proxies](configuration.md#rate-limiting-and-proxies).

The limiter is process-local. `altero serve` runs one process and ignores `WEB_CONCURRENCY`, because streaming subscriptions and migration jobs are held in its memory. Use the reverse proxy or another edge component if you need a deployment-wide defensive limit.

### Sign-in backoff

Password and second-factor guesses have always-on protection shared across
workers and restarts. The first five account attempts and twenty address
attempts can proceed without waiting. Further guesses cause increasing pauses,
up to five minutes. Responses include `429` and `Retry-After`; a quiet period
of fifteen minutes resets the counters.

Username and email share the same account budget; changing aliases or requesting
another code does not bypass it. Once guesses through one alias have spent that
budget, signing in through the other is refused as a wrong password, without a
`429`, until the pause ends: a `429` there would confirm that both name one
account. Passkey and institutional sign-in do not use these password/code budgets.

Confirming the password again before a sensitive change, such as a new API key
or password, has a budget of its own per account, with the same pauses.

Configure [forwarded headers](#behind-a-reverse-proxy) correctly so users behind
a proxy are not all counted as one client address.

## Moving or restoring data

For whole-library export/import, migration from zotero.org and recovery after recreating a database, see [Administration](administration.md#library-transfer-and-recovery).

## Backups

Keep the database and attachment storage as one consistent backup. Stop altero
and other writers while taking it; for Compose, stop the application with
`docker compose -f docker/compose.yaml stop altero` and leave PostgreSQL running.
Use `pg_dump` for PostgreSQL, or copy the SQLite database while altero is stopped,
and copy the attachment storage before restarting the application.

Protect the database and its backups as credentials. Zotero API keys are stored
as issued, as the desktop client presents them unchanged on every request;
passwords, browser sessions and OAuth tokens are stored only as hashes. Anyone
who reads the database can use its API keys until they are revoked.

Keep configuration and the secrets needed to operate the instance with the
backup. Test a restore in a separate instance before relying on it. A
[library archive](administration.md#library-transfer-and-recovery) preserves
one library's data and files; it does not contain instance accounts or API keys.
