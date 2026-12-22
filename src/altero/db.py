"""Database engine, session factory and ORM base class."""

import logging
import sqlite3
from collections.abc import AsyncIterator, Collection, Iterator, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BindParameter,
    ColumnElement,
    DateTime,
    Integer,
    bindparam,
    event,
    func,
    make_url,
    true,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql.elements import Grouping, SQLCoreOperations

from altero.errors import InvalidInputError
from altero.settings import Settings

logger = logging.getLogger("altero.db")


class Base(DeclarativeBase):
    """Declarative base shared by every ORM model."""


class Timestamped:
    """The three timestamps the dataserver keeps on every syncable object.

    ``date_added`` and ``date_modified`` are supplied by the client and round-trip
    through the API. ``server_date_modified`` is set by the server on every write
    and is what the ``serverDateModified`` sort orders by, so a client cannot
    reorder results by backdating its own timestamps.
    """

    date_added: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    date_modified: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    server_date_modified: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


#: The most values one statement takes from a list that grows with a library.
#: SQLite refuses a statement binding more than 32,766 values and asyncpg one
#: binding more than 32,767, so such a list is sent in pieces this size: well
#: below either, with room for whatever else the statement binds.
CHUNK = 10_000


def chunked[T](values: Sequence[T]) -> Iterator[Sequence[T]]:
    """Yield ``values`` in pieces of at most :data:`CHUNK`."""
    for start in range(0, len(values), CHUNK):
        yield values[start : start + CHUNK]


def id_list(ids: Collection[int]) -> BindParameter[Any]:
    """``ids`` for an ``IN`` that has to be one predicate, however many there are.

    Written into the statement as literals rather than bound, so no limit on
    bound values applies. Only for integers, which cannot carry anything but a
    number into the SQL text; a list of strings is sent in :func:`chunked`
    pieces instead.
    """
    return bindparam(None, sorted(ids), type_=Integer, expanding=True, literal_execute=True)


def hold(session: AsyncSession, *rows: object) -> None:
    """Keep ``rows`` in ``session``'s identity map for as long as the session lives.

    The identity map holds rows weakly, so one read while authenticating and
    then dropped -- the key, its owner -- is gone again by the time the route
    asks :meth:`AsyncSession.get` for it, and is read a second time. Held here,
    that ``get`` is answered without a statement.
    """
    session.info.setdefault("held", []).extend(rows)


#: SQLite's own ``lower()`` and ``LIKE`` fold ASCII letters only, unless SQLite
#: was built with ICU -- Debian's, and so the container image's, is not. This
#: function, registered on every SQLite connection, folds the way Python does.
UNICODE_LOWER = "altero_lower"


def _unicode_lower(value: object) -> object:
    return value.lower() if isinstance(value, str) else value


#: The longest ``LIKE`` or ``GLOB`` pattern SQLite takes, in bytes: a ceiling
#: compiled into it, which a connection may lower but not raise. PostgreSQL has
#: none, and neither has upstream's MySQL.
SQLITE_PATTERN_LIMIT = 50_000


def _literal_match(
    column: SQLCoreOperations[str], pattern: str, *, wildcards: str, fold: bool
) -> ColumnElement[bool]:
    """Match a pattern too long for SQLite's ``LIKE`` without one.

    Every pattern this server builds is a literal with a wildcard at either
    end, or neither, which ``instr`` and ``substr`` answer the same way. One
    with wildcards inside is refused rather than matched differently.
    """
    leading = pattern.startswith("%")
    trailing = len(pattern) > 1 and pattern.endswith("%")
    literal = pattern[int(leading) : len(pattern) - int(trailing)]
    if any(character in literal for character in wildcards):
        raise InvalidInputError("The search is too long")

    subject: Any = column
    if fold:
        subject = getattr(func, UNICODE_LOWER)(column)
        literal = literal.lower()
    if leading and trailing:
        return func.instr(subject, literal) > 0
    if trailing:
        return func.substr(subject, 1, len(literal)) == literal
    if leading:
        return func.substr(subject, -len(literal)) == literal
    return subject == literal


def all_of(clauses: Sequence[ColumnElement[bool]]) -> ColumnElement[bool]:
    """``AND`` the clauses, nested as a balanced tree rather than in a chain.

    SQLite refuses a statement nested a thousand deep, and a chain nests a
    level per clause; in halves it nests a level per doubling. Spelled as an
    operator because ``and_`` flattens nested conjunctions back into a chain,
    parentheses and all.
    """
    if not clauses:
        return true()
    if len(clauses) == 1:
        return clauses[0]
    middle = len(clauses) // 2
    left = Grouping(all_of(clauses[:middle]))
    return left.op("AND", is_comparison=True)(Grouping(all_of(clauses[middle:])))


def ilike(column: SQLCoreOperations[str], pattern: str, *, dialect: str) -> ColumnElement[bool]:
    """``column ILIKE pattern``, ignoring case in every alphabet on every backend.

    PostgreSQL's ``ILIKE`` already does, and is what its trigram indexes answer.
    On SQLite, a pattern in ASCII is a plain ``LIKE``, which ignores ASCII case
    by itself: 2.7 times faster than the ``lower(x) LIKE lower(y)`` SQLAlchemy
    writes for ``ilike``, with the same answer. A pattern with any other letter
    folds each row through :data:`UNICODE_LOWER` instead, at about twice the
    cost of the built-in ``lower()``.
    """
    if dialect != "sqlite":
        return column.ilike(pattern)
    if len(pattern.encode()) > SQLITE_PATTERN_LIMIT:
        return _literal_match(column, pattern, wildcards="%_", fold=True)
    if pattern.isascii():
        return column.like(pattern)
    return getattr(func, UNICODE_LOWER)(column).like(_unicode_lower(pattern))


#: What stands for itself in a ``GLOB`` pattern only inside brackets.
_GLOB_LITERALS = {"*": "[*]", "?": "[?]", "[": "[[]"}


def _glob(pattern: str) -> str:
    """Translate a ``LIKE`` pattern, backslash escapes and all, into ``GLOB``."""
    translated: list[str] = []
    characters = iter(pattern)
    for character in characters:
        if character == "\\":
            # A trailing backslash has nothing to escape and stands for itself.
            character = next(characters, "\\")
            translated.append(_GLOB_LITERALS.get(character, character))
        elif character == "%":
            translated.append("*")
        elif character == "_":
            translated.append("?")
        else:
            translated.append(_GLOB_LITERALS.get(character, character))
    return "".join(translated)


def like(column: SQLCoreOperations[str], pattern: str, *, dialect: str) -> ColumnElement[bool]:
    """``column LIKE pattern``, minding case on every backend.

    PostgreSQL's ``LIKE`` does, and takes a backslash as its escape. SQLite's
    ignores ASCII case -- every case, if SQLite was built with ICU -- and has
    no escape unless one is named, so there the pattern becomes a ``GLOB``,
    which never ignores case.
    """
    if dialect != "sqlite":
        return column.like(pattern)
    if len(pattern.encode()) > SQLITE_PATTERN_LIMIT:
        return _literal_match(column, pattern, wildcards="%_\\", fold=False)
    return column.op("GLOB", is_comparison=True)(_glob(pattern))


#: How long a connection waits for another's write lock before giving up. A
#: write that gives up answers 503 with ``Retry-After``, which the desktop
#: client retries -- see :mod:`altero.api.errors`.
BUSY_TIMEOUT_MS = 5000

#: Reading the database through a memory mapping rather than through SQLite's
#: own reads into a 2 MB cache: the mapping is shared through the OS page cache,
#: so it costs no memory per connection. Collections and tag listings of a
#: 35,000-item library answered in 60 and 280 ms instead of 85 and 365.
#:
#: Measured and left out: a 16 MB cache per connection gained nothing beside
#: the mapping, and ``temp_store=MEMORY`` made a deep page 30% faster but every
#: tag listing 7-12% slower. ``synchronous`` is deliberately left alone -- see
#: ``services/writes.py``.
MEMORY_PRAGMAS = ("mmap_size=268435456",)

#: Rows each index is sampled for when SQLite gathers statistics. SQLite's own
#: recommendation for a statistics pass that has to stay cheap.
ANALYSIS_LIMIT = 400

#: Analyse every table whose statistics are missing or out of date -- not only
#: those this connection has queried, which on a pooled connection would often
#: be none. The mask SQLite recommends running when a connection opens.
OPTIMIZE = "PRAGMA optimize=0x10002"


def _without_nul(value: Any) -> Any:
    """Return ``value`` with every NUL character removed from the text in it."""
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, tuple):
        return tuple(_without_nul(entry) for entry in value)
    if isinstance(value, list):
        return [_without_nul(entry) for entry in value]
    if isinstance(value, dict):
        return {name: _without_nul(entry) for name, entry in value.items()}
    return value


def _configure_postgresql(engine: AsyncEngine) -> None:
    """Remove NUL characters from text before PostgreSQL is asked to take it.

    PostgreSQL cannot store a NUL in text and refuses the whole statement
    (``invalid byte sequence for encoding "UTF8": 0x00``), which failed every
    object in a batch with a 500 and left the desktop sending the same batch on
    each sync. A request body has lost its NULs already, as on zotero.org (see
    :mod:`altero.api.jsonbody`), but not everything written comes from one.
    Removing it from every bound parameter covers what is written and what is
    searched for alike -- a restored archive, a file name from an upload
    form, a tag in a query string -- and on the one backend that needs it.
    """
    if engine.dialect.name != "postgresql":
        return

    @event.listens_for(engine.sync_engine, "before_cursor_execute", retval=True)
    def _strip(
        connection: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> tuple[str, Any]:
        return statement, _without_nul(parameters)


def _configure_sqlite(engine: AsyncEngine) -> None:
    """Apply the settings SQLite needs to behave under concurrent writes.

    Four things are wrong with SQLite's defaults here:

    - Foreign keys are not enforced, so a dangling reference is stored silently
      and only surfaces on a backend that does check.
    - The rollback journal blocks readers while a write is in progress. WAL lets
      them run alongside it.
    - The planner has no statistics until somebody runs ``ANALYZE``, and guesses
      badly without them: a tag listing on a library of 30k items took 25 s. A
      connection gathers them when it opens, and :meth:`Database.optimize`
      keeps them current as the library grows.
    - Case is folded in ASCII only, so a search for ``über`` misses ``Über``.
      :func:`ilike` matches through :data:`UNICODE_LOWER` instead.

    What is deliberately not done here is beginning every transaction with
    ``BEGIN IMMEDIATE``. It would close the remaining hole — a transaction that
    reads and then writes can fail outright when it upgrades its lock, which
    ``busy_timeout`` does not cover — but it takes the write lock for read-only
    transactions too, so a single long read blocks every writer. That is a worse
    trade than the hole it fills. The writes to a library close it themselves:
    ``services.writes.lock_library`` writes before it reads, taking the lock at
    the start of the request rather than partway through. A deployment serving
    more than one client at a time should still use PostgreSQL, where the row
    lock in the write path does the job properly.
    """
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragmas(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        connection.create_function(UNICODE_LOWER, 1, _unicode_lower, deterministic=True)
        cursor.execute("PRAGMA foreign_keys=ON")
        # An in-memory database has no journal to switch.
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        for pragma in MEMORY_PRAGMAS:
            cursor.execute(f"PRAGMA {pragma}")
        # Analysed from a sample of each index, so a large database pays a
        # bounded cost, and only where statistics are missing or a table has
        # grown or shrunk enough to make them misleading -- usually nothing.
        cursor.execute(f"PRAGMA analysis_limit={ANALYSIS_LIMIT}")
        # Statistics are written, so this can find another write holding the
        # database. It does not wait for that one: whoever asked for the
        # connection would wait too, a plain read included. A connection
        # without them still works; the next one, or the periodic run, catches
        # up.
        cursor.execute("PRAGMA busy_timeout=0")
        try:
            cursor.execute(OPTIMIZE)
        except sqlite3.OperationalError as error:
            logger.info("SQLite's planner statistics were not refreshed: %s", error)
        finally:
            cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cursor.close()


def _pool_options(settings: Settings) -> dict[str, Any]:
    """Return the connection pool's configuration for ``settings``.

    The size applies to any database held in a file or on a server. An
    in-memory SQLite database has a pool of exactly one connection, which takes
    no size.

    Connections are not pinged before use. A ping is a round trip on every
    request -- 1.1 to 1.5 ms of an 11.5 ms one against a local PostgreSQL --
    and what it would spare after a server restart is small: the first request
    to find its connection gone fails, and SQLAlchemy then discards every
    connection the pool held from before, so the rest reconnect.
    """
    url = make_url(settings.database_url)
    if url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
        return {}
    return {
        "pool_size": settings.database_pool_size,
        "max_overflow": settings.database_max_overflow,
    }


def _connect_args(settings: Settings) -> dict[str, Any]:
    """Run every PostgreSQL session in UTC, whatever the server's default.

    Times are stored naive and meant as UTC, and Python compares them with UTC.
    A column filled by ``now()`` -- when group activity happened, when an upload
    was authorized -- takes the session's zone, so on a server configured for
    the host's zone the quiet period and the upload sweep were off by the
    offset. SQLite's ``CURRENT_TIMESTAMP`` is UTC already.
    """
    if make_url(settings.database_url).get_driver_name() == "asyncpg":
        return {"connect_args": {"server_settings": {"timezone": "UTC"}}}
    return {}


class Database:
    """Owns the async engine and hands out sessions."""

    def __init__(self, settings: Settings) -> None:
        self.engine: AsyncEngine = create_async_engine(
            settings.database_url,
            echo=settings.debug,
            **_pool_options(settings),
            **_connect_args(settings),
        )
        _configure_sqlite(self.engine)
        _configure_postgresql(self.engine)
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
        )

    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session, rolling back if the caller raises."""
        async with self.session_factory() as session:
            yield session

    async def optimize(self) -> int:
        """Refresh SQLite's planner statistics where a table has outgrown them.

        Run on a timer, because a pooled connection gathers statistics once
        when it opens and may then live as long as the process. Nothing for
        any other backend: PostgreSQL's autovacuum does this already.

        Returns zero, for :class:`~altero.services.groupsweeper.Sweeper`.
        """
        if self.engine.dialect.name == "sqlite":
            async with self.engine.connect() as connection:
                await connection.exec_driver_sql(OPTIMIZE)
        return 0

    async def create_all(self) -> None:
        """Create every table. Intended for tests; production uses Alembic."""
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def dispose(self) -> None:
        await self.engine.dispose()
