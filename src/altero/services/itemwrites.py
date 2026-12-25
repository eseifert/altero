"""Creating, updating, filing, copying and deleting items.

Every path that writes an item passes through :func:`save_item`,
:func:`refile_items` or :func:`delete_items`, which is why the finer group
permissions are enforced in those three rather than in the eight routes that
call them. A ``permit`` of ``None`` means an unrestricted write -- a restore, a
migration, the command line -- and every route hands its caller's
:class:`~altero.services.auth.Access` instead.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NamedTuple

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import chunked
from altero.errors import (
    ForbiddenError,
    InvalidInputError,
    InvalidParentError,
    MissingObjectError,
    NotFoundError,
    ValueTooLongError,
)
from altero.itemschema import get_schema
from altero.keys import coerce_key, is_valid_key
from altero.markup import strip_tags
from altero.models import (
    Collection,
    CollectionItem,
    DeletedObjectType,
    FullText,
    Item,
    ItemCreator,
    ItemField,
    ItemRelation,
    ItemTag,
    Library,
    LibraryType,
    MemberPermission,
    StorageDownload,
    StorageUpload,
    Tag,
    TagType,
)
from altero.services import itemdata, settings
from altero.services.auth import Access
from altero.services.deletions import forget_deletion, record_deletions
from altero.services.items import (
    confined_to_collections,
    get_item,
    in_collections,
    is_note_content,
    note_content,
    tags_for,
)
from altero.services.objectwrites import MAX_TAG_LENGTH, parse_relations, resolve_tags
from altero.services.writes import check_object_version, editable

#: Keys of the item JSON that are not field values.
STRUCTURAL_KEYS = frozenset(
    {
        "key",
        "version",
        "itemType",
        "parentItem",
        "creators",
        "tags",
        "collections",
        "relations",
        "dateAdded",
        "dateModified",
        "deleted",
        "inPublications",
        # `note` is not in the schema's field list for any type, so it is
        # handled on its own below rather than as an ordinary field.
        "note",
    }
)

#: Properties holding a list of things rather than one value, and which a
#: partial write therefore clears by sending empty rather than by omitting.
LIST_PROPERTIES = ("creators", "tags", "collections", "relations")

#: Item types whose JSON carries a `note` property.
NOTE_BEARING_TYPES = frozenset({"note", "attachment"})

#: Fields an item type accepts that the published schema does not list.
#:
#: The schema gives `attachment` only title, accessDate and url, and `note` and
#: `annotation` nothing at all, yet all three carry more than that in practice.
#: The attachment set was read off live responses and off the server's own
#: `/items/new` templates; the annotation set comes from the client's data model,
#: since the published schema names none of it.
#:
#: Ordered rather than sets, because the order is the one the API emits these in
#: and the client depends on it: see :func:`altero.serializers.ordered_fields`.
#: What an attachment says about the file it holds, set when one is registered.
#: Upstream skips a write naming either empty and serves both as null until then,
#: on the link modes that store a file (:data:`STORED_FILE_LINK_MODES`).
FILE_STATE_FIELDS = ("md5", "mtime")

#: Every link mode, as upstream's `Zotero_Attachments::$linkModes` names them.
LINK_MODES = frozenset(
    {"imported_file", "imported_url", "linked_file", "linked_url", "embedded_image"}
)

#: The link modes whose attachment has a file on the server.
STORED_FILE_LINK_MODES = frozenset({"imported_file", "imported_url", "embedded_image"})

UNLISTED_FIELDS: dict[str, tuple[str, ...]] = {
    "attachment": (
        "linkMode",
        "contentType",
        "charset",
        "filename",
        "md5",
        "mtime",
        "path",
        # Added at schema version 42; the client uploads it on its own when
        # a snapshot is opened.
        "lastRead",
    ),
    "annotation": (
        "annotationType",
        "annotationAuthorName",
        "annotationText",
        "annotationComment",
        "annotationColor",
        "annotationPageLabel",
        "annotationSortIndex",
        "annotationPosition",
    ),
}


_MD5 = re.compile(r"[0-9a-f]{32}")

#: The leading integer PHP's ``(int)`` reads from a string.
_LEADING_INTEGER = re.compile(r"\s*([+-]?\d+)")


def _mtime(value: Any) -> str:
    """Return a file's modification time as upstream stores it: an integer.

    Upstream casts with ``(int)`` into an integer column, so a client's
    ``"1700000000000"`` and ``1700000000000`` are one value and anything else
    becomes what PHP reads of it. Kept as text it was served as the
    ``Zotero-File-Modification-Time`` header, where a line break in it stopped
    the file from being served at all.
    """
    if isinstance(value, bool | int):
        return str(int(value))
    if isinstance(value, float):
        return str(int(value)) if value == value and abs(value) < 2**63 else "0"
    match = _LEADING_INTEGER.match(str(value))
    if not match:
        return "0"
    try:
        number = int(match.group(1))
        float(number)
    except ValueError, OverflowError:
        # Past any double: PHP reads the string as infinity, which (int) makes
        # 0. Python would not even read more than 4,300 digits.
        return "0"
    # Past PHP's integers, (int) stops at the largest one.
    return str(max(-(2**63), min(number, 2**63 - 1)))


def _checked_md5(value: Any) -> str:
    """A file digest, lowercased, or a clean refusal.

    An attachment's ``md5`` is stored verbatim and later joined onto the file
    store's root to decide which file to serve. A value that is not 32 hex
    characters -- ``/etc/passwd``, ``../../secret`` -- would resolve a path
    outside the store, so it is refused here on the way in, as upstream refuses
    it ("is not a valid MD5 hash"). Case is normalised as the upload path does.
    """
    digest = str(value).lower()
    if not _MD5.fullmatch(digest):
        raise InvalidInputError(f"'{value}' is not a valid MD5 hash")
    return digest


def _parse_timestamp(value: Any, name: str) -> datetime | None:
    """Return a client-supplied timestamp, or ``None`` if it was not given.

    Clients round-trip their own ``dateAdded`` and ``dateModified``; dropping
    them would rewrite a library's history to the moment it was uploaded.
    Timestamps are stored in UTC, so one given with an offset is moved there,
    as upstream does.
    """
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise InvalidInputError(f"Invalid '{name}' value '{value}'") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.replace(tzinfo=None)


#: What PHP's ``trim`` strips, which is what upstream asks a name to be more than.
_PHP_WHITESPACE = " \t\n\r\0\x0b"

#: Longest a creator's first, last or single-field name may be: the width of
#: upstream's ``creators`` columns, and of the ones here.
MAX_CREATOR_NAME_LENGTH = 255

#: How much of a refused name upstream quotes back, for the desktop to show.
_QUOTED_NAME_LENGTH = 50


#: Longest a field value may be, in bytes of UTF-8: upstream's
#: ``Zotero_Items::$maxDataValueLength``, the width of its ``itemDataValues``.
MAX_FIELD_LENGTH = 65535

#: Longest a note may be, in characters: ``Zotero_Notes::$MAX_NOTE_LENGTH``.
MAX_NOTE_LENGTH = 500_000

#: How much of a note's text upstream quotes back, ``$MAX_TITLE_LENGTH``.
_NOTE_EXCERPT_LENGTH = 80


def _for_item(label: str | None) -> str:
    return f" for item '{label}'" if label else ""


def _check_field_lengths(fields: dict[str, str], label: str | None) -> None:
    """Refuse a field value or note too long to store, as upstream does.

    Upstream answers 413. For a field the desktop names it from ``data`` and
    offers to show the item; for a note it recognises the message by its
    shape, ``Note '…' too long for item``, and puts its own in its place.
    """
    for name, value in fields.items():
        if name.startswith("annotation"):
            # Held to limits of their own, by `_check_annotation`.
            continue
        if name == "note":
            if len(value) > MAX_NOTE_LENGTH:
                text = " ".join(strip_tags(value).split())
                excerpt = (text or " ".join(value.split()))[:_NOTE_EXCERPT_LENGTH]
                raise ValueTooLongError(f"Note '{excerpt}...' too long{_for_item(label)}")
        elif len(value.encode()) > MAX_FIELD_LENGTH:
            field = get_schema().field_label(name, "en-US")
            quoted = f"{value[:_QUOTED_NAME_LENGTH]}\u2026"
            raise ValueTooLongError(
                f"{field} field value '{quoted}' too long{_for_item(label)}",
                field=field,
                value=quoted,
            )


_SQL_DATE = re.compile(r"-?[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])")
_SQL_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]")
_ISO_8601 = re.compile(
    r"(-?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(Z|[+-][0-9]{2}:?[0-9]{2})"
)


def _access_date(value: str) -> str:
    """An ``accessDate`` as upstream stores it and serves it in API v3.

    A SQL date stays as it is; a SQL date and time is UTC and is served with a
    ``T`` and ``Z``; an ISO 8601 time with an offset is moved to UTC; and
    ``CURRENT_TIMESTAMP`` is the moment of the write. Anything else upstream
    refuses, where altero stored it as written.
    """
    if value == "":
        return ""
    if value == "CURRENT_TIMESTAMP":
        return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if _SQL_DATE.fullmatch(value):
        return value
    day, _, time = value.partition(" ")
    if _SQL_DATE.fullmatch(day) and _SQL_TIME.fullmatch(time):
        return f"{day}T{time}Z"
    if match := _ISO_8601.fullmatch(value):
        moment, offset = match.groups()
        try:
            parsed = datetime.fromisoformat(moment + ("+00:00" if offset == "Z" else offset))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    raise InvalidInputError(
        "'accessDate' must be in ISO 8601 or UTC 'YYYY-MM-DD[ hh:mm:ss]' format or "
        f"'CURRENT_TIMESTAMP' ({value})"
    )


def _last_read(value: Any, library_type: LibraryType) -> str:
    """When an attachment was last opened, as upstream takes it.

    Seconds since the epoch as an integer, and only in a personal library: in a
    group it would tell every member when one of them last read something.
    An empty string, ``false`` or ``null`` clears it.
    """
    if library_type != LibraryType.USER:
        raise InvalidInputError("'lastRead' is valid only for user library items")
    if value is None or value == "" or value is False:
        return ""
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidInputError("'lastRead' must be a Unix timestamp integer")
    return str(value)


#: Upstream's annotation types, and the limits of its ``itemAnnotations`` table.
ANNOTATION_TYPES = frozenset({"highlight", "underline", "note", "image", "ink", "text"})
MAX_ANNOTATION_TEXT_LENGTH = 7500
MAX_ANNOTATION_PAGE_LABEL_LENGTH = 50
MAX_ANNOTATION_POSITION_LENGTH = 65535
DEFAULT_ANNOTATION_COLOR = "#ffd400"
_ANNOTATION_COLOR = re.compile(r"#[0-9a-z]{6}")
_ANNOTATION_TEXT_PROPERTIES = (
    "annotationAuthorName",
    "annotationText",
    "annotationComment",
    "annotationPageLabel",
    "annotationPosition",
)
#: The sort index each reader writes, by the content type of the file it reads.
_SORT_INDEX = {
    "application/pdf": (re.compile(r"\d{5}\|\d{6}\|\d{5}"), ""),
    "application/epub+zip": (re.compile(r"\d{5}\|\d{8}"), " for EPUB annotation"),
    "text/html": (re.compile(r"\d{7,8}"), " for HTML annotation"),
}


def _check_annotation(
    payload: dict[str, Any], fields: dict[str, str], existing: Item | None
) -> None:
    """Check an annotation's properties as upstream's ``setAnnotationField`` does.

    Its text is cut to 7,500 characters rather than refused, as upstream cuts
    it; an empty colour on a new annotation becomes the readers' yellow.
    """
    # Upstream names the parent attachment; a patch that does not restate it
    # leaves the message without one rather than naming the wrong item.
    parent_key = str(payload.get("parentItem") or "")
    annotation_type = fields.get("annotationType") or (
        existing.field_values().get("annotationType", "") if existing else ""
    )
    if "annotationType" in payload and annotation_type not in ANNOTATION_TYPES:
        raise InvalidInputError(
            "annotationType must be 'highlight', 'note', 'image', 'text', or 'ink'"
        )
    if "annotationText" in payload and annotation_type not in ("highlight", "underline"):
        raise InvalidInputError(
            "'annotationText' can only be set for highlight and underline annotations"
        )
    for name in _ANNOTATION_TEXT_PROPERTIES:
        if name in payload and not isinstance(payload[name], str):
            raise InvalidInputError(f"{name} must be a string")
    if "annotationText" in fields:
        fields["annotationText"] = fields["annotationText"][:MAX_ANNOTATION_TEXT_LENGTH]
    label = fields.get("annotationPageLabel", "")
    if len(label.encode()) > MAX_ANNOTATION_PAGE_LABEL_LENGTH:
        raise InvalidInputError(f"Annotation page label is too long for attachment {parent_key}")
    position = fields.get("annotationPosition", "")
    if len(position.encode()) > MAX_ANNOTATION_POSITION_LENGTH:
        raise InvalidInputError(f"Annotation position is too long for attachment {parent_key}")
    color = fields.get("annotationColor")
    if color and not _ANNOTATION_COLOR.fullmatch(color):
        raise InvalidInputError("annotationColor must be a hex color (e.g., '#FF0000')")
    if existing is None and not color:
        fields["annotationColor"] = DEFAULT_ANNOTATION_COLOR


async def _check_sort_index(session: AsyncSession, parent_id: int, sort_index: str) -> None:
    """Refuse a sort index the parent's reader could not have written."""
    content_type = await session.scalar(
        select(ItemField.value).where(
            ItemField.item_id == parent_id, ItemField.field == "contentType"
        )
    )
    pattern, kind = _SORT_INDEX.get(content_type or "", (None, ""))
    if pattern is not None and not pattern.fullmatch(sort_index):
        raise InvalidInputError(f"Invalid sortIndex '{sort_index}'{kind}")


#: A stored file's name that is really a path, as upstream recognises one: a
#: forward slash anywhere, or a Windows drive letter or UNC prefix. A backslash
#: alone may belong to the name, as in a title quoting LaTeX.
_DIRECTORY_PATH = re.compile(r"/|^[a-zA-Z]:[\\/]|^\\\\")


def check_file_name(filename: str, existing: Item | None) -> None:
    """Refuse a stored file's name that is a path, whichever way it arrives.

    Asked only of a name being changed, so an attachment a laxer server stored
    keeps syncing.
    """
    if _DIRECTORY_PATH.search(filename) and (
        existing is None or existing.field_values().get("filename") != filename
    ):
        raise InvalidInputError(
            f"Stored-file filename '{filename}' cannot contain a directory path"
        )


def _check_attachment_properties(payload: dict[str, Any], link_mode: str) -> None:
    """Refuse file properties a link mode has no use for, as upstream does.

    A link has no file, so no name or digest; only a linked file has a path;
    an embedded image has no character set and no note. The desktop sends
    exactly these, so only another client is refused.
    """
    for name in ("filename", "md5", "mtime"):
        if name in payload and not (
            link_mode.startswith("imported_") or link_mode == "embedded_image"
        ):
            raise InvalidInputError(
                f"'{name}' is valid only for imported and embedded-image attachments"
            )
    if "path" in payload and link_mode != "linked_file":
        raise InvalidInputError("'path' is valid only for linked file attachment items")
    if link_mode == "embedded_image":
        if payload.get("charset", "") != "":
            raise InvalidInputError("'charset' is not valid for embedded images")
        if payload.get("note", "") != "":
            raise InvalidInputError("'note' property is not valid for embedded images")


def _check_creator_name_lengths(creator: dict[str, str]) -> None:
    """Refuse a creator with a name too long to store, as upstream does.

    A list of authors pasted into one name is the usual cause. The desktop
    names the creator from ``data`` and offers to show the item.
    """
    # Upstream checks the first name first; it keeps a single-field name in
    # its last-name column.
    for part in ("firstName", "lastName", "name"):
        value = creator.get(part, "")
        if len(value) > MAX_CREATOR_NAME_LENGTH:
            quoted = value[:_QUOTED_NAME_LENGTH]
            raise ValueTooLongError(
                f"The creator name \u2018{quoted}\u2026\u2019 is too long to sync. "
                "Shorten the name and sync again.",
                field="creator",
                value=quoted,
            )


def _validate_creators(item_type: str, creators: Any, *, creating: bool) -> list[dict[str, str]]:
    """Check the ``creators`` array and return it normalised.

    Args:
        creating: Whether the item is new. A new item may carry one nameless
            creator, which is dropped: `/items/new` seeds one, and upstream
            forgives it for that reason. Anywhere else a nameless creator is
            refused rather than stored as an empty row on every client.
    """
    if not isinstance(creators, list):
        raise InvalidInputError("'creators' property must be an array")

    schema = get_schema()
    valid = schema.get_item_type(item_type).creator_type_names
    known = {name for type_ in schema.item_types.values() for name in type_.creator_type_names}
    normalised: list[dict[str, str]] = []

    for creator in creators:
        if not isinstance(creator, dict) or "creatorType" not in creator:
            raise InvalidInputError("creator object must contain 'creatorType'")

        if not any(
            str(creator.get(part) or "").strip(_PHP_WHITESPACE)
            for part in ("name", "firstName", "lastName")
        ):
            if creating and len(creators) == 1:
                continue
            raise InvalidInputError("creator object must contain 'firstName'/'lastName' or 'name'")

        # As validateJSONItem walks a creator's properties. A two-field name
        # needs both halves and a single-field one neither; before this, a
        # creator mixing them kept whichever was looked at first.
        for part in creator:
            if part == "creatorType":
                creator_type = creator[part]
                # A list or an object is no type either, rather than a TypeError.
                if not isinstance(creator_type, str) or creator_type not in known:
                    raise InvalidInputError(f"'{creator_type}' is not a valid creator type")
                # Upstream allows `author` in every item type, and so altero.
                if creator_type not in valid and creator_type != "author":
                    raise InvalidInputError(
                        f"'{creator_type}' is not a valid creator type for item type '{item_type}'"
                    )
            elif part in ("firstName", "lastName"):
                other = "lastName" if part == "firstName" else "firstName"
                if other not in creator:
                    raise InvalidInputError(
                        f"'{other}' creator field must be set if '{part}' is set"
                    )
                if "name" in creator:
                    raise InvalidInputError(
                        f"'{part}' and 'name' creator fields are mutually exclusive"
                    )
            elif part != "name":
                raise InvalidInputError(f"Invalid creator property '{part}'")
        creator_type = creator["creatorType"]

        if "name" in creator:
            entry = {"creatorType": creator_type, "name": str(creator["name"])}
        else:
            entry = {
                "creatorType": creator_type,
                "firstName": str(creator.get("firstName", "")),
                "lastName": str(creator.get("lastName", "")),
            }
        _check_creator_name_lengths(entry)
        normalised.append(entry)
    return normalised


def _php_text(value: str | int | float | bool) -> str:
    """A scalar as PHP turns it into text, where ``true`` is "1" and ``false`` ""."""
    if isinstance(value, bool):
        return "1" if value else ""
    return str(value)


def _validate_tags(tags: Any) -> list[tuple[str, int]]:
    """Check the ``tags`` array and return ``(name, type)`` pairs.

    As upstream's ``validateJSONItem`` and ``setTags``: a tag is an object with
    no properties but ``tag`` and ``type``; its name is trimmed, and a name
    that is empty once trimmed is dropped rather than refused.
    """
    if not isinstance(tags, list):
        raise InvalidInputError("'tags' property must be an array")

    # A tag named twice is carried once, as upstream's `Zotero_Tag::addItem`
    # skips an item the tag already has. A name under two types is two tags.
    result: dict[tuple[str, int], None] = {}
    for tag in tags:
        if not isinstance(tag, dict):
            raise InvalidInputError("Tag must be an object")
        if not tag:
            raise InvalidInputError("Tag object is empty")
        for property_name in tag:
            if property_name not in ("tag", "type"):
                raise InvalidInputError(f"Invalid tag property '{property_name}'")
        raw_name = tag.get("tag", "")
        if not isinstance(raw_name, str | int | float | bool):
            raise InvalidInputError("Invalid tag name")
        name = _php_text(raw_name).strip(_PHP_WHITESPACE)
        if not name:
            continue
        if len(name) > MAX_TAG_LENGTH:
            # Upstream's 413 carries the whole name in `data.tag`, which is how
            # the desktop knows to open its long-tag fixer for the item.
            raise ValueTooLongError(f"Tag '{name[:_QUOTED_NAME_LENGTH]}\u2026' too long", tag=name)
        raw_type = tag.get("type", TagType.MANUAL)
        try:
            if isinstance(raw_type, bool):
                raise ValueError(raw_type)
            tag_type = int(raw_type)
        except TypeError, ValueError:
            raise InvalidInputError(f"Invalid tag type '{raw_type}'") from None
        if tag_type not in (TagType.MANUAL, TagType.AUTOMATIC):
            raise InvalidInputError(f"Invalid tag type '{tag_type}'")
        result[name, tag_type] = None
    return list(result)


def _validate_publications(
    payload: dict[str, Any],
    item_type: str,
    library_type: LibraryType,
    existing: Item | None,
) -> bool:
    """Return whether the item belongs to My Publications, refusing if it cannot.

    The checks and their order are upstream's: a falsy value is accepted
    without further question, and only a true one has to earn it.
    """
    if not payload.get("inPublications"):
        return False

    if library_type is not LibraryType.USER:
        raise InvalidInputError(
            f"{library_type.value.capitalize()} items cannot be added to My Publications"
        )

    is_child = bool(payload.get("parentItem")) or (existing is not None and existing.parent_id)
    if not is_child and item_type in NOTE_BEARING_TYPES:
        raise InvalidInputError(
            "Top-level notes and attachments cannot be added to My Publications"
        )

    if item_type == "attachment":
        link_mode = payload.get("linkMode")
        if link_mode is None and existing is not None:
            link_mode = existing.field_values().get("linkMode")
        if str(link_mode).lower() == "linked_file":
            raise InvalidInputError("Linked-file attachments cannot be added to My Publications")

    return True


#: The annotation types an existing annotation may switch between. Read Aloud
#: turns a highlight into an underline and back; every other change of type is
#: refused, upstream and in the desktop client alike.
INTERCHANGEABLE_ANNOTATION_TYPES = frozenset({"highlight", "underline"})


def _check_unchangeable(fields: dict[str, str], existing: Item) -> None:
    """Refuse a write that changes what an existing item cannot change.

    Only what the payload names is asked about, so a partial update that leaves
    a property out changes nothing and is not refused.
    """
    stored = existing.field_values()

    current = stored.get("annotationType")
    wanted = fields.get("annotationType")
    if (
        current
        and wanted is not None
        and wanted != current
        and not {current, wanted} <= INTERCHANGEABLE_ANNOTATION_TYPES
    ):
        raise InvalidInputError(
            f"Cannot change existing annotationType for item {existing.library_id}/{existing.key}"
        )

    # Upstream lowers the case of a link mode before comparing it.
    current = stored.get("linkMode")
    wanted = fields.get("linkMode")
    if current and wanted is not None and wanted.lower() != current.lower():
        raise InvalidInputError("Cannot change attachment linkMode")


def validate_item(
    payload: dict[str, Any],
    existing: Item | None = None,
    library_type: LibraryType = LibraryType.USER,
    *,
    label: str | None = None,
) -> dict[str, Any]:
    """Check an item's JSON against the schema and return its parts.

    Args:
        existing: The stored item, when the payload addresses one. An object
            that names an existing item and omits ``itemType`` is a partial
            update, and takes the type from that item.
        library_type: Which kind of library is being written to. Only a
            personal library has a My Publications.
        label: How a refusal names the item, ``library/key``, when known.

    Raises:
        InvalidInputError: if the item type, a field or a creator type is not
            valid for this item.
    """
    item_type = payload.get("itemType")
    if not isinstance(item_type, str):
        if existing is None:
            raise InvalidInputError("'itemType' property not provided")
        item_type = existing.item_type

    schema = get_schema()
    type_ = schema.get_item_type(item_type)

    if (key := payload.get("key")) is not None and key != "" and not is_valid_key(str(key)):
        raise InvalidInputError(f"'{key}' is not a valid item key")

    unlisted = UNLISTED_FIELDS.get(item_type, ())

    fields: dict[str, str] = {}
    # Fields sent empty that the type does not have. Upstream turns `""` and
    # null into false before asking whether a field fits the type, so they are
    # a clear rather than a refusal: the desktop's patch blanks every field an
    # item lost by changing type.
    cleared: set[str] = set()
    for name, value in payload.items():
        if name in STRUCTURAL_KEYS:
            continue
        if name in unlisted:
            # `md5` and `mtime` are null in an empty template, and null means
            # absent rather than the string "None". Upstream skips them empty as
            # well, so they are never stored as "" and are served as null.
            # `lastRead` is the exception: upstream clears it with null.
            if name == "lastRead":
                fields[name] = _last_read(value, library_type)
            elif value is not None and not (name in FILE_STATE_FIELDS and value == ""):
                if name == "md5":
                    fields[name] = _checked_md5(value)
                elif name == "mtime":
                    fields[name] = _mtime(value)
                else:
                    fields[name] = str(value)
            continue
        if name not in schema.all_field_names:
            raise InvalidInputError(f"Invalid field '{name}'")
        if name not in type_.field_names:
            if value is None or value == "":
                cleared.add(name)
                continue
            raise InvalidInputError(f"'{name}' is not a valid field for type '{item_type}'")
        if isinstance(value, list):
            # Stored as its Python spelling, "['a']", before this.
            raise InvalidInputError(f"Unexpected array for property '{name}'")
        if isinstance(value, dict):
            # Upstream's string conversion of an object is a 500; a 400 says
            # the same thing to the client that sent it.
            raise InvalidInputError(f"Unexpected object for property '{name}'")
        fields[name] = "" if value is None else _php_text(value)
        if name == "accessDate":
            fields[name] = _access_date(fields[name])

    if item_type == "attachment":
        # Upstream stores a link mode as a number and names it back in lower
        # case, so any spelling of a known mode is accepted and served alike.
        if "linkMode" in fields:
            link_mode = fields["linkMode"].lower()
            if link_mode not in LINK_MODES:
                raise InvalidInputError(f"'{fields['linkMode']}' is not a valid linkMode")
            fields["linkMode"] = link_mode
        elif existing is None:
            raise InvalidInputError("'linkMode' property not provided")
        link_mode = fields.get("linkMode") or (
            existing.field_values().get("linkMode", "") if existing else ""
        )
        # Upstream asks this whenever an attachment property is set, which
        # creating one always does; the desktop refuses to save such an item,
        # so one stored here would stop every member's sync. A write naming
        # none of them, such as trashing it, still reaches one stored before.
        if (
            link_mode == "linked_file"
            and library_type is not LibraryType.USER
            and fields.keys() & set(unlisted)
        ):
            raise InvalidInputError("Linked files can only be added to user libraries")
        _check_attachment_properties(payload, link_mode)
        check_file_name(fields.get("filename", ""), existing)

    if existing is not None and existing.item_type == item_type:
        _check_unchangeable(fields, existing)

    # Notes carry their content outside the schema's field list.
    if item_type in NOTE_BEARING_TYPES:
        # Items::updateFromJSON calls setNote only for a supplied property.
        # An omitted note in a partial upload must not erase its stored text.
        if "note" in payload or existing is None:
            fields["note"] = str(payload.get("note", ""))
    elif "note" in payload:
        raise InvalidInputError(f"'note' is not a valid field for type '{item_type}'")

    if item_type == "annotation":
        _check_annotation(payload, fields, existing)
    _check_field_lengths(fields, label)

    collections = payload.get("collections", [])
    if not isinstance(collections, list):
        raise InvalidInputError("'collections' must be an array")
    # Malformed keys are the request's fault, as upstream says with a 400,
    # rather than a 409 for a collection that could never have existed.
    for collection_key in collections:
        if not is_valid_key(str(collection_key)):
            raise InvalidInputError(f"'{collection_key}' is not a valid collection key")
    parent = payload.get("parentItem")
    if parent not in (None, False, "") and not is_valid_key(str(parent)):
        raise InvalidInputError("'parentItem' must be a valid item key or false")

    # Shared with collections, so both accept the empty array upstream allows
    # and both expand a predicate naming several objects.
    relations = parse_relations(payload)

    # `parentItem: false` takes a child out from under its parent, which is how
    # the desktop says a note or attachment moved out to the library: its
    # patch turns a parent that went away into `false`. Upstream also reads
    # `collections` on a child as the same thing, "implicit parentItem: false
    # for PATCH if collections provided", for a client bug it names -- a child
    # cannot be in a collection, so being filed in one says it is a child no
    # longer.
    unparenting = "parentItem" in payload and not payload["parentItem"]
    if (
        existing is not None
        and existing.parent_id is not None
        and "parentItem" not in payload
        and collections
    ):
        unparenting = True

    parsed = {
        "item_type": item_type,
        "key": payload.get("key") or None,
        "version": payload.get("version"),
        "parent_item": payload.get("parentItem") or None,
        "unparenting": unparenting,
        "cleared": cleared,
        "fields": fields,
        "creators": _validate_creators(
            item_type, payload.get("creators", []), creating=existing is None
        ),
        "tags": _validate_tags(payload.get("tags", [])),
        "collections": [str(key) for key in collections],
        "relations": relations,
        "date_added": _parse_timestamp(payload.get("dateAdded"), "dateAdded"),
        "date_modified": _parse_timestamp(payload.get("dateModified"), "dateModified"),
        # Which of the list-valued properties the object actually carried.
        # `updateFromJSON` walks the properties that are there --
        # `foreach ($json as $key=>$val)` -- and hands each to its setter, so an
        # empty array reaches `setCollections([])` and empties the list. Only an
        # absent property is left alone. Reading empty and absent as one thing
        # left no way to say "none", and `_apply` is where the difference is
        # spent.
        "mentioned": {name for name in LIST_PROPERTIES if name in payload},
    }

    # The two flags are carried only when the object mentions them, because
    # that is the difference upstream makes between "set it to false" and "I am
    # not talking about it": `if (isset($json->deleted) || !$partialUpdate)`,
    # and the same line again for `inPublications`. A patch that restated
    # neither would otherwise take an item out of the trash and out of My
    # Publications while changing its title. `_apply` clears both when the
    # write replaces, which is where the second half of that condition lives.
    if "deleted" in payload:
        # Upstream takes a boolean or 0 and 1 and refuses anything else, as
        # objectwrites.parse_deleted does for collections: "false" is truthy.
        deleted = payload["deleted"]
        if not isinstance(deleted, bool) and deleted not in (0, 1):
            raise InvalidInputError("'deleted' must be a boolean")
        parsed["deleted"] = bool(deleted)
    if "inPublications" in payload:
        parsed["in_publications"] = _validate_publications(
            payload, item_type, library_type, existing
        )

    return parsed


@dataclass(frozen=True, slots=True)
class _Links:
    """An item's tag and collection links as stored, by what they name."""

    tags: dict[tuple[str, int], int]
    collections: dict[str, int]


async def _links(session: AsyncSession, item: Item) -> _Links:
    """Read the tags and collections ``item`` carries, one statement each."""
    tags = await session.execute(
        select(Tag.name, Tag.type, Tag.id)
        .join(ItemTag, ItemTag.tag_id == Tag.id)
        .where(ItemTag.item_id == item.id)
    )
    collections = await session.execute(
        select(Collection.key, Collection.id)
        .join(CollectionItem, CollectionItem.collection_id == Collection.id)
        .where(CollectionItem.item_id == item.id)
    )
    return _Links(
        tags={(name, type_): tag_id for name, type_, tag_id in tags},
        collections=dict(collections.all()),
    )


class _State(NamedTuple):
    """Everything about an item that a client can change.

    Deliberately excludes the version and ``serverDateModified``, which the
    server sets: comparing those would make every object look different. The
    sort keys are excluded too, being derived from the fields.
    """

    item_type: str
    deleted: bool
    in_publications: bool
    date_added: datetime | None
    date_modified: datetime | None
    parent_id: int | None
    fields: tuple[tuple[str, str], ...]
    creators: tuple[tuple[Any, ...], ...]
    relations: tuple[tuple[str, str], ...]
    tags: tuple[tuple[str, int], ...]
    collections: tuple[str, ...]


def _state(item: Item, links: _Links) -> _State:
    """``item`` as stored, with the links it carries."""
    return _State(
        item_type=item.item_type,
        deleted=item.deleted,
        in_publications=item.in_publications,
        date_added=item.date_added,
        date_modified=item.date_modified,
        parent_id=item.parent_id,
        fields=tuple(sorted((entry.field, entry.value) for entry in item.fields)),
        creators=tuple(
            (
                creator.position,
                creator.creator_type,
                creator.first_name,
                creator.last_name,
                creator.name,
            )
            for creator in sorted(item.creators, key=lambda c: c.position)
        ),
        relations=tuple(
            sorted((relation.predicate, relation.object) for relation in item.relations)
        ),
        tags=tuple(sorted(links.tags)),
        collections=tuple(sorted(links.collections)),
    )


def _predict(
    before: _State, parsed: dict[str, Any], *, replace: bool, parent_id: int | None, now: datetime
) -> _State:
    """The state :func:`_apply` would leave ``before`` in, worked out without writing.

    Each line is the rule ``_apply`` follows for the same property, and
    ``tests/test_unchanged.py`` holds the two together by putting every payload
    shape both ways.
    """
    mentioned = parsed["mentioned"]
    fields = dict(parsed["fields"]) if replace else dict(before.fields) | parsed["fields"]
    for name in parsed["cleared"]:
        fields.pop(name, None)
    return _State(
        item_type=parsed["item_type"],
        deleted=(
            parsed.get("deleted", False) if replace or "deleted" in parsed else before.deleted
        ),
        in_publications=(
            parsed.get("in_publications", False)
            if replace or "in_publications" in parsed
            else before.in_publications
        ),
        date_added=parsed["date_added"] or before.date_added or now,
        # Absent, it is stamped only if something else changes -- upstream's
        # `if ($item->hasChanged() && !$skipDateModifiedUpdate)` -- so it is no
        # difference on its own. Predicting `now` made a patch that changes
        # nothing look changed whenever a second had passed since the last one.
        date_modified=parsed["date_modified"] or before.date_modified,
        parent_id=(
            parent_id
            if parent_id is not None or replace or parsed["unparenting"]
            else before.parent_id
        ),
        fields=tuple(sorted(fields.items())),
        creators=(
            tuple(
                (
                    index,
                    creator["creatorType"],
                    creator.get("firstName"),
                    creator.get("lastName"),
                    creator.get("name"),
                )
                for index, creator in enumerate(parsed["creators"])
            )
            if replace or "creators" in mentioned
            else before.creators
        ),
        relations=(
            tuple(sorted(parsed["relations"]))
            if replace or "relations" in mentioned
            else before.relations
        ),
        tags=tuple(sorted(parsed["tags"])) if replace or "tags" in mentioned else before.tags,
        collections=(
            tuple(sorted(set(parsed["collections"])))
            if replace or "collections" in mentioned
            else before.collections
        ),
    )


def _edits(before: _State, after: _State) -> bool:
    """Whether going from ``before`` to ``after`` is an edit of the item.

    Upstream's ``Items::updateFromJSON`` skips "Date Modified" and "Modified
    By" when only collections, relations or ``inPublications`` change: filing
    somebody's item, relating it to another or publishing it is not editing
    it. The item still takes the new version, so clients hear about it.

    Asked of what a client sends, as upstream asks it. The browser's own
    errands are the desktop's, which stamps both unless it says otherwise:
    filing and relating say so, in :func:`refile_items` and in the route.
    """

    def edited(state: _State) -> _State:
        return state._replace(collections=(), relations=(), in_publications=False)

    return edited(before) != edited(after)


def _retype(item: Item, parsed: dict[str, Any]) -> None:
    """Fold upstream's `setType` into a patch that changes ``item``'s type.

    Stored fields the new type lacks move to its field for the same base, or
    are cleared; what the patch sends itself wins over what would move. Stored
    creators of a type the new item type lacks become contributors, which every
    type has, unless the patch restates the creators. A patch from the desktop
    has already done all of this and sends the result; one from anybody else
    sending only `itemType` would otherwise leave fields the item can no longer
    have, and creators it cannot either.
    """
    schema = get_schema()
    moved, dropped = schema.retype_fields(item.item_type, parsed["item_type"], item.field_values())
    parsed["fields"] = moved | parsed["fields"]
    parsed["cleared"] = (parsed["cleared"] | dropped) - parsed["fields"].keys()

    if "creators" not in parsed["mentioned"]:
        valid = schema.get_item_type(parsed["item_type"]).creator_type_names
        parsed["creators"] = [
            {
                "creatorType": (
                    creator.creator_type if creator.creator_type in valid else "contributor"
                ),
                **(
                    {"name": creator.name}
                    if creator.name is not None
                    else {
                        "firstName": creator.first_name or "",
                        "lastName": creator.last_name or "",
                    }
                ),
            }
            for creator in sorted(item.creators, key=lambda c: c.position)
        ]
        parsed["mentioned"] = parsed["mentioned"] | {"creators"}


async def _parent(
    session: AsyncSession, library: Library, parsed: dict[str, Any], permit: Access | None
) -> Item | None:
    """The parent ``parsed`` names, or ``None`` if it names none."""
    if parsed["parent_item"] is None:
        return None
    key = str(parsed["parent_item"])
    try:
        return await get_item(session, library, key, permit=permit, related=False)
    except NotFoundError:
        # Missing, or outside what the credential may see: the same answer
        # either way, so a write cannot ask whether a key exists.
        raise MissingObjectError(f"Parent item {key} not found", parentItem=key) from None


#: The item types that may have a parent at all: upstream's `setSourceKey`.
CHILD_TYPES = NOTE_BEARING_TYPES | {"annotation"}

#: Annotation types every reader makes. The others -- image, ink, free text --
#: only the PDF reader does.
TEXT_ANNOTATION_TYPES = frozenset({"highlight", "underline", "note"})

#: What the readers open, by content type: PDFs, EPUBs and HTML snapshots.
READABLE_CONTENT_TYPES = frozenset({"application/pdf", "application/epub+zip", "text/html"})


async def _check_parent(
    session: AsyncSession, item_type: str, fields: dict[str, str], parent: Item | None
) -> None:
    """Refuse a parent this item cannot have, as upstream's `Zotero_Item::save` does.

    Asked of an item being created or moved, never of one re-sent where it
    is: upstream asks a note about its parent only on insert, and an item a
    laxer server once stored under the wrong parent should keep syncing.

    Args:
        fields: The item's field values as they will be, stored and sent.
    """
    if item_type == "annotation":
        if parent is None:
            raise InvalidInputError("Annotation item must have a parent item")
        rows = await session.execute(
            select(ItemField.field, ItemField.value).where(
                ItemField.item_id == parent.id, ItemField.field.in_(("linkMode", "contentType"))
            )
        )
        stored = dict(rows.all())
        if parent.item_type != "attachment" or stored.get("linkMode") == "linked_url":
            raise InvalidInputError(
                f"Parent item {parent.key} of annotation must be a file attachment"
            )
        annotation_type = fields.get("annotationType", "")
        content_type = stored.get("contentType", "")
        if annotation_type in TEXT_ANNOTATION_TYPES:
            if content_type not in READABLE_CONTENT_TYPES:
                # Upstream's message still says "must be a PDF attachment", a
                # leftover marked TEMP beside the one it meant to say, which
                # is this; its check already takes all three.
                raise InvalidInputError(
                    f"Parent item {parent.key} of {annotation_type} annotation "
                    "must be a PDF, EPUB, or HTML attachment"
                )
        elif content_type != "application/pdf":
            raise InvalidInputError(
                f"Parent attachment {parent.key} of {annotation_type} annotation must be a PDF"
            )
        return

    embedded_image = item_type == "attachment" and fields.get("linkMode") == "embedded_image"
    if embedded_image:
        # An image pasted into a note: it belongs to the note, and is one.
        if parent is None:
            raise InvalidInputError("Embedded-image attachment must have a parent item")
        if not fields.get("contentType", "").startswith("image/"):
            raise InvalidInputError("Embedded-image attachment must have an image content type")
    if parent is None:
        return
    if item_type == "attachment" and parent.parent_id is not None and not embedded_image:
        raise InvalidInputError(f"Parent item {parent.key} cannot be a child attachment")
    regular = parent.item_type not in CHILD_TYPES
    if not (regular or (embedded_image and parent.item_type == "note")):
        raise InvalidParentError(
            "Parent item cannot be a note or attachment", parentItem=parent.key
        )


async def _apply(
    session: AsyncSession,
    library: Library,
    item: Item,
    parsed: dict[str, Any],
    version: int,
    *,
    replace: bool,
    permit: Access | None = None,
    parent_id: int | None = None,
    links: _Links | None = None,
    stamp: bool = True,
) -> None:
    """Write ``parsed`` onto ``item``, adding it to the session if it is new.

    Everything stored on the item's own row is settled before the first query
    that could flush it, so a new item is one INSERT and a changed one one
    UPDATE, rather than an INSERT or UPDATE followed by another for the parent
    and another for the sort keys.

    Args:
        replace: Whether omitted properties are cleared. ``PUT`` replaces,
            ``PATCH`` leaves anything it does not mention alone.
        parent_id: The parent ``parsed`` names, already looked up -- the lookup
            flushes, and anything assigned before it would be written by it and
            then written again.
        links: The tags and collections the item carries, if already read. A
            new item carries none.
        stamp: Whether ``dateModified`` becomes now when the write does not
            set it. See :func:`_edits`.
    """
    relinking = replace or bool({"tags", "collections"} & parsed["mentioned"])
    if links is None and relinking:
        links = _Links({}, {}) if item.id is None else await _links(session, item)
    session.add(item)

    item.item_type = parsed["item_type"]
    item.version = version
    # A partial update leaves alone what it did not mention -- `validate_item`
    # carries the flag only when the object named it -- and a replacing write
    # means what it omits.
    if replace or "deleted" in parsed:
        item.deleted = parsed.get("deleted", False)
    if replace or "in_publications" in parsed:
        item.in_publications = parsed.get("in_publications", False)

    # Client timestamps round-trip; the server's own is always now, which is what
    # makes sorting by `serverDateModified` trustworthy.
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    if parsed["date_added"] is not None:
        item.date_added = parsed["date_added"]
    elif item.date_added is None:
        item.date_added = now
    if parsed["date_modified"] is not None:
        item.date_modified = parsed["date_modified"]
    elif stamp or item.date_modified is None:
        item.date_modified = now
    item.server_date_modified = now

    if replace:
        item.fields = [
            ItemField(field=name, value=value) for name, value in parsed["fields"].items()
        ]
    else:
        if parsed["cleared"]:
            item.fields = [field for field in item.fields if field.field not in parsed["cleared"]]
        existing = {field.field: field for field in item.fields}
        for name, value in parsed["fields"].items():
            if name in existing:
                existing[name].value = value
            else:
                item.fields.append(ItemField(field=name, value=value))

    if replace or "creators" in parsed["mentioned"]:
        item.creators = [
            ItemCreator(
                position=index,
                creator_type=creator["creatorType"],
                first_name=creator.get("firstName"),
                last_name=creator.get("lastName"),
                name=creator.get("name"),
            )
            for index, creator in enumerate(parsed["creators"])
        ]

    if replace or "relations" in parsed["mentioned"]:
        item.relations = [
            ItemRelation(predicate=predicate, object=obj) for predicate, obj in parsed["relations"]
        ]

    if parent_id is not None or replace or parsed["unparenting"]:
        item.parent_id = parent_id

    # Sort keys are recomputed from whatever the item now holds, so a PATCH that
    # changes only the title still reorders correctly.
    values = item.field_values()
    item.sort_title = itemdata.derive_sort_title(item.item_type, values)
    item.sort_creator = itemdata.derive_sort_creator(item.creators)
    item.sort_date = itemdata.derive_sort_date(item.item_type, values)
    item.sort_date_sql = itemdata.sort_date_sql(item.sort_date)

    # An update that rewrites no links can wait for whatever flushes next, so a
    # selection's worth of them goes out together. A new item always has its
    # links written, if only as none.
    if links is None:
        return

    await session.flush()

    if replace or "tags" in parsed["mentioned"]:
        await _retag(session, library, item, parsed["tags"], version, links.tags)

    if replace or "collections" in parsed["mentioned"]:
        await _refile(
            session,
            library,
            item,
            parsed["collections"],
            links.collections,
            inside=permit.collections if permit is not None else None,
        )


async def _retag(
    session: AsyncSession,
    library: Library,
    item: Item,
    wanted: list[tuple[str, int]],
    version: int,
    current: dict[tuple[str, int], int],
) -> None:
    """Give ``item`` exactly the tags ``wanted``, touching only the links that differ.

    Every tag named takes ``version``, whether its link is new or not.
    """
    named = set(wanted)
    gone = [tag_id for pair, tag_id in current.items() if pair not in named]
    if gone:
        await session.execute(
            delete(ItemTag).where(ItemTag.item_id == item.id, ItemTag.tag_id.in_(gone))
        )

    tags = await resolve_tags(session, library, wanted)
    for pair in wanted:
        tags[pair].version = version
        if pair not in current:
            session.add(ItemTag(item_id=item.id, tag_id=tags[pair].id))


async def _refile(
    session: AsyncSession,
    library: Library,
    item: Item,
    keys: list[str],
    stored: dict[str, int],
    *,
    inside: frozenset[int] | None = None,
) -> None:
    """Put ``item`` in exactly the collections ``keys``, touching only the links that differ.

    ``inside`` is a collection-confined grant's collections. What lies outside
    them the credential can neither see nor change: naming one is not found, as
    a collection that does not exist, and the item's links to them are kept,
    since a list that leaves out what the caller was never shown does not ask
    for them to go.
    """
    wanted = list(dict.fromkeys(keys))
    ids: dict[str, int] = {}
    if wanted:
        rows = await session.execute(
            select(Collection.key, Collection.id).where(
                Collection.library_id == library.id, Collection.key.in_(wanted)
            )
        )
        ids = dict(rows.all())
    for key in wanted:
        if key not in ids or (inside is not None and ids[key] not in inside):
            raise MissingObjectError(f"Collection {key} not found", collection=key)

    current = set(stored.values())
    filed = [ids[key] for key in wanted]
    gone = current - set(filed)
    if inside is not None:
        gone &= inside
    if gone:
        await session.execute(
            delete(CollectionItem).where(
                CollectionItem.item_id == item.id, CollectionItem.collection_id.in_(gone)
            )
        )
    for collection_id in filed:
        if collection_id not in current:
            session.add(CollectionItem(collection_id=collection_id, item_id=item.id))


async def save_item(
    session: AsyncSession,
    library: Library,
    payload: dict[str, Any],
    version: int,
    *,
    key: str | None = None,
    replace: bool = True,
    require_version: bool = False,
    detect_unchanged: bool = False,
    actor_id: int | None = None,
    permit: Access | None = None,
    stored: Item | None = None,
    restates_date: bool = True,
) -> Item | None:
    """Create or update one item and return it.

    Args:
        version: Library version to stamp the item with.
        key: Key of the item being addressed, for key-based writes.
        replace: Whether omitted properties are cleared.
        require_version: Whether the payload must state the version it replaces.
        detect_unchanged: Return ``None``, writing nothing, when the payload
            describes what is already stored.
        actor_id: Who is writing. Recorded in a group library so the item can
            say who added it and who last changed it.
        permit: What the caller may write. ``None`` for a path with no
            credential to hold to -- a restore, an import, the command line.
        stored: The item ``key`` names, when the caller already holds it.
        restates_date: Whether a ``dateModified`` equal to the stored one says
            that the item was not edited, as the desktop means it, rather than
            being sent back unread with everything else.
    """
    payload = editable(payload)
    # The item has to be resolved before validation, because an object naming an
    # existing item may omit properties that a new one must carry.
    target_key = key or (payload.get("key") if is_valid_key(str(payload.get("key", ""))) else None)

    item = stored
    if item is None and target_key:
        item = await session.scalar(
            select(Item).where(Item.library_id == library.id, Item.key == str(target_key))
        )

    if (
        item is not None
        and permit is not None
        and not permit.notes
        and await is_note_content(session, item)
    ):
        # A note withheld from this credential is not there for it, on the way
        # out or in: reading it is a 404, so writing it must be one too, and
        # before validation, whose messages would say what the item is.
        raise NotFoundError("Item does not exist")
    if item is None and target_key:
        # A batch entry naming a key states its version whether or not the
        # item exists, upstream's `$requireVersion = 1`; a write addressed by
        # its URL may create the item without one.
        check_object_version(0, payload.get("version"), required=require_version and key is None)
    parsed = validate_item(
        payload,
        item,
        library.type,
        label=f"{library.id}/{target_key}" if target_key else None,
    )

    if not restates_date and item is not None and parsed["date_modified"] == item.date_modified:
        parsed["date_modified"] = None

    # An object that addresses an existing item without restating its type is a
    # diff against what the server already holds, so it must not clear the rest.
    if item is not None and "itemType" not in payload:
        replace = False
    # A new item has nothing to preserve, so writing it as a diff and writing it
    # as a replacement describe the same result. It is written as a replacement
    # because that assigns the field, creator and relation collections rather
    # than reading them, and reading an unloaded collection off a row that has
    # just been flushed is a lazy load -- which under async SQLAlchemy is a
    # `MissingGreenlet` rather than a query. `save_collection` and `save_search`
    # reach the same place by treating an object as partial only when it names
    # one that exists.
    if item is None:
        replace = True

    if item is not None and not replace and parsed["item_type"] != item.item_type:
        _retype(item, parsed)

    links = None
    creating = item is None
    # Who created the item under this key before it was deleted, if anybody.
    creator = None
    if item is None:
        # Added by `_apply`, once the parent is known.
        item = Item(
            library_id=library.id,
            key=coerce_key(str(target_key) if target_key else None),
            version=version,
        )
        if target_key:
            # A key that comes back -- a desktop keeping its edit over a remote
            # deletion, or replacing the online library -- leaves the deletion
            # log, as upstream's `Zotero_Item::save` has it. A client that last
            # synced before the deletion fetches the item first and applies
            # `/deleted` after, and would otherwise erase what it just fetched.
            # In a group the item keeps who created it, as it does upstream:
            # another member's replacing the library does not make it theirs.
            creator = await forget_deletion(session, library, DeletedObjectType.ITEM, item.key)
    else:
        if permit is not None:
            if permit.collections is not None and not await in_collections(
                session, item, permit.collections
            ):
                # An item outside a resource-scoped grant is not found, exactly
                # as it is on the way in -- so a write cannot be used to ask
                # whether a key exists after a read was refused for saying so.
                raise NotFoundError("Item does not exist")
            # Asked of the item as stored, before anything is applied to it.
            # Trashing is asked separately, because sending `deleted` on
            # something already in the trash is not a removal and re-sending an
            # item unchanged should not be refused as one.
            permit.require_change(item.created_by_user_id)
            if parsed.get("deleted") and not item.deleted:
                permit.require_remove(item.created_by_user_id)
        check_object_version(item.version, parsed["version"], required=require_version)

    if parsed["parent_item"] is not None:
        if str(parsed["parent_item"]) == item.key:
            # Upstream's words, its advice included: the desktop shows them.
            raise InvalidInputError(
                f"Item {item.key} cannot be a child of itself\n\n"
                "Check your database integrity from the Advanced → Files and Folders "
                "pane of the Zotero preferences."
            )
        if parsed["item_type"] not in CHILD_TYPES:
            # Upstream's `setSourceKey` throws without a code here, which
            # reaches the client as a 500; it is the client's mistake.
            raise InvalidInputError("Only notes, attachments and annotations can have a parent")
    elif parsed["item_type"] not in CHILD_TYPES and item.parent_id is not None:
        # A note made into a book leaves its parent. Upstream keeps it there,
        # where the book is in no listing, and its former parent can then be
        # made into a note below it.
        parsed["unparenting"] = True

    # Looked up before anything is assigned: see `_apply`.
    parent = await _parent(session, library, parsed, permit)
    parent_id = parent.id if parent is not None else None

    # Where the item will hang once written, and whether that is anywhere new.
    keeps_parent = parent is None and not (replace or parsed["unparenting"])
    effective_parent_id = item.parent_id if keeps_parent else parent_id
    if effective_parent_id is not None:
        # Items::validateJSONItem refuses explicit collections on a child;
        # Item::save deletes former standalone memberships on a parent change.
        # Desktop sync omits collections once an item is a child, so leaving
        # them alone here sends invalid child/collection pairs to other clients
        # (issue #64). Normalize before unchanged detection as well as writing.
        if parsed["collections"]:
            raise InvalidInputError("Child items cannot be assigned to collections")
        parsed["mentioned"].add("collections")
    if creating or (not keeps_parent and parent_id != item.parent_id):
        fields = ({} if creating else item.field_values()) | parsed["fields"]
        if not creating and fields.get("linkMode") == "embedded_image":
            raise InvalidInputError("Cannot change parent item of embedded-image attachment")
        await _check_parent(session, parsed["item_type"], fields, parent)
    if (
        parsed["item_type"] == "annotation"
        and "annotationSortIndex" in parsed["fields"]
        and effective_parent_id is not None
    ):
        await _check_sort_index(
            session, effective_parent_id, parsed["fields"]["annotationSortIndex"]
        )

    stamp = True
    if detect_unchanged and not creating:
        # Decided by what writing would produce rather than by writing it and
        # looking: the comparison upstream makes, at the cost of reading the
        # links, which writing would have read anyway.
        links = await _links(session, item)
        before = _state(item, links)
        now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
        after = _predict(before, parsed, replace=replace, parent_id=parent_id, now=now)
        if before == after:
            return None
        stamp = _edits(before, after)

    # Who wrote it is stamped with everything else, so it is not an UPDATE of
    # its own, and only once the write is known to change something: re-sending
    # an item exactly as stored does not rewrite who last touched it. Upstream
    # reaches the same place from the other direction: nothing is written, so
    # its `groupItems` update never runs.
    if library.type is LibraryType.GROUP and actor_id is not None:
        if creating:
            # Upstream inserts both columns on create, and its serialiser then
            # collapses them because they are equal.
            item.created_by_user_id = creator or actor_id
        if stamp:
            item.last_modified_by_user_id = actor_id

    await _apply(
        session,
        library,
        item,
        parsed,
        version,
        replace=replace,
        permit=permit,
        parent_id=parent_id,
        links=links,
        stamp=stamp,
    )

    if permit is not None and permit.collections is not None:
        # Asked again of the item as written. A confined credential may move an
        # item between the collections it was given and may not walk one out of
        # them -- nor create one outside them, which is the same question asked
        # of a row that did not exist a moment ago. `session.flush` has already
        # run inside `_apply`, so the collection rows this reads are the new
        # ones and the answer is about what the write actually produced.
        await session.flush()
        if not await in_collections(session, item, permit.collections):
            raise ForbiddenError(
                "This application was given access to particular collections, "
                "and this item is not in any of them"
            )

    return item


async def refile_items(
    session: AsyncSession,
    library: Library,
    items: Sequence[Item],
    version: int,
    *,
    add: Sequence[str] = (),
    remove: Sequence[str] = (),
    permit: Access | None = None,
) -> None:
    """File ``items`` into the collections ``add`` and out of those in ``remove``.

    Filing is an add-and-remove errand computed from what is stored, so it
    states no version and restates none of the item: :func:`save_item` would
    take the caller's whole idea of the item and write that, and the browser's
    idea of it may be minutes stale. Where each item is filed now is read here
    for the same reason: a collection added from the desktop since the page was
    drawn must not disappear because the browser did not know about it.

    Everything else about the items is left alone, ``deleted`` included: filing
    something is not untrashing it.

    Filing is a change to the *item*, not to the collections, which is why a
    member restricted to their own items may file one of theirs into a
    collection somebody else made -- and may not file somebody else's item
    anywhere.

    A statement per kind of row for the whole selection, not per item.
    """
    ids = [item.id for item in items]
    confined = permit.collections if permit is not None else None
    if permit is not None:
        inside: set[int] = set()
        if confined is not None:
            for chunk in chunked(ids):
                inside.update(
                    await session.scalars(
                        select(Item.id).where(Item.id.in_(chunk), confined_to_collections(confined))
                    )
                )
        for item in items:
            if confined is not None and item.id not in inside:
                raise NotFoundError("Item does not exist")
            permit.require_change(item.created_by_user_id)

    if add and any(item.parent_id is not None for item in items):
        # The rule `save_item` keeps, and the desktop refuses a drop carrying
        # a child rather than filing the rest. Taking one out stays allowed:
        # that is how one filed by an earlier altero is repaired.
        raise InvalidInputError("Child items cannot be assigned to collections")

    filed: dict[int, dict[str, int]] = {item_id: {} for item_id in ids}
    for chunk in chunked(ids):
        rows = await session.execute(
            select(CollectionItem.item_id, Collection.key, Collection.id)
            .join(Collection, Collection.id == CollectionItem.collection_id)
            .where(CollectionItem.item_id.in_(chunk))
        )
        for item_id, key, collection_id in rows:
            filed[item_id][key] = collection_id

    adding = list(dict.fromkeys(add))
    found: dict[str, int] = {}
    if adding:
        rows = await session.execute(
            select(Collection.key, Collection.id).where(
                Collection.library_id == library.id, Collection.key.in_(adding)
            )
        )
        found = dict(rows.all())

    for item in items:
        keep = {key: cid for key, cid in filed[item.id].items() if key not in remove}
        for key in adding:
            if key in keep:
                continue
            if key not in found:
                raise NotFoundError(f"Collection {key} not found")
            keep[key] = found[key]
        if confined is not None:
            # Filing is a write to the item, and the item has to stay inside
            # the grant afterwards. A collection the caller cannot see is not
            # found rather than refused, as it is everywhere else.
            for key, collection_id in keep.items():
                if collection_id not in confined:
                    raise NotFoundError(f"Collection {key} not found")
            if not keep:
                # Filing something nowhere takes it out of every collection,
                # and out of the grant with them. Refused rather than allowed
                # and then lost.
                raise ForbiddenError(
                    "This application was given access to particular collections, "
                    "and this would take the item out of all of them"
                )
        for key, collection_id in keep.items():
            if key not in filed[item.id]:
                session.add(CollectionItem(collection_id=collection_id, item_id=item.id))

    # Named on both sides, a collection ends up filed, as it does above.
    removing = [key for key in dict.fromkeys(remove) if key not in found]
    if removing:
        removed = select(Collection.id).where(
            Collection.library_id == library.id, Collection.key.in_(removing)
        )
        for chunk in chunked(ids):
            await session.execute(
                delete(CollectionItem).where(
                    CollectionItem.item_id.in_(chunk), CollectionItem.collection_id.in_(removed)
                )
            )

    # The items changed, so they take the new version: a client that has them
    # must hear about this, and where an item is filed is part of what it
    # syncs. Their `dateModified` and who last changed them stay: filing is
    # not an edit, as `_edits` has it for the same change made over the API.
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    for item in items:
        item.version = version
        item.server_date_modified = now

    await session.flush()


async def _copyable(session: AsyncSession, item: Item) -> dict[str, Any]:
    """Return ``item`` as a payload that would create it again elsewhere.

    What is left out is what belongs to the library it came from rather than to
    the item: its key and version, which the copy gets its own of; its
    collections, because those collections are in the other library; its
    relations, which name objects by URI and would point at the original
    library's items; ``inPublications``, which is a decision about *this*
    library's public profile rather than a property of the work; and
    ``lastRead``, which is when one person read it, and which a group refuses.
    """
    payload: dict[str, Any] = {"itemType": item.item_type}
    payload.update(item.field_values())
    payload.pop("lastRead", None)

    if item.creators:
        payload["creators"] = [
            {"creatorType": creator.creator_type, "name": creator.name}
            if creator.name is not None
            else {
                "creatorType": creator.creator_type,
                "firstName": creator.first_name or "",
                "lastName": creator.last_name or "",
            }
            for creator in item.creators
        ]

    tags = (await tags_for(session, [item])).get(item.id, [])
    payload["tags"] = [
        {"tag": name} if type_ == TagType.MANUAL else {"tag": name, "type": type_}
        for name, type_ in tags
    ]
    return payload


async def copy_item(
    session: AsyncSession,
    target: Library,
    item: Item,
    version: int,
    *,
    collection_key: str | None = None,
    actor_id: int | None = None,
    include_files: bool = True,
    files_writable: bool = True,
) -> Item:
    """Copy ``item`` and its children into ``target``, and return the copy.

    A copy and not a move: the original is untouched, which is what dragging
    between libraries does in the desktop client. The copy is a new item in the
    library it lands in -- its own key, its own version, its own ``dateAdded``
    -- because that is what it is. Nothing links it back to the original;
    Zotero's own relation for that is written by the client that made the copy,
    and a server that invented one would be claiming the two are the same work
    on the strength of a drag.

    An attached file needs no copying at all: files are stored under their
    digest, so the copy names the same bytes the original does -- the bytes
    registered for the original, carried over, since whoever copies may read
    them. ``include_files=False`` copies metadata alone when the source is
    public but its files were not granted. Full-text content is not carried
    over -- it is indexed from the file, and the client that holds the file
    will send it again.
    """
    payload = await _copyable(session, item)
    if collection_key:
        payload["collections"] = [collection_key]

    copy = await save_item(session, target, payload, version, actor_id=actor_id)
    assert copy is not None  # A new item is never "unchanged".
    _copy_file(item, copy, include=include_files, writable=files_writable)

    # Children go with it. A note or an attachment cannot stand on its own, and
    # a copy of a book without the note somebody wrote on it is not the copy
    # they asked for.
    children = await session.scalars(
        select(Item).where(Item.parent_id == item.id).order_by(Item.id)
    )
    for child in list(children):
        child_payload = await _copyable(session, child)
        if target.type is not LibraryType.USER and child_payload.get("linkMode") == "linked_file":
            # A group cannot hold one, and the desktop skips one on a drag.
            continue
        child_payload["parentItem"] = copy.key
        copied = await save_item(session, target, child_payload, version, actor_id=actor_id)
        assert copied is not None
        _copy_file(child, copied, include=include_files, writable=files_writable)

    return copy


def _copy_file(source: Item, target: Item, *, include: bool, writable: bool) -> None:
    """Grant the copied bytes only when both libraries' permissions allow it.

    Checked for each registration as it is copied: checking whether a selection
    has any files earlier can be overtaken by an upload to the source library.
    """
    if not include:
        return
    if source.registered_md5 is not None and not writable:
        raise ForbiddenError("You cannot add files to this library")
    target.registered_md5 = source.registered_md5
    target.registered_zip = source.registered_zip


async def _remove(
    session: AsyncSession, library: Library, named: dict[int, str], version: int
) -> None:
    """Remove the items ``named`` by id, everything below them, and the rows that point at them.

    A statement per table per chunk rather than several per item: the trash a
    reader empties can hold thousands.
    """
    # A note or attachment cannot outlive its parent: it has nothing left to
    # attach to, and the row it points at would be gone. An item already found
    # is not descended into again, so items that are each other's parent end
    # the walk rather than keeping it going.
    keys = dict(named)
    frontier = list(named)
    while frontier:
        below: list[int] = []
        for chunk in chunked(frontier):
            rows = await session.execute(select(Item.id, Item.key).where(Item.parent_id.in_(chunk)))
            for item_id, key in rows:
                if item_id not in keys:
                    keys[item_id] = key
                    below.append(item_id)
        frontier = below

    everything = list(keys)
    tag_ids: set[int] = set()
    # Kept in the delete log for a group item, so that re-creating it under
    # its key keeps who created it.
    creators: dict[str, int | None] = {}
    # File attachments, whose place in the reader goes with them.
    files: list[str] = []
    for chunk in chunked(everything):
        if library.type is LibraryType.GROUP:
            rows = await session.execute(
                select(Item.key, Item.created_by_user_id).where(Item.id.in_(chunk))
            )
            creators.update(rows.all())
        files.extend(
            await session.scalars(
                select(Item.key).where(
                    Item.id.in_(chunk),
                    Item.item_type == "attachment",
                    ~select(ItemField.item_id)
                    .where(
                        ItemField.item_id == Item.id,
                        ItemField.field == "linkMode",
                        ItemField.value == "linked_url",
                    )
                    .exists(),
                )
            )
        )
        tag_ids.update(
            await session.scalars(select(ItemTag.tag_id).where(ItemTag.item_id.in_(chunk)))
        )
        # An attachment's indexed text, any upload it had authorized and any
        # download it had permitted name the item by id as well, so leaving one
        # behind fails the foreign key on the way out -- which is what deleting
        # a PDF the client had indexed used to do. The stored bytes stay: files
        # are shared by digest, and another item may be the same file.
        for model in (
            ItemTag,
            CollectionItem,
            FullText,
            StorageUpload,
            StorageDownload,
            ItemField,
            ItemCreator,
            ItemRelation,
        ):
            await session.execute(delete(model).where(model.item_id.in_(chunk)))

    # Let go of each other first: a parent may be in an earlier chunk than its
    # child, and in a loop there is no order that would do.
    for chunk in chunked(everything):
        await session.execute(
            update(Item)
            .where(Item.id.in_(chunk), Item.parent_id.is_not(None))
            .values(parent_id=None)
            .execution_options(synchronize_session=False)
        )
    for chunk in chunked(everything):
        await session.execute(delete(Item).where(Item.id.in_(chunk)))

    await _drop_unused_tags(session, sorted(tag_ids))
    await settings.forget_pages(session, library, files)
    await record_deletions(
        session,
        library,
        DeletedObjectType.ITEM,
        [keys[item_id] for item_id in everything],
        version,
        creators=creators,
    )


async def _drop_unused_tags(session: AsyncSession, tag_ids: list[int]) -> None:
    """Remove tags that no item carries any more.

    A tag exists only through its items, so one left with none is invisible over
    the API; without this the row would linger.
    """
    for chunk in chunked(tag_ids):
        await session.execute(
            delete(Tag).where(
                Tag.id.in_(chunk),
                ~select(ItemTag.item_id).where(ItemTag.tag_id == Tag.id).exists(),
            )
        )


#: How deep the walk below the named items goes before it gives up. Zotero
#: nests three levels at most -- an annotation under an attachment under an
#: item -- so anything deeper is a loop in the parent column, not a library.
_DEEPEST = 16


async def _authors_below(session: AsyncSession, parents: list[int]) -> set[int | None]:
    """Return who created each item below ``parents``, at any depth."""
    authors: set[int | None] = set()
    frontier = parents
    for _level in range(_DEEPEST):
        below: list[int] = []
        for chunk in chunked(frontier):
            rows = await session.execute(
                select(Item.id, Item.created_by_user_id).where(Item.parent_id.in_(chunk))
            )
            for item_id, author in rows:
                authors.add(author)
                below.append(item_id)
        if not below:
            break
        frontier = below
    return authors


async def delete_items(
    session: AsyncSession,
    library: Library,
    keys: list[str],
    version: int,
    *,
    permit: Access | None = None,
) -> bool:
    """Remove items outright and record the deletions for ``/deleted``.

    Returns whether any of them was there.

    Every named item is asked about before any of them goes, so a batch a
    restricted member is only partly entitled to takes none of it: the
    alternative is a request that half succeeds and leaves nobody able to say
    which half.
    """
    named = list(dict.fromkeys(keys))
    found: dict[str, tuple[int, int | None]] = {}
    notes: set[str] = set()
    for chunk in chunked(named):
        rows = await session.execute(
            select(Item.key, Item.id, Item.created_by_user_id, note_content()).where(
                Item.library_id == library.id, Item.key.in_(chunk)
            )
        )
        for key, item_id, author, of_a_note in rows:
            found[key] = (item_id, author)
            if of_a_note:
                notes.add(key)

    if permit is not None:
        inside: set[str] | None = None
        if permit.collections is not None:
            inside = set()
            for chunk in chunked(list(found)):
                inside.update(
                    await session.scalars(
                        select(Item.key).where(
                            Item.library_id == library.id,
                            Item.key.in_(chunk),
                            confined_to_collections(permit.collections),
                        )
                    )
                )
        for key in named:
            # Deleting something already gone is not an error.
            if key not in found:
                continue
            if (inside is not None and key not in inside) or (key in notes and not permit.notes):
                # Not found, not forbidden: a refusal here would say the key
                # names something, which is what the grant was drawn to hide.
                raise NotFoundError("Item does not exist")
            permit.require_remove(found[key][1])
        if permit.permission == MemberPermission.OWN:
            # What goes with an item is removed too, and a member held to
            # their own items may not take somebody else's note or attachment
            # out of the library by deleting the parent it hangs from.
            for author in await _authors_below(session, [item_id for item_id, _ in found.values()]):
                permit.require_remove(author)

    if found:
        await _remove(
            session, library, {item_id: key for key, (item_id, _author) in found.items()}, version
        )
    return bool(found)
