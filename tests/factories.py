"""Helpers that put objects into the database for a test to work against."""

from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import (
    ApiKey,
    Collection,
    CollectionItem,
    FullText,
    Group,
    GroupMember,
    Item,
    ItemCreator,
    ItemField,
    ItemTag,
    Library,
    LibraryType,
    SavedSearch,
    SearchCondition,
    Tag,
    User,
)


async def make_user(
    session: AsyncSession,
    user_id: int = 1,
    username: str = "octocat",
    display_name: str = "Mona Lisa",
    email: str | None = None,
) -> User:
    """Create a user together with their personal library."""
    user = User(id=user_id, username=username, display_name=display_name, email=email)
    session.add(user)
    session.add(Library(type=LibraryType.USER, owner_id=user_id, name=display_name or username))
    await session.commit()
    return user


async def make_library(
    session: AsyncSession,
    *,
    library_type: LibraryType = LibraryType.USER,
    owner_id: int = 1,
    name: str = "",
    public: bool = False,
) -> Library:
    library = Library(type=library_type, owner_id=owner_id, name=name, public=public)
    session.add(library)
    await session.commit()
    return library


async def make_group(
    session: AsyncSession,
    *,
    group_id: int = 100,
    owner_id: int = 1,
    name: str = "Test Group",
    public: bool = False,
    members: dict[int, str] | None = None,
    library_editing: str = "members",
) -> Library:
    """Create a group library with its metadata and membership rows."""
    library = Library(type=LibraryType.GROUP, owner_id=group_id, name=name, public=public)
    session.add(library)
    await session.flush()

    session.add(
        Group(library_id=library.id, owner_id=owner_id, name=name, library_editing=library_editing)
    )
    session.add(GroupMember(library_id=library.id, user_id=owner_id, role="admin"))
    for user_id, role in (members or {}).items():
        session.add(GroupMember(library_id=library.id, user_id=user_id, role=role))

    await session.commit()
    return library


async def add_group_member(
    session: AsyncSession,
    *,
    library_id: int,
    user_id: int,
    role: str = "member",
) -> GroupMember:
    """Put an existing user into an existing group library."""
    member = GroupMember(library_id=library_id, user_id=user_id, role=role)
    session.add(member)
    await session.commit()
    return member


async def make_api_key(
    session: AsyncSession,
    *,
    key: str = "P9NiFoyLeZu2bZNvvuQPDWsd",
    user_id: int = 1,
    name: str = "Test key",
    library_read: bool = True,
    library_write: bool = True,
    notes_read: bool = True,
    files_read: bool = True,
    all_groups_read: bool = False,
    all_groups_write: bool = False,
) -> ApiKey:
    api_key = ApiKey(
        key=key,
        user_id=user_id,
        name=name,
        library_read=library_read,
        library_write=library_write,
        notes_read=notes_read,
        files_read=files_read,
        all_groups_read=all_groups_read,
        all_groups_write=all_groups_write,
    )
    session.add(api_key)
    await session.commit()
    return api_key


async def make_item(
    session: AsyncSession,
    library: Library,
    *,
    key: str | None = None,
    item_type: str = "book",
    version: int = 1,
    fields: dict[str, str] | None = None,
    creators: list[tuple[str, str, str]] | None = None,
    parent: Item | None = None,
    deleted: bool = False,
    in_publications: bool = False,
    registered: bool = True,
) -> Item:
    """Create an item with its fields, creators and derived sort keys.

    Args:
        creators: ``(creatorType, firstName, lastName)`` triples.
        registered: Whether an attachment's ``md5`` is also the file an upload
            registered for it, as it is for one a client synced. ``False``
            makes it a claim alone, as a client writing the field makes it.
    """
    from altero.keys import generate_key
    from altero.services.itemdata import (
        derive_sort_creator,
        derive_sort_date,
        derive_sort_title,
        sort_date_sql,
    )

    fields = fields or {}
    item = Item(
        library_id=library.id,
        key=key or generate_key(),
        version=version,
        item_type=item_type,
        parent_id=parent.id if parent else None,
        deleted=deleted,
        in_publications=in_publications,
        registered_md5=fields.get("md5") if registered and item_type == "attachment" else None,
    )
    item.fields = [ItemField(field=name, value=value) for name, value in fields.items()]
    item.creators = [
        ItemCreator(position=index, creator_type=type_, first_name=first, last_name=last)
        for index, (type_, first, last) in enumerate(creators or [])
    ]
    item.sort_title = derive_sort_title(item_type, fields)
    item.sort_creator = derive_sort_creator(item.creators)
    item.sort_date = derive_sort_date(item_type, fields)
    item.sort_date_sql = sort_date_sql(item.sort_date)

    session.add(item)
    await session.commit()
    await session.refresh(item)
    return item


async def make_collection(
    session: AsyncSession,
    library: Library,
    *,
    key: str | None = None,
    name: str = "Collection",
    version: int = 1,
    parent: Collection | None = None,
    items: list[Item] | None = None,
    deleted: bool = False,
) -> Collection:
    from altero.keys import generate_key

    collection = Collection(
        library_id=library.id,
        key=key or generate_key(),
        name=name,
        version=version,
        parent_id=parent.id if parent else None,
        deleted=deleted,
    )
    session.add(collection)
    await session.flush()

    for item in items or []:
        session.add(CollectionItem(collection_id=collection.id, item_id=item.id))

    await session.commit()
    await session.refresh(collection)
    return collection


async def get_collection_by_key(session: AsyncSession, library: Library, key: str) -> Collection:
    """Return a collection a test made through an endpoint rather than here."""
    from sqlalchemy import select

    collection = await session.scalar(
        select(Collection).where(Collection.library_id == library.id, Collection.key == key)
    )
    assert collection is not None, f"no collection {key}"
    return collection


async def get_item_by_key(session: AsyncSession, library: Library, key: str) -> Item:
    """Return an item a test made through an endpoint rather than here."""
    from sqlalchemy import select

    item = await session.scalar(select(Item).where(Item.library_id == library.id, Item.key == key))
    assert item is not None, f"no item {key}"
    return item


async def file_item(session: AsyncSession, collection: Collection, item: Item) -> None:
    """Put an existing item into an existing collection."""
    session.add(CollectionItem(collection_id=collection.id, item_id=item.id))
    await session.commit()


async def make_search(
    session: AsyncSession,
    library: Library,
    *,
    key: str | None = None,
    name: str = "Search",
    version: int = 1,
    conditions: list[tuple[str, str, str]] | None = None,
    deleted: bool = False,
) -> SavedSearch:
    from altero.keys import generate_key

    search = SavedSearch(
        library_id=library.id,
        key=key or generate_key(),
        name=name,
        version=version,
        deleted=deleted,
    )
    search.conditions = [
        SearchCondition(position=index, condition=condition, operator=operator, value=value)
        for index, (condition, operator, value) in enumerate(conditions or [])
    ]
    session.add(search)
    await session.commit()
    await session.refresh(search)
    return search


async def tag_item(
    session: AsyncSession,
    library: Library,
    item: Item,
    name: str,
    *,
    tag_type: int = 0,
    version: int = 1,
) -> Tag:
    """Attach a tag to an item, creating the tag if needed."""
    from sqlalchemy import select

    from altero.keys import generate_key

    tag = await session.scalar(
        select(Tag).where(Tag.library_id == library.id, Tag.name == name, Tag.type == tag_type)
    )
    if tag is None:
        tag = Tag(
            library_id=library.id,
            key=generate_key(),
            name=name,
            type=tag_type,
            version=version,
        )
        session.add(tag)
        await session.flush()

    session.add(ItemTag(item_id=item.id, tag_id=tag.id))
    await session.commit()
    return tag


async def index_fulltext(
    session: AsyncSession,
    library: Library,
    item: Item,
    content: str,
    *,
    version: int = 1,
) -> FullText:
    """Store the extracted text of an attachment, as an upload would."""
    stored = FullText(
        item_id=item.id,
        library_id=library.id,
        content=content,
        version=version,
    )
    session.add(stored)
    await session.commit()
    return stored
