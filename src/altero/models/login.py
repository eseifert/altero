"""Login sessions.

The desktop client obtains its API key by starting a session, sending the user
to a page to authenticate, then polling until the session completes. Upstream
authenticates that page against zotero.org; here it is approved from the
command line instead.

Not to be confused with :class:`~altero.models.webauth.WebSession`, which is a
person's browser session in the web interface. This one exists to hand an API
key to a desktop client, and the two do not currently meet: signing in to the
interface does not approve a pending client login.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from altero.db import Base


class LoginSession(Base):
    """A pending, completed or cancelled login."""

    __tablename__ = "login_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: One of pending, completed or cancelled, as the client's poll expects.
    status: Mapped[str] = mapped_column(String(16), default="pending")
    #: The user id the client already knows, when it is re-authenticating.
    requested_user_id: Mapped[int | None] = mapped_column()
    #: Set once approved: the key handed to the client. Revoking that key --
    #: which is what unlinking the client does -- clears this rather than being
    #: refused, and :func:`~altero.services.login.render` then reports the
    #: spent session as cancelled.
    api_key_id: Mapped[int | None] = mapped_column(
        ForeignKey("api_keys.id", ondelete="SET NULL"), index=True
    )
    created: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    #: Where the request to sign in came from, and what it called itself, for
    #: the page that approves it: anybody can start one and send its link to
    #: somebody else. Kept no longer than the session, which is swept once it
    #: has expired.
    address: Mapped[str] = mapped_column(String(45), default="", server_default="")
    user_agent: Mapped[str] = mapped_column(String(255), default="", server_default="")
