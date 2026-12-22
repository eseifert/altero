# Release validation history

These are historical records, not results for the current checkout. Keep the
release, client and tool versions attached to each result. For current operation,
use [Deployment](deployment.md); for new release checks, use the
[release checklist](https://github.com/eseifert/altero/blob/master/CONTRIBUTING.md#preparing-a-release).

## Historical upgrade notes

Read the changelog for every release between your installed and target versions.
These notes retain requirements that may matter when upgrading an older instance.

| Starting point or target | Action or effect |
| --- | --- |
| alpha.3 or earlier | Upgrading advances group-library versions once so desktops refresh cached permissions. Personal-library versions are unchanged. |
| beta.2 or earlier | The upgrade builds a full-text index. Allow additional time and disk space. |
| beta.5 or earlier | The first start reads and hashes attachment storage and renames snapshots by their archive digest. Keep free space for the largest snapshot if hard links are unavailable. Downgrading requires restoring storage as well as the database. |
| beta.6 to beta.7 | No database or storage migration was required. |
| beta.8 with SMTP | Set `ALTERO_PUBLIC_URL` before starting; SMTP without a public URL is refused. Account links no longer use request host headers. |
| beta.8 child-item repair | Child notes and attachments incorrectly filed in collections are repaired and receive new versions. Sync every desktop afterwards. Parents and attachment bytes remain intact. |
| rc.1 registration | Existing accounts remain admitted. Approval-based registration is opt-in and requires SMTP/public URL; new-password policy applies without changing existing passwords. See [Accounts](configuration.md#accounts). |
| rc.2 | Database migrations preserve long item sort values and add an opt-in OIDC email-verification setting. Browser migration now accepts only zotero.org. See [Provider settings](administration.md#provider-recipes). |
| rc.5 | A migration removes deletion records of items, collections and searches that exist again and gives those objects a new library version, so every desktop downloads them once more. Existing OAuth applications keep the device grant; new ones need `--device`. |
| rc.6 | Six migrations, none of which changes library versions. Usernames that differ only in case keep signing in by their exact spelling. Collection share links are stored as digests, which a downgrade cannot undo: restore the backup instead. `POST /groups/<id>/users` sends an invitation rather than adding the account. |
| rc.7 | No migration. An edit by an API client that sends the item's stored `dateModified` back is dated to the time of the edit. |
| OIDC issuer saved under beta.7 | If its trailing slash was removed, re-save the exact issuer from provider discovery after upgrading. Existing values cannot be repaired automatically. |

An old password-reset message with an incorrect host is not revoked by upgrading.
After setting the public URL, issue a fresh reset in **Administration → Accounts**
to replace the account's previous token.

## Recorded upgrade matrix

The migration CI job runs the full matrix and retains its JSON snapshots and
logs as `beta-upgrade-results`. On 2026-11-04, all fourteen local combinations
passed against target revision `b4e28a1c6709`:

| Starting release | Source commit | Starting revision | SQLite | PostgreSQL 18 |
|---|---|---|---|---|
| beta.1 | `f38036bdd8cf` | `d7cd57abc8a4` | pass | pass |
| beta.2 | `3c5963974153` | `d7cd57abc8a4` | pass | pass |
| beta.3 | `3299558b6af0` | `a3f1c6d2e8b4` | pass | pass |
| beta.4 | `11b928d4afc2` | `a3f1c6d2e8b4` | pass | pass |
| beta.5 | `8f1b1cf68d28` | `a3f1c6d2e8b4` | pass | pass |
| beta.6 | `9c0b5238536c` | `e5b8c1f07a26` | pass | pass |
| beta.7 | `920a388d75d7` | `e5b8c1f07a26` | pass | pass |

Nine deliberate losses were detected by assertion: item fields, note HTML,
child-membership repair, its watermark, a collection, settings, a deletion,
full text and downloaded attachment bytes. The byte check used a separate copy
over live HTTP; restoring its bytes made the intact snapshot pass again.
This local run does not establish a hosted CI result, historic dependency-lock
compatibility, downgrade safety or a full desktop acceptance run.


## Recorded release checks

### Release candidate 7 validation

Local checks on 2026-12-22 targeted `1.0.0-rc.7` on Linux with SQLite and
PostgreSQL 18.7, except where noted. The hosted run is the maintainer's after
pushing.

- All 5,037 backend tests passed with PostgreSQL, Keycloak and SimpleSAMLphp
  enabled, with no skips. Afterwards only a hover color changed in the
  interface, and nothing in the server.
- The 111 tests that need PostgreSQL also passed on PostgreSQL 19.0.
- All 1,520 frontend unit tests, template types, Ruff, Ty and the strict
  documentation build passed. The catalog validator checked 59 catalogs with
  zero errors or warnings.
- Of 301 Chromium desktop and phone cases, 300 passed. The other could not load
  the library page because the machine's network interfaces changed during the
  run (`ERR_NETWORK_CHANGED`); it passed when repeated. One note case was
  skipped on the phone; it now runs there and passes. The ten registration
  cases passed with a local SMTP sink.
- All 354 desktop source-replay checks passed against the pinned Zotero 10.0.11
  sources. Verification covered 31 original client functions and the
  dataserver source pinned at `2d4ed78`. The network consumer review check
  also passed.
- Two real profiles of the official Zotero 10.0.11 Linux build passed all 40
  acceptance scenarios, 465 phases, on each database: SQLite before the version
  change, PostgreSQL after it. The PostgreSQL scenarios ran in several groups
  after the machine ran out of memory during the first attempt.
- All 28 populated upgrade cells passed, from beta.1 through rc.6 on both SQLite
  and PostgreSQL. The same upgrades passed on PostgreSQL 19.0.
- The wheel, extracted on its own ahead of the editable checkout, reported
  `1.0.0rc7` and the native JSON backend in `/health`, served `/app/`, its
  script, stylesheet and a font, and answered authenticated API writes and
  reads, a bibliography among them, over real HTTP. The release metadata and
  artifact checks passed for the wheel and source archive.

### Release candidate 6 validation

Local checks on 2026-12-15 targeted `1.0.0-rc.6` on Linux with SQLite and
PostgreSQL 18.4, except where noted. CI requires PostgreSQL 18.7; the hosted
run is the maintainer's after pushing.

- All 4,923 backend tests passed with PostgreSQL, Keycloak and SimpleSAMLphp
  enabled, with no skips, on the refreshed dependencies.
- All 1,505 frontend unit tests, template types, Ruff, Ty 1.4 and the strict
  documentation build passed. The catalog validator checked 59 catalogs with
  zero errors or warnings.
- All 296 Chromium desktop and phone cases passed on Playwright 1.66, and the
  ten registration cases passed with a local SMTP sink.
- All 354 desktop source-replay checks passed against the pinned Zotero 10.0.10
  sources. Verification covered 31 original client functions and the
  dataserver source pinned at `c767845`. The network consumer review check
  also passed, with no errors or stale reviews among 89 consumers.
- Desktop acceptance with the official Zotero build was **not** repeated for
  this candidate; the most recent run is the one recorded for rc.5 below.
- All 26 populated upgrade cells passed, from beta.1 through rc.5 on both
  SQLite and PostgreSQL.
- The wheel, extracted on its own ahead of the editable checkout, reported
  `1.0.0rc6` and the native JSON backend in `/health`, served `/app/`, its
  script, stylesheet and a font, and answered authenticated API writes and
  reads, a bibliography among them, over real HTTP. The release metadata and
  artifact checks passed for the wheel and source archive.

### Release candidate 5 validation

Local checks on 2026-12-05 targeted `1.0.0-rc.5` on Linux with SQLite and
PostgreSQL 18.4, except where noted. CI requires PostgreSQL 18.7; the hosted
run is the maintainer's after pushing.

- All 4,519 backend tests passed with PostgreSQL, Keycloak and SimpleSAMLphp
  enabled, with no skips, after the upgrade to citeproc-py 0.13.0.
- All 1,482 frontend unit tests, template types, Ruff, Ty and the strict
  documentation build passed. The catalog validator checked 59 catalogs with
  zero errors or warnings.
- All 294 Chromium desktop and phone cases passed. Ten separate registration
  cases also passed with a local SMTP sink. After the citeproc-py upgrade, the
  28 library cases, which include a server-rendered citation, passed again.
- All 333 desktop source-replay checks passed against the pinned Zotero 10.0.10
  sources. Verification covered 31 original client functions and the
  dataserver source pinned at `a30cfee`. The network consumer review check
  also passed.
- Two real profiles of the official Zotero 10.0.10 Linux build passed all 40
  acceptance scenarios, 465 phases, on each database: SQLite against
  `e99cab8`, PostgreSQL against `265df87`. After `265df87` only the version
  number and the citeproc-py version changed in server code; desktop sync
  requests no citations. See the
  [matrix](client-compatibility.md#successfully-tested-matrix).
- All 24 populated upgrade cells passed, from beta.1 through rc.4 on both
  databases, preserving the library and attachment bytes through subsequent
  writes and a restart. The runner now replays release candidates as well.
- Empty-database Alembic upgrades and schema checks passed on both databases.
  The source archive and wheel passed inventory checks. The wheel, installed
  alone into a fresh environment with citeproc-py 0.13.0, served `/health`,
  the app shell, JavaScript, CSS and a font over HTTP, accepted an
  authenticated library write and rendered it as a disambiguated bibliography.

### Release candidate 4 validation

Local checks on 2026-11-30 targeted `1.0.0-rc.4` on Linux with SQLite and
PostgreSQL 18.7, except where noted.

- All 4,429 backend tests passed with PostgreSQL, Keycloak and SimpleSAMLphp
  enabled, with no skips.
- All 1,476 frontend unit tests, template types, Ruff, Ty and the strict
  documentation build passed. The catalog validator checked 59 catalogs with
  zero errors or warnings.
- All 294 Chromium desktop and phone cases passed. Ten separate registration
  cases also passed with a local SMTP sink.
- All 333 pinned desktop source-replay checks passed. Verification covered 31
  original client functions and the pinned dataserver source. The network
  consumer review check also passed.
- Two real profiles of the official Zotero 10.0.8 Linux build passed all 40
  acceptance scenarios, 465 phases, on each database; PostgreSQL used the
  existing 18.4 container. Zotero 10.0.9 had no published Linux build. The
  pinned client and source checks still use 10.0.7.
- All sixteen populated beta upgrade cells passed. The direct upgrade from
  the previous release candidate also passed on both databases, preserving
  the library and attachment bytes through subsequent writes and a restart.
- Empty-database Alembic upgrades and schema checks passed on both databases.
  The source archive and wheel passed inventory checks. The isolated wheel
  served `/health`, the app shell, JavaScript and a font over HTTP, and
  accepted an authenticated library write that could be read back.

### Release candidate 3 validation

Local checks on 2026-11-25–26 targeted `1.0.0-rc.3` on Linux with
PostgreSQL 18.7 and SQLite.

- All 4,054 backend tests passed with PostgreSQL, Keycloak and SimpleSAMLphp
  enabled.
- All 1,459 frontend unit tests, template types, Ruff, Ty, the dependency lock
  and the strict documentation build passed. The catalog validator checked
  59 catalogs with zero errors or warnings.
- All 294 Chromium desktop and phone cases passed. Ten separate registration
  cases also passed with a local SMTP sink.
- All 333 pinned desktop source-replay checks passed. Verification covered 31
  original client functions and the pinned dataserver source. The network
  consumer review check also passed.
- Two real Zotero 10.0.7 profiles passed the baseline, schema corpus, credential,
  file and recovery scenarios on each database. The 126 phases covered schema
  types, library convergence, credential changes, attachment conflicts and
  interrupted sync.
- A separate run with the official Zotero 10.0.8 Linux build passed 33 baseline
  and file phases on PostgreSQL. The pinned client and source checks still
  use 10.0.7.
- All sixteen populated beta upgrade cells passed. The direct upgrade from
  the previous release candidate also passed on both databases, preserving
  the library and attachment bytes through subsequent writes and a restart.
- Empty-database Alembic upgrades and schema checks passed on both databases.
  The source archive and wheel passed inventory checks. The isolated wheel
  served the app shell, compressed JavaScript and a font over HTTP, and
  accepted an authenticated library write that could be read back.

### Release candidate 2 validation

Local preparation on 2026-11-16–17 targets `1.0.0-rc.2`, using Python 3.14.10,
Node 24.22.1, SQLAlchemy 2.0.57 and PostgreSQL 18.7:

- The full backend suite passes 3,991 cases with PostgreSQL, Keycloak and
  SimpleSAMLphp enabled, without skips.
- All 1,459 frontend unit tests, template types, Ruff, Ty, the dependency lock
  and strict docs pass. Catalog validation checks 59 catalogs with zero errors
  or warnings; this does not establish native-speaker approval.
- The complete Chromium desktop/phone matrix passes all 294 cases without
  retries, skips or flaky results. Ten separate registration cases pass with
  a genuine local SMTP sink, including refusal/retry, proof replay, restart,
  approval, enrollment and lost committed replies.
- All 333 pinned desktop source-replay checks and the network-consumer review
  gate pass. Source verification covers 31 original client functions and the
  independently pinned dataserver reference.
- Two actual Zotero 10.0.7 profiles pass the baseline and schema corpus on each
  database: 30 phases covering parent/child objects, all schema item types,
  attachment bytes, offline edits, trash and deletion.
- All sixteen populated beta.1–beta.8 upgrade cells pass on SQLite and fresh
  PostgreSQL databases. Separate rc.1-to-rc.2 checks pass on both databases,
  preserving files, permissions and library state, subsequent writes and
  repeat startup.
- The wheel and source archive pass the release inventory checks and carry
  matching browser assets and the licensed offline password list. Empty-database
  migrations and `alembic check` pass on both databases. Real HTTP from the
  isolated wheel verifies its import path, version, browser assets/font,
  authenticated reads/writes and attachment bytes. Additional HTTP probes accept
  higher client object versions, reject stale ones and retain long titles/dates
  with their sort order on both databases.

The full desktop conflict and recovery matrix remains the recorded beta.7 run
below; this candidate's baseline checks do not replace it. Broader non-Linux,
Podman and arm64 runtime coverage is not claimed. Hosted CI must pass for the
preparation commit before tagging; publication remains separate.

### Release candidate 1 validation

Local preparation on 2026-11-12–13 used Python 3.14.10, Node 24.22.1,
SQLAlchemy 2.0.57 and PostgreSQL 18.4:

- The full backend run passes 3,923 cases with PostgreSQL, Keycloak and
  SimpleSAMLphp enabled, without skips. Six additional source-archive output
  regressions pass in the 32-case release-check suite.
- All 1,445 frontend unit tests, template types, Ruff, Ty and strict docs pass.
  Catalog validation reports zero errors and missing new registration copy in
  57 catalogs; those messages fall back to English. Further translation review
  remains deferred.
- The complete Chromium matrix passes all 270 desktop/phone cases without
  retries, skips or flaky results, using unchanged built assets throughout.
- Ten Chromium desktop/phone registration cases pass without skips or retries,
  using a genuine local SMTP sink. They cover verification, approval, enrollment,
  rejection/replay, Arabic-direction cancellation, accessibility, restart,
  lost committed replies and SMTP refusal/retry with durable mail limits.
  A separate genuine PostgreSQL HTTP/SMTP run reaches ordinary sign-in and
  library access only after approval and password enrollment.
- All 333 pinned desktop source-replay checks and the network-consumer manifest
  check pass. Two actual Zotero 10.0.7 credential scenarios pass on each database:
  48 phases covering browser linking, revocation/relinking, expired/cancelled
  linking, reduced key access and preservation of pending desktop edits.
- All sixteen populated beta.1–beta.8 upgrade cells pass on SQLite and fresh
  PostgreSQL databases, ending at `1.0.0rc1` and revision `c9f532ad410b`.
  They preserve files, permissions and library state through repeat startup.
- Artifact inspection rejects browser diagnostics and local state; the rebuilt
  source archive excludes them even when they remain in the workspace. The wheel
  and source archive carry matching browser files and the licensed offline
  password list. Real HTTP from the isolated wheel verifies its import path,
  version, blocklist, browser assets/font and authenticated API writes/reads.

PostgreSQL 18.7 was announced during preparation, but its Alpine image was
unavailable from the registry. These checks establish 18.4 results, not patched
18.7 coverage; follow the [PostgreSQL update instructions](deployment.md).
The full desktop matrix remains the recorded beta.7 run below. This candidate's
credential checks do not replace it. Broader non-Linux, Podman and arm64 runtime
coverage is not claimed. Hosted CI and publication remain separate.

### Beta.8 validation

Local release preparation on 2026-11-08 used Python 3.14.10 and Node 24.22.1:

- The full backend run passes 3,718 cases with PostgreSQL, Keycloak and
  SimpleSAMLphp enabled and no skips, using SQLAlchemy 2.0.57. Real HTTP checks
  cover account links with a forged request host and SQLite pool cleanup
  after an SSE disconnect.
- All 27 new session/policy/workflow checks pass, together with the affected
  285-case backend suite and focused linking regressions. Two real Keycloak
  HTTP cases cover OIDC and SAML sign-in, provider proof, API-key creation and
  archive restore. Chromium separately passes SSO-only sign-in, forced OIDC
  reauthentication, key issuance, an authenticated write and archive restore;
  local credential controls are absent in account and administrator screens.
- All 2,265 frontend unit tests pass, together with template types and the
  production build. Note/attachment checks cover returning to a parent beyond
  the first page and changing scope or collection during a pending write.
- The complete 414-case browser matrix passes in one local job: 207 desktop
  and 207 phone cases, with no retries, skips or flaky results. Desktop cases
  have a 30-second budget and phone cases 60 seconds.
- Ruff formatting/lint, Ty and the strict documentation build pass.
- All 333 pinned desktop source-replay checks pass without skips. Verification
  uses separate clean checkouts of the pinned Zotero and dataserver revisions;
  the network-consumer manifest check also passes.
- All fourteen populated upgrade cells pass: beta.1 through beta.7 on SQLite
  and newly created PostgreSQL databases, including bytes, permissions, writes
  and repeat startup, using SQLAlchemy 2.0.57. All end at beta.8 and revision
  `c8f17a2d904e`.
- The wheel/source-archive inventory check passes. Real HTTP from the isolated
  wheel serves `/health` (`1.0.0b8`), `/app/`, its assets and a font, and accepts
  an authenticated item write/read with the wheel ahead of the editable source.
- Beta.8 Podman and arm64 runtime checks remain unverified.

The full two-profile desktop matrix remains the recorded beta.7 run below;
source replay and browser checks are separate evidence.

### Beta.7 validation

Local release checks on 2026-10-30 used Python 3.14.10, uv 0.13.6 and
Node 24.22.1:

- The full Python suite passed 3,452 tests with no skips or warnings, including
  concurrency checks against a fresh disposable PostgreSQL database.
- The pinned Zotero 10.0.7 source-replay suite passed 333 tests with no skips.
- Ruff formatting/lint, Ty, the locked dependency check and strict documentation
  build passed. The web interface passed 1,921 tests, types and production build.
- The complete Chromium suite passed 136 desktop/phone cases with no skips,
  failures or flaky results, including axe, fonts, RTL gestures and mixed text.
- Pinned Zotero and dataserver source verification passed for 31 client
  functions. The network-consumer review gate covered 324 files and 88 consumers,
  with no parse errors or stale reviews.
- Empty-database migrations and `alembic check` passed on SQLite and PostgreSQL,
  using separate disposable databases.
- A populated beta.6 SQLite database upgraded to the extracted beta.7 wheel.
  Items, note HTML, collections, settings, deletions, object and library versions,
  a search for `über`, and attachment download headers and bytes were unchanged.
  A subsequent write advanced the library by exactly one version.
- The wheel built through the source archive retained all 611 browser files.
  Real HTTP from its isolated extraction served `/health` (`1.0.0b7`), `/app/`
  with its Content-Security-Policy, the index's assets and a local font. The
  service worker and manifest required revalidation. Authenticated API reads
  and writes passed, including `sandbox` and `nosniff` headers, and a three-step
  attachment upload downloaded with identical bytes.

The [recorded desktop matrix](client-compatibility.md#successfully-tested-matrix)
passed all 36 scenarios on both SQLite and PostgreSQL with Zotero 10.0.7 on
Linux: 72 combinations and 838 phases, including the schema corpus. Both
full runs used fresh state against the beta.7 release candidate on 2026-10-30.
Hosted CI and multi-architecture image publication still need checking after
pushing; no tag was created locally.

### Beta.6 validation

Local release checks on 2026-10-28 passed, on Python 3.14.10, uv 0.13.6 and
Node 24.22.1:

- The full Python suite: 3,227 tests, no skips and no warnings,
  including concurrency checks against a fresh disposable PostgreSQL database.
- The optional desktop source-replay suite: 323 tests, no skips, against the
  pinned Zotero 10.0.6 source.
- The web interface: 1,734 tests, types and production build, after `npm ci`
  installed exactly the lockfile. The end-to-end suite passed 78 tests in
  Chromium at desktop and phone sizes, including uploading, replacing and
  renaming a file and trashing and restoring a note under an item, with no
  Content-Security-Policy violation and no serious or critical axe finding.
- Pinned Zotero and dataserver source verification (30 client functions), plus
  the network-consumer review gate: 324 files, 88 consumers, no parse errors or
  stale reviews.
- Ruff formatting/lint, Ty, the locked dependency check and strict documentation
  build.
- Upgrades from beta.5: both migrations apply to a SQLite database created and
  filled by beta.5, and `alembic check` finds no drift. The first start renamed
  the stored web snapshot to the digest of its own bytes and a second start left
  it alone. Items with their versions, the library version, a setting, a
  deletion record, a search for `über` and both files' download headers and
  bytes were identical before and after, and a write moved the library on by
  one version.
- The wheel built through the source archive: all 587 browser files survived,
  and real HTTP from the extracted wheel served `/health` (`1.0.0b6`), `/app/`
  with its Content-Security-Policy, the index's assets and a font, and the
  service worker and manifest with `no-cache`. Authenticated API reads and
  writes passed, with `sandbox` and `nosniff` on their answers, and a file
  uploaded by the three-step protocol downloaded with the same bytes.

The [recorded desktop matrix](client-compatibility.md#successfully-tested-matrix)
has 68 SQLite/PostgreSQL combinations and 794 phases with Zotero 10.0.6 on Linux,
run against the release candidate: all 34 scenarios pass on both databases, each
database in a single run. Remote CI and multi-architecture image publication
must still be checked after pushing.
