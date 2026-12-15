"""The set of routes the server exposes.

Restructuring a route module has twice silently dropped an endpoint, and under
PEP 649 a dependency annotation that no longer resolves does not raise — FastAPI
quietly treats the parameter as a missing query parameter and answers 400. This
inventory turns both failures into a red test.
"""

from fastapi import FastAPI
from fastapi.routing import APIRoute, _IncludedRouter

#: Every endpoint, as (path, method). Library-scoped paths are listed once with
#: the /users prefix; each is also served under /groups.
EXPECTED = [
    ("/health", "GET"),
    # The web interface. Cookie-authenticated and deliberately outside the v3
    # API; see altero/api/routes/web.py.
    ("/web/config", "GET"),
    ("/web/auth/register", "POST"),
    ("/web/auth/login", "POST"),
    ("/web/auth/totp", "POST"),
    ("/web/auth/verify", "POST"),
    # A second factor sent by mail, and the way to ask for it when the
    # authenticator is the one that cannot be reached.
    ("/web/auth/code", "POST"),
    ("/web/auth/code/resend", "POST"),
    ("/web/auth/factor", "POST"),
    # Asking for a link to set a password, where the operator allows it, and
    # setting one from a link. Both answer without a cookie, like the
    # confirmation link: the token is the whole credential.
    ("/web/auth/forgot", "POST"),
    ("/web/auth/reset/lookup", "POST"),
    ("/web/auth/reset", "POST"),
    # Signing in against somebody else's directory. Both answer without a
    # cookie: they are navigations, and the state parameter resolving to a row
    # this server wrote is what makes the callback genuine. See
    # altero/api/routes/webidentity.py.
    ("/web/auth/sso/{slug}/start", "GET"),
    ("/web/auth/sso/{slug}/callback", "GET"),
    # Connecting an identity or proving a session again: a signed-in browser
    # with the CSRF token, answering with where to send it.
    ("/web/auth/sso/{slug}/start", "POST"),
    # Where a SAML assertion is posted back. Answers with no cookie and no
    # CSRF token because it cannot have either: the HTTP-POST binding makes it
    # a cross-site POST, and SameSite=Lax sends nothing with one. The signed
    # assertion and its InResponseTo are what make it genuine.
    ("/web/auth/saml/{slug}/acs", "POST"),
    # Verified link/reauth handoff: state plus the existing browser session.
    ("/web/auth/saml/{slug}/complete", "GET"),
    # Passkeys. The sign-in pair answers with no session -- a passkey sign-in
    # starts with nobody claiming to be anybody, which is what makes account
    # enumeration impossible here. See altero/api/routes/webpasskeys.py.
    ("/web/auth/passkey/options", "POST"),
    ("/web/auth/passkey/verify", "POST"),
    ("/web/auth/passkey/factor/options", "POST"),
    ("/web/auth/passkey/factor", "POST"),
    ("/web/auth/verify/resend", "POST"),
    ("/web/auth/session", "GET"),
    ("/web/auth/logout", "POST"),
    ("/web/registration", "GET"),
    ("/web/registration/apply", "POST"),
    ("/web/registration/verify", "POST"),
    ("/web/registration/enroll", "POST"),
    ("/web/registration/resend", "POST"),
    ("/web/admin/registrations", "GET"),
    ("/web/admin/registrations/{request_id}/approve", "POST"),
    ("/web/admin/registrations/{request_id}/reject", "POST"),
    ("/web/registration/cancel", "POST"),
    ("/web/registration/logout", "POST"),
    ("/web/account", "GET"),
    ("/web/account", "PATCH"),
    ("/web/account/locale", "PUT"),
    ("/web/account/locales", "GET"),
    ("/web/account/proof", "POST"),
    ("/web/account/password", "POST"),
    ("/web/account/email", "POST"),
    ("/web/account/email-codes", "POST"),
    ("/web/account/email-codes", "DELETE"),
    ("/web/account/totp", "POST"),
    ("/web/account/totp/confirm", "POST"),
    ("/web/account/totp/disable", "POST"),
    ("/web/account/sessions/{session_id}", "DELETE"),
    ("/web/account/sessions/revoke-others", "POST"),
    ("/web/account/keys", "GET"),
    ("/web/account/keys", "POST"),
    ("/web/account/keys/{key_id}", "DELETE"),
    # The directories this account can sign in through, and detaching one.
    ("/web/account/identities", "GET"),
    ("/web/account/proof", "GET"),
    ("/web/account/identities/{identity_id}", "DELETE"),
    # The passkeys on this account.
    ("/web/account/passkeys", "GET"),
    ("/web/account/passkeys", "POST"),
    ("/web/account/passkeys/options", "POST"),
    ("/web/account/passkeys/{passkey_id}", "PATCH"),
    ("/web/account/passkeys/{passkey_id}", "DELETE"),
    # The operator's own screens: what the instance costs and what state it is
    # in, for the one account that administers it rather than a library. Never
    # reachable with an API key -- see altero/api/routes/webadmin.py.
    ("/web/admin/overview", "GET"),
    ("/web/admin/storage", "GET"),
    ("/web/admin/storage/purge", "POST"),
    ("/web/admin/settings", "GET"),
    ("/web/admin/settings", "PUT"),
    ("/web/admin/retention/run", "POST"),
    # Account lifecycle: the operations that used to need a shell. The DELETE
    # is the one route under /web/admin that reaches into a library, and it
    # goes through the same clear_library a group deletion does.
    ("/web/admin/users", "GET"),
    ("/web/admin/users", "POST"),
    ("/web/admin/users/{user_id}", "PATCH"),
    ("/web/admin/users/{user_id}", "DELETE"),
    ("/web/admin/users/{user_id}/password", "POST"),
    ("/web/admin/users/{user_id}/revoke", "POST"),
    ("/web/admin/users/{user_id}/reset", "POST"),
    # The directories the instance accepts a sign-in from. Configuration rather
    # than a library, so it lives with the operator's other screens.
    ("/web/admin/providers", "GET"),
    ("/web/admin/providers", "POST"),
    ("/web/admin/providers/{slug}", "PATCH"),
    ("/web/admin/providers/{slug}", "DELETE"),
    ("/web/link/lookup", "POST"),
    ("/web/link/approve", "POST"),
    ("/web/link/deny", "POST"),
    ("/web/notifications", "GET"),
    ("/web/notifications/{notification_id}/read", "POST"),
    ("/web/notifications/read-all", "POST"),
    ("/web/invitations/{invitation_id}/accept", "POST"),
    ("/web/invitations/{invitation_id}/decline", "POST"),
    ("/web/libraries/{library_id}/invitations", "GET"),
    ("/web/libraries/{library_id}/invitations", "POST"),
    ("/web/invitations/{invitation_id}", "DELETE"),
    ("/web/invitations/token", "POST"),
    ("/web/invitations/token/answer", "POST"),
    ("/web/groups", "GET"),
    ("/web/groups", "POST"),
    ("/web/groups/{library_id}", "GET"),
    ("/web/groups/{library_id}", "PATCH"),
    ("/web/groups/{library_id}", "DELETE"),
    ("/web/groups/{library_id}/activity", "GET"),
    ("/web/groups/{library_id}/notifications", "GET"),
    ("/web/groups/{library_id}/notifications", "PUT"),
    ("/web/groups/{library_id}/members", "GET"),
    ("/web/groups/{library_id}/members/{member_id}", "PUT"),
    ("/web/groups/{library_id}/members/{member_id}", "DELETE"),
    ("/web/groups/{library_id}/transfer", "POST"),
    ("/web/libraries", "GET"),
    ("/web/libraries/{library_id}/items", "GET"),
    ("/web/libraries/{library_id}/items/export", "GET"),
    ("/web/libraries/{library_id}/items/{item_key}", "GET"),
    ("/web/libraries/{library_id}/items/{item_key}/children", "GET"),
    ("/web/libraries/{library_id}/items/{item_key}/file", "GET"),
    # An audio or video file played at an address without the cookie, which
    # that route redirects to.
    ("/web/library-files/{session_id}/{library_id}/{expires}/{signature}/{item_key}/file", "GET"),
    ("/web/libraries/{library_id}/collections", "GET"),
    ("/web/libraries/{library_id}/tags", "GET"),
    ("/web/libraries/{library_id}/events", "GET"),
    ("/web/libraries/{library_id}/items/{item_key}/citation", "GET"),
    # One collection made, renamed or moved, and one removed. See
    # altero/api/routes/webcollections.py.
    ("/web/libraries/{library_id}/collections", "POST"),
    ("/web/libraries/{library_id}/collections/{collection_key}", "PATCH"),
    ("/web/libraries/{library_id}/collections/{collection_key}", "DELETE"),
    # Items filed, trashed, deleted out of the trash, and copied into another
    # library -- a selection at a time, because that is what the reader picked
    # out. See altero/api/routes/webitems.py.
    ("/web/libraries/{library_id}/items", "POST"),
    ("/web/libraries/{library_id}/items", "PATCH"),
    ("/web/libraries/{library_id}/items", "DELETE"),
    ("/web/libraries/{library_id}/items/copy", "POST"),
    ("/web/libraries/{library_id}/items/merge", "POST"),
    ("/web/libraries/{library_id}/items/merge/undo", "POST"),
    ("/web/libraries/{library_id}/items/undo", "POST"),
    ("/web/libraries/{library_id}/trash", "DELETE"),
    # The one write about a single item: a version belongs to an item, and a
    # selection has no shared one. Same module; see its docstring.
    ("/web/libraries/{library_id}/items/{item_key}", "PATCH"),
    ("/web/libraries/{library_id}/items/{item_key}/related", "POST"),
    ("/web/libraries/{library_id}/items/{item_key}/related/{other_key}", "DELETE"),
    # A file put into the library as a new attachment, and one put on an
    # attachment in place of its own. Same module; the body is the file.
    ("/web/libraries/{library_id}/attachments", "POST"),
    ("/web/libraries/{library_id}/items/{item_key}/file", "PUT"),
    # An item put into My Publications on the desktop client's terms, and taken
    # out again with its children. Same module; see its docstring.
    ("/web/libraries/{library_id}/publications/items/{item_key}", "PUT"),
    ("/web/libraries/{library_id}/publications/items/{item_key}", "DELETE"),
    # One tag renamed, which is a write to every item carrying it and to
    # nothing else. See altero/api/routes/webtags.py.
    ("/web/libraries/{library_id}/tags/{tag_name}", "PATCH"),
    # A library read out of zotero.org and restored over this one. The only
    # endpoint whose work outlives its request. See
    # altero/api/routes/webmigrate.py.
    ("/web/migrate/zotero", "GET"),
    ("/web/migrate/zotero", "POST"),
    # A whole library out and a whole library back, which is a replacement
    # rather than an edit. See altero/api/routes/webtransfer.py.
    ("/web/libraries/{library_id}/archive", "GET"),
    ("/web/libraries/{library_id}/archive", "POST"),
    # A profile page: one person's published work, read by whoever their
    # setting allows -- including, by default, somebody with no account here.
    # The only endpoints under /web that answer without a cookie. See
    # altero/api/routes/webprofile.py.
    ("/web/profiles/{username}", "GET"),
    ("/web/profiles/{username}/items", "GET"),
    ("/web/profiles/{username}/items/{item_key}", "GET"),
    ("/web/profiles/{username}/items/{item_key}/children", "GET"),
    ("/web/profiles/{username}/items/{item_key}/file", "GET"),
    ("/web/profiles/{username}/items/{item_key}/citation", "GET"),
    # A link that shows one collection to whoever holds it. Making, changing
    # and revoking one takes a cookie, a CSRF token and write access to the
    # library; following one takes the token and nothing else, which makes
    # these the second set of endpoints under /web that answer without a
    # cookie. See altero/api/routes/webshares.py.
    ("/web/libraries/{library_id}/shares", "GET"),
    ("/web/libraries/{library_id}/collections/{collection_key}/shares", "POST"),
    ("/web/shares/{share_id}", "PATCH"),
    ("/web/shares/{share_id}", "DELETE"),
    ("/web/shared/{token}", "GET"),
    ("/web/shared/{token}/collections", "GET"),
    ("/web/shared/{token}/items", "GET"),
    ("/web/shared/{token}/items/{item_key}", "GET"),
    ("/web/shared/{token}/items/{item_key}/children", "GET"),
    ("/web/shared/{token}/items/{item_key}/file", "GET"),
    # A file of a link shown at an address without the token, which that route
    # redirects to.
    ("/web/shared-files/{share_id}/{expires}/{signature}/{item_key}/file", "GET"),
    ("/web/shared/{token}/items/{item_key}/citation", "GET"),
    ("/web/schema", "GET"),
    ("/keys/{key}", "GET"),
    ("/keys/{key}", "DELETE"),
    ("/keys/current", "GET"),
    ("/keys/current", "DELETE"),
    ("/keys/sessions", "POST"),
    ("/keys/sessions/{token}", "GET"),
    ("/keys/sessions/{token}", "DELETE"),
    ("/keys/sessions/{token}/login", "GET"),
    ("/users/{user_id}/groups", "GET"),
    ("/groups/{group_id}", "GET"),
    # Group administration. Upstream's paths, with an API key and a JSON body
    # where it wants a superuser and XML -- see docs/compatibility.md.
    ("/groups", "POST"),
    ("/groups/{group_id}", "PUT"),
    ("/groups/{group_id}", "PATCH"),
    ("/groups/{group_id}", "DELETE"),
    ("/groups/{group_id}/users", "GET"),
    ("/groups/{group_id}/users", "POST"),
    ("/groups/{group_id}/users/{member_id}", "PUT"),
    ("/groups/{group_id}/users/{member_id}", "DELETE"),
    ("/itemTypes", "GET"),
    ("/itemFields", "GET"),
    ("/itemTypeFields", "GET"),
    ("/itemTypeCreatorTypes", "GET"),
    ("/creatorFields", "GET"),
    ("/items/new", "GET"),
    ("/schema", "GET"),
    ("/storage/upload/{upload_key}", "POST"),
    # Where the file download redirect lands. Takes no API key and accepts
    # none: the permission in the path is the credential, the same way the
    # upload key above is.
    ("/storage/download/{download_key}", "GET"),
    # My Publications is a personal library only, so these have no /groups form.
    ("/users/{user_id}/publications/items", "GET"),
    ("/users/{user_id}/publications/items", "POST"),
    ("/users/{user_id}/publications/items", "PUT"),
    ("/users/{user_id}/publications/items", "DELETE"),
    ("/users/{user_id}/publications/items/top", "GET"),
    ("/users/{user_id}/publications/items/{item_key}", "GET"),
    ("/users/{user_id}/publications/items/{item_key}/children", "GET"),
    ("/users/{user_id}/publications/settings", "GET"),
    ("/users/{user_id}/publications/deleted", "GET"),
    # The authorization server. Public endpoints: discovery under both the
    # names clients look for it, the key set ID tokens verify against, the
    # navigation that hands the browser to the interface, and the three back
    # channels an application calls. See altero/api/routes/oauth.py.
    ("/.well-known/openid-configuration", "GET"),
    ("/.well-known/oauth-authorization-server", "GET"),
    ("/oauth/jwks.json", "GET"),
    ("/oauth/authorize", "GET"),
    ("/oauth/token", "POST"),
    ("/oauth/revoke", "POST"),
    ("/oauth/userinfo", "GET"),
    # Signing out at an application's asking, which is a navigation like
    # /oauth/authorize and is held up by the ID token it must carry.
    ("/oauth/logout", "GET"),
    ("/oauth/logout", "POST"),
    # Where a device with no browser asks, and then waits. It polls the token
    # endpoint above with RFC 8628's grant type.
    ("/oauth/device_authorization", "POST"),
    # Consent, and taking it back. Cookie-authenticated like the rest of /web,
    # which is what makes the second factor and passkeys apply to it.
    ("/web/oauth/pending/{handle}", "GET"),
    ("/web/oauth/pending/{handle}", "POST"),
    ("/web/oauth/device", "POST"),
    ("/web/oauth/authorizations", "GET"),
    ("/web/oauth/authorizations/{grant_id}", "DELETE"),
]

#: Endpoints served under both /users/{user_id} and /groups/{group_id}.
LIBRARY_SCOPED = [
    ("/items", "GET"),
    ("/items", "POST"),
    ("/items", "DELETE"),
    ("/items/top", "GET"),
    ("/items/trash", "GET"),
    ("/items/tags", "GET"),
    ("/items/top/tags", "GET"),
    ("/items/trash/tags", "GET"),
    ("/items/{item_key}", "GET"),
    ("/items/{item_key}", "PUT"),
    ("/items/{item_key}", "PATCH"),
    ("/items/{item_key}", "DELETE"),
    ("/items/{item_key}/children", "GET"),
    ("/items/{item_key}/tags", "GET"),
    ("/items/{item_key}/file", "GET"),
    ("/items/{item_key}/file", "POST"),
    ("/items/{item_key}/file/content", "GET"),
    ("/items/{item_key}/file/view", "GET"),
    ("/items/{item_key}/fulltext", "GET"),
    ("/items/{item_key}/fulltext", "PUT"),
    ("/collections", "GET"),
    ("/collections", "POST"),
    ("/collections", "DELETE"),
    ("/collections/top", "GET"),
    ("/collections/{collection_key}", "GET"),
    ("/collections/{collection_key}", "PUT"),
    ("/collections/{collection_key}", "PATCH"),
    ("/collections/{collection_key}", "DELETE"),
    ("/collections/{collection_key}/collections", "GET"),
    ("/collections/{collection_key}/items", "GET"),
    ("/collections/{collection_key}/items/top", "GET"),
    ("/collections/{collection_key}/tags", "GET"),
    ("/collections/{collection_key}/items/tags", "GET"),
    ("/collections/{collection_key}/items/top/tags", "GET"),
    ("/searches", "GET"),
    ("/searches", "POST"),
    ("/searches", "DELETE"),
    ("/searches/{search_key}", "GET"),
    ("/searches/{search_key}", "PUT"),
    ("/searches/{search_key}", "PATCH"),
    ("/searches/{search_key}", "DELETE"),
    ("/tags", "GET"),
    ("/tags", "DELETE"),
    ("/tags/{tag_name}", "GET"),
    # Not upstream's; see docs/compatibility.md.
    ("/tags/{tag_name}", "PATCH"),
    ("/settings", "GET"),
    ("/settings", "POST"),
    ("/settings", "DELETE"),
    ("/settings/{name}", "GET"),
    ("/settings/{name}", "PUT"),
    ("/settings/{name}", "DELETE"),
    ("/deleted", "GET"),
    ("/fulltext", "GET"),
    ("/fulltext", "POST"),
]


def registered(app: FastAPI) -> set[tuple[str, str]]:
    """Return every (path, method) the application serves."""
    return {
        (path, method.upper())
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


def expected() -> set[tuple[str, str]]:
    every = set(EXPECTED)
    for path, method in LIBRARY_SCOPED:
        every.add((f"/users/{{user_id}}{path}", method))
        every.add((f"/groups/{{group_id}}{path}", method))
    return every


def test_every_expected_route_is_registered(app: FastAPI) -> None:
    missing = expected() - registered(app)

    assert not missing, f"routes disappeared: {sorted(missing)}"


def test_no_unexpected_routes_appeared(app: FastAPI) -> None:
    # Keeps this list honest: a new endpoint has to be declared here too.
    documented = expected()
    extra = {
        (path, method)
        for path, method in registered(app)
        if (path, method) not in documented and not path.startswith(("/openapi", "/docs", "/redoc"))
    }

    assert not extra, f"undeclared routes: {sorted(extra)}"


def test_scoped_tag_routes_precede_the_item_key_route(app: FastAPI) -> None:
    """`/items/top/tags` must be matched before `/items/{item_key}/tags`.

    Registered the other way round, `top` and `trash` are read as item keys and
    the scoped listings become 404s.
    """
    paths = [route.path for route in registered_in_order(app)]

    specific = paths.index("/users/{user_id}/items/top/tags")
    generic = paths.index("/users/{user_id}/items/{item_key}/tags")

    assert specific < generic


def registered_in_order(app: FastAPI) -> list[APIRoute]:
    """Return every route in the order it will be matched.

    Included routers are wrapped, so the originals have to be unwrapped to see
    the order within each.
    """
    routes: list[APIRoute] = []
    for entry in app.routes:
        if isinstance(entry, APIRoute):
            routes.append(entry)
        elif isinstance(entry, _IncludedRouter):
            routes.extend(
                route for route in entry.original_router.routes if isinstance(route, APIRoute)
            )
    return routes
