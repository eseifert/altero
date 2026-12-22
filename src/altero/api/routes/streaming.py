"""The streaming API.

A WebSocket that says which library changed and to what version, so a client
can sync on being told rather than on a timer. It carries no library data: what
a subscriber gets is a topic and a number, and it fetches through the ordinary
v3 endpoints with the credential it already holds.

Two ways in, both documented:

- **Single key.** The handshake carries ``Zotero-API-Key``. The connection is
  subscribed to everything that key can reach, and the ``connected`` event
  lists it.
- **Several keys.** The connection starts bare and the client sends
  ``createSubscriptions``. This is the one the Zotero client uses: it sends one
  subscription naming its key and no topics, which means "everything this key
  can reach, and keep it up to date".

The address is not derived from ``api.url``. The client compiles in
``wss://stream.zotero.org`` and only ``extensions.zotero.streaming.url``
overrides it, so a deployment has to set that preference explicitly -- see
``docs/clients.md``. Until it is set, the client opens a socket to zotero.org
and hands it an API key, which is why ``clients.md`` says to turn streaming off
rather than leave it pointing there.
"""

import asyncio
import logging
import random
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import esjson as json
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocket, WebSocketDisconnect

from altero.api.deps import API_KEY_HEADER
from altero.errors import ForbiddenError, NotFoundError
from altero.models import LibraryType
from altero.services import auth, groups, login
from altero.services.streaming import (
    LOGIN_TOPIC_PREFIX,
    RETRY_MILLISECONDS,
    AccessChanged,
    Event,
    LoginResolved,
    TopicUpdated,
    broker,
    topic_for,
)

logger = logging.getLogger("altero.streaming")

router = APIRouter(tags=["streaming"])

#: Path the socket is served at. Upstream's is the root of a host of its own;
#: altero has one application, so it gets a path under it.
STREAM_PATH = "/stream"

#: The longest message read. Anybody may open this socket, and a message takes
#: many times its size once parsed; one naming every subscription allowed, each
#: with a key, is under half of this.
MAX_MESSAGE = 256 * 1024

#: Close codes, as the documentation lists them. 4409 ("no such subscription")
#: is documented and deliberately never sent -- see `Connection.delete`.
INVALID_KEY = 4403
TOO_MANY_SUBSCRIPTIONS = 4413

#: Topics that are nobody's library. The client subscribes to the first two
#: whenever it is set to update translators and styles automatically; refusing
#: them put an error in its log on every connection. Nothing is published to
#: them, because its own repository timer is what fetches those.
BLOCKLIST_TOPIC = "plugin-blocklist"
PUBLIC_TOPICS = frozenset({"styles", "translators", BLOCKLIST_TOPIC})

#: How often a connection watching :data:`BLOCKLIST_TOPIC` is told to fetch
#: zotero.org's list of blocked plugins again. Zotero 11 reads it on starting
#: and every six hours, except while connected here: then it waits to be told.
#: This server does not learn when the list changes, so it says so as often as
#: the client would have asked.
BLOCKLIST_SECONDS = 6 * 60 * 60.0

#: The longest the client is asked to wait before fetching it, in milliseconds.
#: Clients that all reconnected after a restart would otherwise ask at once.
BLOCKLIST_SPREAD = 10 * 60 * 1000

#: Sent for a message that is not JSON, or names no action this server has.
#: The documentation does not give a code for it; 4400 continues the series and
#: is recorded as altero's own in docs/compatibility.md.
INVALID_MESSAGE = 4400

#: Most subscriptions one connection may hold. Upstream has a limit and does
#: not publish the number; this one is far above what a client needs -- the
#: Zotero client holds exactly one -- and low enough to bound the work a single
#: socket can ask for.
MAX_SUBSCRIPTIONS = 50

#: How long a subscription's credential is believed before it is looked up
#: again. A key revoked or an account suspended stops reaching the socket
#: within this and :data:`SHARED_SECONDS`, whether or not anything announced it.
RECHECK_SECONDS = 60.0

#: How long one look at what a credential may read answers for every
#: connection that rechecks it. Each connection rechecks on its own clock, and
#: two thousand without a key on one public group each opened a session to
#: list the public libraries, which held up unrelated requests for seconds.
SHARED_SECONDS = 5.0

#: Sent to a connection over the server's limits. The client reconnects after
#: it with its usual backoff, where any other 44xx code makes it give up.
TOO_MANY_CONNECTIONS = 4429


@dataclass(slots=True)
class Subscription:
    """What one connection is watching, for one credential.

    ``automatic`` is the mode the Zotero client uses: it named no topics, so
    the set follows what the key can reach and the connection reports what it
    gains and loses.
    """

    api_key: str | None
    topics: set[str] = field(default_factory=set)
    automatic: bool = False
    #: Whose key it is, as it was when the subscription was made: ``None`` for
    #: a subscription with no key. Read to pass over a change to somebody
    #: else's access without authenticating anything.
    user_id: int | None = None
    #: When the credential was last found good, on the event loop's clock.
    checked: float = field(default_factory=lambda: asyncio.get_running_loop().time())

    def rendered(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"topics": sorted(self.topics)}
        if self.api_key is not None:
            payload = {"apiKey": self.api_key, **payload}
        return payload


async def _may_watch(session: AsyncSession, topic: str, allowed: set[str]) -> bool:
    """Say whether this connection may subscribe to ``topic``.

    Three kinds, and only the first is a library. The Zotero client names the
    other two on every connection and logged an error for each one until they
    were accepted here.
    """
    if topic in allowed or topic in PUBLIC_TOPICS:
        return True

    if topic.startswith(LOGIN_TOPIC_PREFIX):
        # The token is the credential: it is what `GET /keys/sessions/<token>`
        # is authenticated by, so knowing it is what watching it takes. One
        # that names no session is refused rather than accepted and silent,
        # which would leave a client waiting on an event that cannot come.
        try:
            await login.get_session(session, topic.removeprefix(LOGIN_TOPIC_PREFIX))
        except NotFoundError:
            return False
        return True

    return False


async def _readable_topics(session: AsyncSession, api_key: auth.Credential | None) -> set[str]:
    """Return every topic ``api_key`` may read.

    An anonymous connection can still watch a public library, which is the only
    thing it could read through the API either.
    """
    topics: set[str] = set()

    if api_key is None:
        for library in await groups.list_public_libraries(session):
            topics.add(topic_for(library))
        return topics

    personal = await auth.get_library(session, LibraryType.USER, api_key.user_id)
    if (await auth.get_access(session, personal, api_key)).read:
        topics.add(topic_for(personal))

    for library, _, _ in await groups.list_groups_for_user(session, api_key.user_id):
        if (await auth.get_access(session, library, api_key)).read:
            topics.add(topic_for(library))

    return topics


class Streams:
    """What the open sockets share: how many there are, and what each credential may read."""

    def __init__(self, max_connections: int, max_per_address: int) -> None:
        #: Zero for either is no limit.
        self.max_connections = max_connections
        self.max_per_address = max_per_address
        self._open: Counter[str] = Counter()
        self._readable: dict[str | None, tuple[float, asyncio.Task[frozenset[str] | None]]] = {}

    @contextmanager
    def admit(self, address: str) -> Generator[bool]:
        """Count a connection from ``address`` while it is held; yield whether it fits."""
        if (self.max_connections and self._open.total() >= self.max_connections) or (
            self.max_per_address and self._open[address] >= self.max_per_address
        ):
            yield False
            return
        self._open[address] += 1
        try:
            yield True
        finally:
            self._open[address] -= 1
            if not self._open[address]:
                del self._open[address]

    async def readable(
        self, open_session: Callable[[], Any], api_key: str | None
    ) -> frozenset[str] | None:
        """Return the topics ``api_key`` may read, or ``None`` if it no longer authenticates.

        One lookup serves every caller within :data:`SHARED_SECONDS`, including
        those arriving while it runs. It is a task of its own, so a connection
        that closes while waiting does not cancel it for the others.
        """
        now = asyncio.get_running_loop().time()
        held = self._readable.get(api_key)
        if held is None or now - held[0] >= SHARED_SECONDS or _failed(held[1]):
            expired = [key for key, (at, _) in self._readable.items() if now - at >= SHARED_SECONDS]
            for stale in expired:
                del self._readable[stale]
            held = (now, asyncio.create_task(_look_up(open_session, api_key)))
            self._readable[api_key] = held
        return await asyncio.shield(held[1])


def _failed(task: asyncio.Task[Any]) -> bool:
    return task.done() and (task.cancelled() or task.exception() is not None)


async def _look_up(open_session: Callable[[], Any], api_key: str | None) -> frozenset[str] | None:
    async with open_session() as session:
        credential = None
        if api_key is not None:
            try:
                credential = await auth.authenticate(session, api_key)
            except ForbiddenError:
                return None
            if credential is None:
                return None
        return frozenset(await _readable_topics(session, credential))


class Connection:
    """One open socket and the subscriptions it holds."""

    def __init__(self, websocket: WebSocket) -> None:
        self.websocket = websocket
        #: Keyed by API key, with ``None`` for the anonymous subscription.
        self.subscriptions: dict[str | None, Subscription] = {}

    def _session(self) -> Any:
        return self.websocket.app.state.database.session_factory()

    async def send(self, payload: dict[str, Any]) -> None:
        await self.websocket.send_text(json.dumps(payload))

    def watching(self, topic: str) -> bool:
        return any(topic in entry.topics for entry in self.subscriptions.values())

    # -- the client's half ------------------------------------------------

    async def handle(self, message: str) -> None:
        """Act on one message from the client."""
        if len(message) > MAX_MESSAGE:
            await self.close(INVALID_MESSAGE, "Message too long")
            return

        try:
            payload = json.loads(message)
        except json.JSONDecodeError, RecursionError:
            await self.close(INVALID_MESSAGE, "Invalid message")
            return

        if not isinstance(payload, dict):
            await self.close(INVALID_MESSAGE, "Invalid message")
            return

        action = payload.get("action")
        if action == "createSubscriptions":
            await self.create(payload.get("subscriptions") or [])
        elif action == "deleteSubscriptions":
            await self.delete(payload.get("subscriptions") or [])
        else:
            await self.close(INVALID_MESSAGE, f"Invalid action '{action}'")

    async def create(self, requested: list[Any]) -> None:
        """Add subscriptions and report what was added and what was refused."""
        # Counted before anything is looked up. Each entry costs a credential
        # lookup and each topic a check, and anybody may open this socket: one
        # message of twenty thousand keys was fifteen seconds of the database.
        if not isinstance(requested, list):
            await self.close(INVALID_MESSAGE, "Invalid message")
            return
        topics = sum(
            len(entry["topics"])
            for entry in requested
            if isinstance(entry, dict) and isinstance(entry.get("topics"), list)
        )
        if len(requested) > MAX_SUBSCRIPTIONS or topics > MAX_SUBSCRIPTIONS:
            await self.close(TOO_MANY_SUBSCRIPTIONS, "Too many subscriptions")
            return

        errors: list[dict[str, Any]] = []

        async with self._session() as session:
            for entry in requested:
                if not isinstance(entry, dict):
                    errors.append({"error": "Invalid subscription"})
                    continue
                await self._create_one(session, entry, errors)

        await self.send(
            {
                "event": "subscriptionsCreated",
                "subscriptions": [entry.rendered() for entry in self.subscriptions.values()],
                "errors": errors,
            }
        )

    async def _create_one(
        self, session: AsyncSession, entry: dict[str, Any], errors: list[dict[str, Any]]
    ) -> None:
        key_value = entry.get("apiKey")
        api_key: auth.Credential | None = None

        if key_value is not None:
            try:
                api_key = await auth.authenticate(session, str(key_value))
            except ForbiddenError:
                errors.append({"apiKey": key_value, "error": "Invalid API key"})
                return

        asked = entry.get("topics")
        if asked is not None and not isinstance(asked, list):
            errors.append({"error": "Invalid subscription"})
            return
        allowed = await _readable_topics(session, api_key)

        if asked is None:
            topics, automatic = allowed, True
        else:
            topics, automatic = set(), False
            for topic in asked:
                if await _may_watch(session, str(topic), allowed):
                    topics.add(str(topic))
                else:
                    errors.append(
                        {
                            **({"apiKey": key_value} if key_value is not None else {}),
                            "topic": topic,
                            "error": "Topic is not valid for provided API key",
                        }
                    )

        if not topics and asked is not None:
            return

        existing = self.subscriptions.get(key_value)
        if existing is None:
            existing = Subscription(
                api_key=key_value, user_id=api_key.user_id if api_key is not None else None
            )
            self.subscriptions[key_value] = existing
        existing.topics |= topics
        existing.automatic = existing.automatic or automatic

        if sum(len(entry.topics) for entry in self.subscriptions.values()) > MAX_SUBSCRIPTIONS:
            await self.close(TOO_MANY_SUBSCRIPTIONS, "Too many subscriptions")

    async def delete(self, requested: list[Any]) -> None:
        """Drop subscriptions and report which ones went.

        Naming one that is not held is ignored rather than answered with 4409.
        The client's own login flow produces exactly that: it asks to watch
        ``login-session:<token>``, and unsubscribes when the login is over
        whether the subscription was granted or not. Closing the socket there
        is worse than useless -- the client reads a close code of its own
        making as its bug, logs "Not reconnecting to WebSocket due to client
        error", and stops trying.
        """
        removed: list[dict[str, Any]] = []

        for entry in requested:
            if not isinstance(entry, dict):
                await self.close(INVALID_MESSAGE, "Invalid subscription")
                return

            key_value = entry.get("apiKey")
            held = self.subscriptions.get(key_value)
            if held is None:
                continue

            topic = entry.get("topic")
            if topic is None:
                removed.append(held.rendered())
                del self.subscriptions[key_value]
                continue
            if topic not in held.topics:
                continue
            held.topics.discard(str(topic))
            removed.append(Subscription(api_key=key_value, topics={str(topic)}).rendered())
            # A subscription that named topics and has none left is gone; one
            # that tracks a key automatically stays, because access can return.
            if not held.topics and not held.automatic:
                del self.subscriptions[key_value]

        # `streamer.js` walks `data.subscriptions` to take them out of its own
        # set, and throws on an event that has not got them.
        await self.send({"event": "subscriptionsDeleted", "subscriptions": removed})

    # -- the broker's half ------------------------------------------------

    async def deliver(self, message: Event) -> None:
        if isinstance(message, LoginResolved):
            # Only to the connection that named the token, which is the one
            # waiting to be linked.
            if self.watching(message.topic):
                await self.send({"event": message.event, "topic": message.topic, **message.payload})
            return

        if isinstance(message, TopicUpdated):
            await self._recheck(message.topic)
            if self.watching(message.topic):
                await self.send(
                    {
                        "event": "topicUpdated",
                        "topic": message.topic,
                        "version": message.version,
                    }
                )
            return

        await self._resync(message)

    async def _recheck(self, topic: str) -> None:
        """Drop what may no longer hear of ``topic``.

        A key deleted, a token revoked or an account suspended used to go on
        hearing of every change to the libraries it had subscribed to, for as
        long as the socket stayed open; so did a member removed from a group,
        and a connection without a key watching a group made private. Asked of
        a subscription at most once a minute, so a busy library does not cost
        a lookup per event, and looked up once for all the connections asking
        about the same credential.
        """
        now = asyncio.get_running_loop().time()
        due = [
            entry
            for entry in self.subscriptions.values()
            if topic in entry.topics and now - entry.checked >= RECHECK_SECONDS
        ]
        streams: Streams = self.websocket.app.state.streams
        for entry in due:
            readable = await streams.readable(self._session, entry.api_key)
            if readable is None:
                await self._withdraw(entry)
                continue
            if topic not in readable:
                entry.topics.discard(topic)
                await self._announce("topicRemoved", entry, topic)
            entry.checked = now

    async def _still_valid(self, session: AsyncSession, entry: Subscription) -> bool:
        try:
            credential = await auth.authenticate(session, entry.api_key)
        except ForbiddenError:
            return False
        return credential is not None

    async def _withdraw(self, entry: Subscription) -> None:
        """Remove a subscription whose credential is gone, saying so per topic."""
        for topic in sorted(entry.topics):
            await self._announce("topicRemoved", entry, topic)
        self.subscriptions.pop(entry.api_key, None)

    async def _resync(self, message: AccessChanged) -> None:
        """Re-resolve the subscriptions the change concerns and report what moved.

        An automatic one, which named no topics, follows what its credential
        can reach both ways. One that listed its topics chose them, and adding
        one it did not ask for would be this server deciding what it watches:
        it only loses those it may no longer read.
        """
        # Every connection hears every change, so the ones that cannot concern
        # it are passed over before anything is opened or authenticated: a
        # change for one account used to cost every connection a session.
        concerned = [
            entry
            for entry in self.subscriptions.values()
            if entry.user_id == message.user_id or (entry.automatic and entry.user_id is None)
        ]
        if not concerned:
            return

        async with self._session() as session:
            for entry in concerned:
                if entry.api_key is not None and not await self._still_valid(session, entry):
                    # Revoked or suspended, which is what most often announces
                    # a change: what it could see is no longer its to see.
                    await self._withdraw(entry)
                    continue
                api_key = (
                    await auth.authenticate(session, entry.api_key)
                    if entry.api_key is not None
                    else None
                )
                if api_key is not None and api_key.user_id != message.user_id:
                    continue

                current = await _readable_topics(session, api_key)
                if entry.automatic:
                    for topic in sorted(current - entry.topics):
                        await self._announce("topicAdded", entry, topic)
                for topic in sorted(entry.topics - current):
                    await self._announce("topicRemoved", entry, topic)
                entry.topics = current if entry.automatic else entry.topics & current

    async def _announce(self, event: str, entry: Subscription, topic: str) -> None:
        payload: dict[str, Any] = {"event": event, "topic": topic}
        if entry.api_key is not None:
            payload = {"event": event, "apiKey": entry.api_key, "topic": topic}
        await self.send(payload)

    async def close(self, code: int, reason: str) -> None:
        await self.websocket.close(code=code, reason=reason)
        raise WebSocketDisconnect(code=code, reason=reason)


@router.websocket(STREAM_PATH)
async def stream(websocket: WebSocket) -> None:
    """Serve one streaming connection, if the server has room for it."""
    # The address the rate limiter counts, which is the proxy's own unless
    # `forwarded_allow_ips` names it.
    address = websocket.client.host if websocket.client else "unknown"
    with websocket.app.state.streams.admit(address) as admitted:
        await websocket.accept()
        if not admitted:
            await websocket.close(code=TOO_MANY_CONNECTIONS, reason="Too many connections")
            return
        await _serve(websocket)


async def _serve(websocket: WebSocket) -> None:
    connection = Connection(websocket)

    credential = websocket.headers.get(API_KEY_HEADER)
    greeting: dict[str, Any] = {"event": "connected", "retry": RETRY_MILLISECONDS}

    if credential:
        async with websocket.app.state.database.session_factory() as session:
            try:
                api_key = await auth.authenticate(session, credential)
            except ForbiddenError:
                # The documented code for a key the server does not know. Sent
                # before anything else, so a misconfigured client learns why
                # rather than seeing a socket that closes for no stated reason.
                await websocket.close(code=INVALID_KEY, reason="Invalid API key")
                return

            topics = await _readable_topics(session, api_key)

        connection.subscriptions[credential] = Subscription(
            api_key=credential,
            topics=topics,
            automatic=True,
            user_id=api_key.user_id if api_key is not None else None,
        )
        # In single-key mode the topics belong to the connection rather than to
        # a named subscription, so they are listed on the greeting itself.
        greeting["topics"] = sorted(topics)

    await connection.send(greeting)

    # Two halves that both block: one on the socket, one on the broker. The
    # first to finish ends the connection, which is what makes a client hanging
    # up stop the writer rather than leave it waiting on a queue for ever.
    with broker.attach() as queue:
        reader = asyncio.create_task(_read(connection))
        writer = asyncio.create_task(_write(connection, queue))
        reminder = asyncio.create_task(_remind(connection))
        done, pending = await asyncio.wait(
            {reader, writer, reminder}, return_when=asyncio.FIRST_COMPLETED
        )

        for task in pending:
            task.cancel()
        for task in done:
            try:
                task.result()
            except WebSocketDisconnect, asyncio.CancelledError:
                # The ordinary end of a connection: the client hung up, or
                # this server closed on it and raised to unwind.
                pass
            except Exception:  # pragma: no cover - defensive
                logger.exception("Streaming connection failed")


async def _read(connection: Connection) -> None:
    """Act on the client's messages until it goes away."""
    while True:
        await connection.handle(await connection.websocket.receive_text())


async def _remind(connection: Connection) -> None:
    """Say every so often that the list of blocked plugins may have changed."""
    while True:
        await asyncio.sleep(BLOCKLIST_SECONDS)
        if connection.watching(BLOCKLIST_TOPIC):
            delay = random.randrange(BLOCKLIST_SPREAD)
            await connection.send(
                {"event": "topicUpdated", "topic": BLOCKLIST_TOPIC, "delay": delay}
            )


async def _write(connection: Connection, queue: asyncio.Queue[Event]) -> None:
    """Forward what the broker publishes, filtered by what this socket holds."""
    while True:
        await connection.deliver(await queue.get())
