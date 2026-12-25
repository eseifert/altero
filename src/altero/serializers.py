"""Rendering of domain objects into the API's JSON shapes.

Like the service layer, this module is free of web-framework imports: callers
supply the base URL and receive plain dictionaries.
"""

import re
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote_plus

from altero.itemschema import get_schema
from altero.models import (
    ApiKey,
    Collection,
    Group,
    GroupMember,
    Item,
    Library,
    LibraryType,
    SavedSearch,
    User,
)
from altero.services.itemdata import creator_summary, parsed_date
from altero.services.itemwrites import (
    FILE_STATE_FIELDS,
    STORED_FILE_LINK_MODES,
    UNLISTED_FIELDS,
)

#: Path segment used in URLs for each library type.
_PREFIX = {LibraryType.USER: "users", LibraryType.GROUP: "groups"}


def library_prefix(library: Library) -> str:
    """Return the ``/users/<id>`` or ``/groups/<id>`` prefix for ``library``."""
    return f"/{_PREFIX[library.type]}/{library.owner_id}"


def json_link(href: str) -> dict[str, str]:
    return {"href": href, "type": "application/json"}


def library_block(library: Library, base_url: str) -> dict[str, Any]:
    """Return the ``library`` block embedded in every object response.

    Upstream puts a single ``alternate`` link here, pointing at its web
    interface. altero has none, so ``links`` stays empty rather than naming a
    page that does not exist.
    """
    return {
        "type": library.type.value,
        "id": library.owner_id,
        "name": library.name,
        "links": {},
    }


def group(
    library: Library,
    group: Group,
    base_url: str,
    *,
    library_editing: str | None = None,
    roster: Sequence[GroupMember] = (),
    is_admin: bool | None = None,
) -> dict[str, Any]:
    """Render a group library.

    Of upstream's ``meta`` only ``isAdmin`` is emitted: its ``created``,
    ``lastModified`` and ``numItems`` need object timestamps that do not exist
    so far.

    ``admins`` and ``members`` are not decoration. The desktop client's
    ``Zotero.Groups.getPermissionsFromJSON`` makes a library editable for the
    owner, for an id in ``admins``, and for an id in ``members`` when
    ``libraryEditing`` allows it -- for nobody else. Without them every member
    but the owner syncs a read-only library. They are written as upstream's
    ``Zotero_Group::toJSON`` writes them: the owner in neither, upstream giving
    it a role of its own where altero stores it as an admin, and an empty one
    left out.

    Args:
        library_editing: What to report as ``libraryEditing``, when the caller
            has worked out that this requester sees something narrower than the
            stored policy -- see :func:`altero.services.groups.editing_for`.
            ``None`` reports what is stored.
        roster: The group's memberships, for a requester who is one of them.
            Upstream shows them to anyone who can read the group; altero only
            to its members, since nobody else syncs it.
        is_admin: Whether the requester owns or administers the group, which
            upstream tells any requester with an account; ``None`` for one
            without, who is told nothing.
    """
    data: dict[str, Any] = {
        "id": library.owner_id,
        "version": library.version,
        "name": group.name,
        "owner": group.owner_id,
        "type": group.type,
        "description": group.description,
        "url": group.url,
        "libraryEditing": library_editing or group.library_editing,
        "libraryReading": group.library_reading,
        "fileEditing": group.file_editing,
    }
    admins = [
        member.user_id
        for member in roster
        if member.role == "admin" and member.user_id != group.owner_id
    ]
    if admins:
        data["admins"] = admins
    members = [member.user_id for member in roster if member.role == "member"]
    if members:
        data["members"] = members

    envelope: dict[str, Any] = {
        "id": library.owner_id,
        "version": library.version,
        "links": {"self": json_link(f"{base_url}/groups/{library.owner_id}")},
    }
    if is_admin is not None:
        envelope["meta"] = {"isAdmin": is_admin}
    envelope["data"] = data
    return envelope


def api_key(key: ApiKey, user: User, groups: dict[int, dict[str, bool]]) -> dict[str, Any]:
    """Render an API key and the access it grants.

    Args:
        groups: Per-group overrides, keyed by group ID.
    """
    access: dict[str, Any] = {
        "user": {
            "library": key.library_read,
            "files": key.files_read,
            "notes": key.notes_read,
            "write": key.library_write,
        }
    }

    group_access: dict[str, dict[str, bool]] = {}
    if key.all_groups_read or key.all_groups_write:
        group_access["all"] = {"library": key.all_groups_read, "write": key.all_groups_write}
    for group_id, permissions in groups.items():
        group_access[str(group_id)] = permissions
    if group_access:
        access["groups"] = group_access

    return {
        "key": key.key,
        "userID": user.id,
        "username": user.username,
        "displayName": user.display_name,
        # The desktop client reads this -- preferences_account.jsx calls
        # displayFields(keyInfo.username, { emails: keyInfo.emails }) -- even
        # though the published documentation never mentions it. A list,
        # because upstream accounts may hold several; altero holds one, and
        # only offers it once it has been confirmed.
        "emails": [user.email] if user.email and user.email_verified else [],
        "access": access,
    }


def timestamp(value: datetime) -> str:
    """Render a stored timestamp as the UTC form the API uses.

    Public because the Atom entries need the same rendering for the timestamps
    the JSON envelope of a collection or a saved search does not carry.
    """
    return value.replace(microsecond=0).isoformat() + "Z"


def _object_links(
    library: Library, base_url: str, kind: str, key: str, parent_key: str | None = None
) -> dict[str, Any]:
    prefix = f"{base_url}{library_prefix(library)}/{kind}"
    links: dict[str, Any] = {"self": json_link(f"{prefix}/{key}")}
    if parent_key:
        links["up"] = json_link(f"{prefix}/{parent_key}")
    return links


class Relation(Protocol):
    """A stored predicate-object pair, as items and collections both keep."""

    predicate: str
    object: str


def render_relations(relations: Sequence[Relation]) -> dict[str, str | list[str]]:
    """Render stored predicate-object pairs as the API's ``relations`` map.

    One object for a predicate is a string and several are an array, which is
    what ``Zotero_DataObject::getRelations`` builds. Keying a dict on the
    predicate alone would keep only the last -- and an item related to three
    others would come back related to one.
    """
    grouped: dict[str, list[str]] = {}
    for relation in relations:
        grouped.setdefault(relation.predicate, []).append(relation.object)
    return {
        predicate: objects[0] if len(objects) == 1 else objects
        for predicate, objects in grouped.items()
    }


def user_block(user: User) -> dict[str, Any]:
    """Render an account as the API names one.

    ``name`` follows ``Zotero_Users::getName``: the real name, or the username
    when there is none.

    Upstream also carries a ``links.alternate`` pointing at the person's
    profile on zotero.org. That is omitted here for the reason every other
    ``alternate`` link is -- see ``docs/compatibility.md``.
    """
    return {
        "id": user.id,
        "username": user.username,
        "name": user.display_name or user.username,
    }


def _authorship(obj: Item, library: Library, authors: Mapping[int, User]) -> dict[str, Any]:
    """Render who added the item and who last changed it.

    Group libraries only, and ``lastModifiedByUser`` is dropped when it is the
    same person as ``createdByUser``. Both rules are upstream's, in
    ``Zotero_Item::toResponseJSON``: a personal library has one author, and
    somebody adding an item and then fixing its title should read as one name
    rather than the same name twice.
    """
    if library.type is not LibraryType.GROUP:
        return {}

    rendered: dict[str, Any] = {}
    created_by = authors.get(obj.created_by_user_id) if obj.created_by_user_id else None
    if created_by is not None:
        rendered["createdByUser"] = user_block(created_by)

    if obj.last_modified_by_user_id and obj.last_modified_by_user_id != obj.created_by_user_id:
        modified_by = authors.get(obj.last_modified_by_user_id)
        if modified_by is not None:
            rendered["lastModifiedByUser"] = user_block(modified_by)

    return rendered


def ordered_fields[V](item_type: str, fields: Mapping[str, V]) -> dict[str, V]:
    """Return an item's fields in the order the API emits them.

    The order is not cosmetic. ``Zotero.Item.fromJSON``
    walks the object with ``for (let field in json)`` and, on reaching
    ``filename``, sets the attachment path -- which throws "Link mode must be
    set before setting attachment path" unless ``linkMode`` came first. An
    attachment that arrives the other way round is never saved: it goes into the
    client's ``syncQueue`` and is retried, and fails, on every sync.

    Field values are rows with no order of their own, so their stored order is
    whatever the database returns: insertion order under SQLite, unspecified
    under PostgreSQL. This puts them back into the schema's order, which is the
    one upstream emits and the one the client is written against.
    """
    order = list(UNLISTED_FIELDS.get(item_type, ())[:1])  # `linkMode`, for an attachment.
    order += [field.name for field in get_schema().get_item_type(item_type).fields]
    order += UNLISTED_FIELDS.get(item_type, ())[1:]
    # A note's content is not in the schema's field list for any type, and comes
    # last on the types that carry it.
    order.append("note")

    ordered = {name: fields[name] for name in order if name in fields}
    # Anything unrecognised keeps its stored position rather than being dropped.
    ordered.update(fields)
    return ordered


#: Whether the client being answered can take an attachment's ``lastRead``. Set
#: for each request by :mod:`altero.api.apiversion`; anything else answers as
#: for a current client.
LAST_READ_VISIBLE: ContextVar[bool] = ContextVar("last_read_visible", default=True)

#: The schema version the client being answered asked for in
#: ``Zotero-Schema-Version``, 0 when it named none. Set for each request by
#: :mod:`altero.api.apiversion`.
SCHEMA_VERSION: ContextVar[int] = ContextVar("schema_version", default=0)

#: The first schema with annotations on EPUBs and snapshots, underlines and
#: text annotations. Upstream marks such an annotation with ``invalidProp`` for
#: a client asking for an older one.
ANNOTATIONS_UNKNOWN_BEFORE = 29

#: The first schema with every field of the item types altero serves. A desktop
#: refuses an item holding a field its own schema lacks, even an empty one --
#: Zotero 7.0.20, at schema 33, knows no ``citationKey`` -- so empty fields are
#: left out for an older one, as upstream leaves out those it lacks. It clears
#: a field missing from what it downloads all the same, except *Extra*.
FIELDS_UNKNOWN_BEFORE = 40

#: Zotero 7 and 8 desktop, by the ``Gecko`` token beside the version, which keeps
#: the mobile applications out of it whatever their version numbers reach.
_OLD_DESKTOP = re.compile(r"Gecko/\d+ Zotero/[78]\.")


def last_read_visible(user_agent: str, schema_version: str | None) -> bool:
    """Return whether a client can be sent ``lastRead``, as upstream decides it.

    It was added at schema version 42, and a client asking for an older one does
    not expect it; Android read it only from 44. Zotero 7 and 8 fail on it -- an
    unknown field, which ``fromJSON`` refuses -- even when their database says a
    later schema, as it does after a downgrade from Zotero 9, so they are told
    apart by their user agent.
    """
    version = int(schema_version) if schema_version and schema_version.isdigit() else 0
    if version and version < 42:
        return False
    if "Android" in user_agent and version < 44:
        return False
    return not _OLD_DESKTOP.search(user_agent)


def item(
    obj: Item,
    library: Library,
    base_url: str,
    *,
    tags: list[tuple[str, int]],
    collections: list[str],
    num_children: int,
    parent_key: str | None = None,
    authors: Mapping[int, User] | None = None,
    published: bool = False,
    unknown_to_client: bool = False,
) -> dict[str, Any]:
    """Render an item in the API's envelope.

    Args:
        published: Whether this is My Publications, read by anybody. Upstream
            leaves out what is the owner's own business there -- tags,
            collections, relations, the trash and publication flags and the
            two dates -- and so does this. When the owner last read a file is
            left out as well, which upstream shows.
        authors: The accounts this item's authorship points at, keyed by id.
            Passed in rather than looked up here, so a page of a hundred items
            costs one query instead of two hundred. Missing ids are simply not
            rendered, which is what upstream does for an account that has gone.
        unknown_to_client: Whether this is an annotation the client's schema
            has no place for. Upstream adds a property such a client does not
            know, ``invalidProp``, so it asks for an upgrade rather than
            storing the annotation.
    """
    fields: dict[str, Any] = ordered_fields(obj.item_type, obj.field_values())
    if fields.get("linkMode") in STORED_FILE_LINK_MODES:
        # Upstream serves both keys on an attachment that stores a file, as
        # null until one is registered. `setdefault` would not do: an absent
        # key has to land in its place in the order, and an empty one written
        # before writes stopped storing it still has to read as null.
        fields = ordered_fields(
            obj.item_type,
            fields | {name: fields.get(name) or None for name in FILE_STATE_FIELDS},
        )
    elif 0 < SCHEMA_VERSION.get() < FIELDS_UNKNOWN_BEFORE and obj.item_type not in {
        "note",
        "attachment",
        "annotation",
    }:
        fields = {name: value for name, value in fields.items() if value or name == "extra"}

    data: dict[str, Any] = {"key": obj.key, "version": obj.version, "itemType": obj.item_type}
    if parent_key:
        data["parentItem"] = parent_key
    if unknown_to_client:
        data["invalidProp"] = 1
    data.update(fields)
    # An attachment's `mtime` is the one field value upstream serves as a
    # number: it keeps it in a column of its own, where altero keeps every
    # field as text. `Item.fromJSON` ignores it, so a plain sync never notices,
    # but `resolveConflicts` in the client's storage sync assigns it to
    # `attachmentSyncedModificationTime` -- whose setter throws "must be a
    # number" -- when a file conflict is settled in favour of the local copy.
    # Assigning in place rather than re-inserting, because the emitted order of
    # an attachment's fields is load-bearing (see `ordered_fields`).
    if str(data.get("mtime", "")).isdigit():
        data["mtime"] = int(data["mtime"])
    # `lastRead` is upstream's integer column too, and it is sent only for a
    # personal library -- where alone the desktop keeps it on the item, holding
    # a group's in a synced setting -- and only to a client that can read it.
    if "lastRead" in data:
        last_read = str(data["lastRead"])
        if (
            library.type is LibraryType.USER
            and last_read.isdigit()
            and int(last_read)
            and not published
            and LAST_READ_VISIBLE.get()
        ):
            data["lastRead"] = int(last_read)
        else:
            del data["lastRead"]

    # Response JSON includes empty creators for regular items (upstream calls
    # toJSON with includeEmpty=true). Omission would leave a synced desktop's
    # previous creators untouched when the last one is removed.
    if obj.item_type not in {"note", "attachment", "annotation"}:
        data["creators"] = [
            {"creatorType": creator.creator_type, "name": creator.name}
            if creator.name is not None
            else {
                "creatorType": creator.creator_type,
                "firstName": creator.first_name or "",
                "lastName": creator.last_name or "",
            }
            for creator in obj.creators
        ]

    if not published:
        # A tag of the default (manual) type is written without its `type` key.
        data["tags"] = [
            {"tag": name} if type_ == 0 else {"tag": name, "type": type_} for name, type_ in tags
        ]
        data["collections"] = collections
        data["relations"] = render_relations(obj.relations)
        if obj.deleted:
            data["deleted"] = 1
        # Emitted only when true, as `deleted` is: otherwise every item in every
        # library would carry a property that concerns almost none of them.
        if obj.in_publications:
            data["inPublications"] = True
        data["dateAdded"] = timestamp(obj.date_added)
        data["dateModified"] = timestamp(obj.date_modified)

    meta: dict[str, Any] = {}
    if summary := creator_summary(obj.creators):
        meta["creatorSummary"] = summary
    if parsed := parsed_date(obj.sort_date):
        meta["parsedDate"] = parsed
    meta["numChildren"] = num_children
    meta.update(_authorship(obj, library, authors or {}))

    return {
        "key": obj.key,
        "version": obj.version,
        "library": library_block(library, base_url),
        # Published, it is reached through My Publications, and so are its
        # parent and children: a reader there may have no key to the library.
        "links": _object_links(
            library,
            base_url,
            "publications/items" if published else "items",
            obj.key,
            parent_key,
        ),
        "meta": meta,
        "data": data,
    }


def collection(
    obj: Collection,
    library: Library,
    base_url: str,
    *,
    num_collections: int,
    num_items: int,
    parent_key: str | None = None,
) -> dict[str, Any]:
    """Render a collection in the API's envelope."""
    data: dict[str, Any] = {
        "key": obj.key,
        "version": obj.version,
        "name": obj.name,
        # A top-level collection reports `false` rather than omitting the key.
        "parentCollection": parent_key if parent_key else False,
        "relations": render_relations(obj.relations),
    }
    # Present only when trashed. Upstream writes `true` here, unlike the `1`
    # it writes for an item.
    if obj.deleted:
        data["deleted"] = True

    return {
        "key": obj.key,
        "version": obj.version,
        "library": library_block(library, base_url),
        "links": _object_links(library, base_url, "collections", obj.key, parent_key),
        "meta": {"numCollections": num_collections, "numItems": num_items},
        "data": data,
    }


def saved_search(obj: SavedSearch, library: Library, base_url: str) -> dict[str, Any]:
    """Render a saved search in the API's envelope."""
    data: dict[str, Any] = {
        "key": obj.key,
        "version": obj.version,
        "name": obj.name,
        "conditions": [
            {
                "condition": condition.condition,
                "operator": condition.operator,
                "value": condition.value,
            }
            for condition in obj.conditions
        ],
    }
    # As for collections: present only when trashed, and `true`.
    if obj.deleted:
        data["deleted"] = True

    return {
        "key": obj.key,
        "version": obj.version,
        "library": library_block(library, base_url),
        "links": _object_links(library, base_url, "searches", obj.key),
        "meta": {},
        "data": data,
    }


def tag(
    name: str, tag_type: int, num_items: int, library: Library, base_url: str
) -> dict[str, Any]:
    """Render a tag in the API's envelope.

    A tag carries no version of its own here; clients read tag versions from
    ``format=versions``. Spaces in the name become ``+`` in the link, as upstream
    writes them.
    """
    prefix = f"{base_url}{library_prefix(library)}/tags"
    return {
        "tag": name,
        "links": {"self": json_link(f"{prefix}/{quote_plus(name)}")},
        "meta": {"type": tag_type, "numItems": num_items},
    }
