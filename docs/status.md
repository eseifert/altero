# What works

Use this page to check whether altero supports your workflow. For installation,
start with [Getting started](getting-started.md).

Ordinary Zotero Desktop synchronization is the main target. Automated desktop
acceptance runs on Linux. Basic sync has community reports on Windows and
macOS; broader conflict and recovery coverage on those platforms remains
unverified. Mobile apps need a separate build pointed at your server.

The project is in release-candidate testing. Keep current library backups.
Back up the server database and attachment storage together before upgrading.
Recorded results and their limits are in
[desktop compatibility checks](client-compatibility.md),
[Podman testing](testing-podman.md#recorded-run) and
[release validation history](release-history.md).

## User-facing capabilities

| Capability                                | Status | Notes                                                                                                                    |
|-------------------------------------------|:------:|--------------------------------------------------------------------------------------------------------------------------|
| Zotero Desktop synchronization            |   ✅   | Items, collections, tags, saved searches and deletions                                                                   |
| Notes and annotations                     |   ✅   | Included in normal item synchronization                                                                                  |
| Attachment file sync                      |   ✅   | Files stored once per digest                                                                                             |
| Full-text upload and search               |   ✅   | Uses the database rather than Elasticsearch                                                                              |
| Group libraries                           |   ✅   | Includes group policy and membership                                                                                     |
| My Publications                           |   ✅   | Includes browser publishing and profile pages                                                                            |
| Citations and bibliographies              |   ✅   | CSL-based styles and Zotero-compatible formats                                                                           |
| Zotero export formats                     |   ✅   | API and browser export support                                                                                           |
| Browser interface                         |   ✅   | Library browsing, item and note editing, file uploads, account settings, groups and administration; installable as an app |
| OIDC and SAML browser sign-in             |   ✅   | Sign-in only; never a v3 API credential                                                                                  |
| OAuth 2.0 and OIDC provider               |   ✅   | Scoped tokens for third-party applications, confinable to chosen libraries and collections; requires a stable public URL |
| Passkeys and optional second factors      |   ✅   | Passkeys require a stable public URL                                                                                     |
| Verified-email registration and approval |   ✅   | Opt-in; SMTP/public URL required, with durable abuse limits and optional domain restrictions; CAPTCHA deferred |
| Import a personal library from zotero.org |   ✅   | Preserves object keys and versions                                                                                       |
| Zotero iOS and Android apps               |   ⚠️   | Unofficial: needs a build pointed at altero; Android reported working on a device, iOS untested                          |

## Synchronization and API behavior implemented

altero implements the parts of the v3 API needed by the desktop client, including:

- API-key authentication and per-library permissions;
- OAuth 2.0 access tokens as a second credential for the same endpoints;
- personal and group library discovery;
- item, collection, saved-search and tag reads;
- `json`, `atom`, `keys` and `versions` response formats;
- pagination, sorting, `since` and version-aware conditional requests;
- item, collection and saved-search writes with version preconditions;
- deleted-object synchronization;
- library settings;
- attachment full text;
- the three-step attachment file protocol;
- the streaming API at `/stream`;
- My Publications and publication visibility;
- citations, bibliographies, CSL JSON and Zotero export formats;
- group creation, membership and group policy;
- rate limiting when enabled; and
- API version negotiation.

The compatibility reference documents behavior that differs from the public API documentation or that had to be learned from the real client or server: [Compatibility notes](compatibility.md).

Three explicit choices: [library tag counts include trash](compatibility.md#tag-counts-and-the-trash),
[group renames notify clients](compatibility.md#group-renames-notify-connected-clients),
and [altero exposes Unfiled in the browser](compatibility.md#the-desktop-clients-three-extra-views).

## Additional altero features

The browser adds account management, collection-sharing links, group activity,
per-member restrictions, configurable retention and storage reporting. Library
archives and migration from zotero.org support moving data between servers.
See the [web guide](web-interface.md) and [administration guide](administration.md).

## Sign-in and authorization verification

Live integration tests cover Keycloak and SimpleSAMLphp sign-in, and Authlib
as a client of altero's authorization server. Other provider recipes are
explicitly marked unverified in [Administration](administration.md#provider-recipes).

The recorded OpenID Foundation assessment passed Config OP but did not pass
Basic OP. altero is not OpenID-certified; see [results and limits](oidc-conformance.md).

## Not implemented

- Storage quotas: usage is reported, but no per-library quota is enforced.
- Continuous replication with zotero.org in either direction. The existing personal-library import is a one-time copy; [one-way refresh remains future work](compatibility.md#continuous-sync-with-zoteroorg).
- Zotero's **Note HTML** and **Note Markdown** translators. These create a note rather than an ordinary bibliography/export response.
- Zotero-hosted read-aloud speech synthesis and credit services (`/tts/...`).
- Legacy password-to-key creation (`POST /keys`); use desktop browser linking or an API key.
- Adding items to a collection by posting their keys to `/collections/{key}/items` (answered with 405); set each item's `collections` instead.
- Legacy `removestoragefiles`; synced attachment removal follows item deletion.
- Partial file uploads (`PATCH <prefix>/items/<key>/file` with `algorithm=`), which send a binary diff against the stored file; no Zotero client uses them, and every upload sends the whole file.
- In My Publications, the attachment files (`publications/items/<key>/file`, `file/view`, `file/view/url`) and the tag listing (`publications/items/tags`); the items and their children are served.
- `<prefix>/items/<key>/file/view/url`, which tells where zotero.org would redirect a reader; `file/view` answers with the file itself, as [described in the file protocol](compatibility.md#the-location-has-to-be-a-credential).
- `GET <prefix>/fulltext/index` and the `Zotero-Full-Text-Reindexing` header, which report zotero.org's search-index rebuilds; altero searches the database directly and has no index to rebuild.
- Atom for groups (`format=atom` on `/groups/<id>` and `/users/<id>/groups`); groups are served as JSON, as [described with Atom](compatibility.md#atom).

## Known limits

- With SQLite, sorting by title, creator or another text field puts capitals before lower case and accented letters last. PostgreSQL sorts by the database's locale.
- A tag whose name contains `/` cannot be read or renamed by its own address (`<prefix>/tags/<name>`). Listing, filtering and syncing it work.
- Copying an item to another library in the browser leaves out PDF annotations and the images inside notes. The desktop copies both.
- Without HTTP/2, a browser opens at most six connections to a server, and each open library tab holds one for live updates. Serve altero over HTTP/2 to use more tabs; see [Deployment](deployment.md).
- Setting an account's password as an administrator does not email its owner.

## Client requests without a reference server implementation

Two client behaviors do not have a corresponding implementation in the public dataserver source:

- `GET /retractions/list`; and
- the streaming WebSocket service.

altero currently answers the retractions request with `404`. Zotero logs the failure and continues syncing. The streaming API is implemented from the published protocol and observed client behavior.

## Library versions and concurrent writes

Writes to a library are serialized. A request that changes the library
advances its version once, even if it changes several objects. An unchanged
batch keeps the previous version. Zotero uses the library version to decide
which changes to fetch.

See [Database schema](schema.md#concurrency) for the implementation details.
