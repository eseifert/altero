"""Delivery of the few messages altero sends.

There are two senders and the choice between them is a deployment fact, not a
behaviour: with a relay configured a message goes out over SMTP, and without
one it is written to the log. A self-hosted instance frequently has no relay,
and the owner of a fresh container still has to be able to finish registering,
so the log is a delivery channel here rather than an error path.
"""

import logging
import smtplib
import ssl
from typing import Any

import pytest

from altero.services import mail
from altero.settings import Settings


def message() -> mail.Message:
    return mail.Message(
        to="ada@example.org",
        subject="Confirm your address",
        body="Follow this link: https://altero.example/app/verify?token=abc",
    )


class TestChoosingASender:
    def test_no_relay_configured_gives_the_logging_sender(self) -> None:
        assert isinstance(mail.build_mailer(Settings()), mail.LoggingMailer)

    def test_a_configured_relay_gives_the_smtp_sender(self) -> None:
        settings = Settings(smtp_url="smtp://mail.example.org:587")

        assert isinstance(mail.build_mailer(settings), mail.SmtpMailer)


class TestTheLoggingSender:
    async def test_it_writes_the_whole_body_including_the_link(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The link is the point: it is how someone finishes registering."""
        with caplog.at_level(logging.WARNING, logger="altero.mail"):
            await mail.LoggingMailer().send(message())

        assert "ada@example.org" in caplog.text
        assert "https://altero.example/app/verify?token=abc" in caplog.text

    async def test_it_says_why_it_is_logging_rather_than_sending(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Otherwise this reads like a leak rather than a fallback."""
        with caplog.at_level(logging.WARNING, logger="altero.mail"):
            await mail.LoggingMailer().send(message())

        assert "smtp" in caplog.text.lower()

    async def test_it_reports_having_delivered_nothing(self) -> None:
        """The caller records whether a notification actually went anywhere."""
        assert await mail.LoggingMailer().send(message()) is False


class TestTheSmtpSender:
    def test_it_reads_host_port_and_credentials_from_the_url(self) -> None:
        sender = mail.SmtpMailer(
            mail.SmtpConfig.from_url("smtps://ada:secret@mail.example.org:465"),
            sender="altero@example.org",
        )

        assert sender.config.host == "mail.example.org"
        assert sender.config.port == 465
        assert sender.config.username == "ada"
        assert sender.config.password == "secret"
        assert sender.config.implicit_tls is True

    def test_plain_smtp_defaults_to_the_submission_port(self) -> None:
        config = mail.SmtpConfig.from_url("smtp://mail.example.org")

        assert config.port == 587
        assert config.implicit_tls is False

    def test_a_url_without_credentials_is_fine(self) -> None:
        config = mail.SmtpConfig.from_url("smtp://mail.example.org:25")

        assert config.username is None
        assert config.password is None

    def test_an_unusable_url_is_refused_at_construction(self) -> None:
        """Configuration is checked when it is read, not on the first send."""
        with pytest.raises(ValueError, match="smtp"):
            mail.SmtpConfig.from_url("https://mail.example.org")

    def test_a_url_with_no_host_is_refused(self) -> None:
        with pytest.raises(ValueError, match="host"):
            mail.SmtpConfig.from_url("smtp://")

    async def test_a_failure_to_send_is_reported_not_raised(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dead relay must not turn changing a password into a 500.

        The account change has already happened; the notification about it is
        the less important half, and losing it is not a reason to fail the
        request that caused it.
        """
        sender = mail.SmtpMailer(
            mail.SmtpConfig.from_url("smtp://mail.example.org"), sender="altero@example.org"
        )

        def explode(_: mail.Message) -> None:
            raise OSError("Connection refused")

        monkeypatch.setattr(sender, "_deliver", explode)

        with caplog.at_level(logging.ERROR, logger="altero.mail"):
            delivered = await sender.send(message())

        assert delivered is False
        assert "Connection refused" in caplog.text

    def test_the_message_carries_a_from_address_and_a_subject(self) -> None:
        sender = mail.SmtpMailer(
            mail.SmtpConfig.from_url("smtp://mail.example.org"), sender="altero@example.org"
        )

        built = sender.build(message())

        assert built["From"] == "altero@example.org"
        assert built["To"] == "ada@example.org"
        assert built["Subject"] == "Confirm your address"
        assert "https://altero.example/app/verify?token=abc" in built.get_content()

    def test_a_subject_with_a_newline_cannot_inject_a_header(self) -> None:
        """A display name reaches this; a bare join would let it forge headers."""
        sender = mail.SmtpMailer(
            mail.SmtpConfig.from_url("smtp://mail.example.org"), sender="altero@example.org"
        )
        nasty = mail.Message(
            to="ada@example.org",
            subject="Hello\r\nBcc: everyone@example.org",
            body="text",
        )

        built = sender.build(nasty)

        assert built["Bcc"] is None
        assert "\r\n" not in str(built["Subject"])


class FakeRelay:
    """Records what the sender asks of smtplib, without a network."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.contexts: list[ssl.SSLContext | None] = [kwargs.get("context")]
        self.envelopes: list[Any] = []
        RELAYS.append(self)

    def __enter__(self) -> FakeRelay:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def starttls(self, context: ssl.SSLContext | None = None) -> None:
        self.contexts.append(context)

    def send_message(self, _: object, from_addr: Any = None, to_addrs: Any = None) -> None:
        self.envelopes.append(to_addrs)


RELAYS: list[FakeRelay] = []


class TestTheRelayIsAuthenticated:
    """Encryption to an unverified peer hands account links to whoever answers.

    smtplib on its own verifies neither the certificate chain nor the host
    name, for STARTTLS and implicit TLS alike.
    """

    @pytest.fixture(autouse=True)
    def fake_relay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        RELAYS.clear()
        monkeypatch.setattr(smtplib, "SMTP", FakeRelay)
        monkeypatch.setattr(smtplib, "SMTP_SSL", FakeRelay)

    @pytest.mark.parametrize("url", ["smtp://mail.example.org", "smtps://mail.example.org"])
    def test_the_tls_context_checks_certificate_and_host_name(self, url: str) -> None:
        sender = mail.SmtpMailer(mail.SmtpConfig.from_url(url), sender="altero@example.org")

        sender._deliver(message())

        [context] = [context for context in RELAYS[0].contexts if context is not None]
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_the_envelope_names_only_the_one_recipient(self) -> None:
        """The address check allows a comma, and smtplib read the recipients
        from the To header, where a comma separates two of them."""
        sender = mail.SmtpMailer(
            mail.SmtpConfig.from_url("smtp://mail.example.org?tls=none"),
            sender="altero@example.org",
        )

        sender._deliver(mail.Message(to="ada,mallory@evil.example", subject="Confirm", body="text"))

        assert RELAYS[0].envelopes == [["ada,mallory@evil.example"]]


class StrippedRelay(FakeRelay):
    """A relay whose STARTTLS offer is missing, as an attacker on the path
    would arrange by removing it from the greeting."""

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        super().__init__(host, port, **kwargs)
        self.logins: list[str] = []
        self.sent = 0

    def starttls(self, context: ssl.SSLContext | None = None) -> None:
        raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")

    def login(self, user: str, password: str) -> None:
        self.logins.append(user)

    def send_message(self, _: object, from_addr: Any = None, to_addrs: Any = None) -> None:
        self.sent += 1


class TestStarttlsCannotBeStripped:
    """Without STARTTLS, the relay password and every link went in the clear."""

    @pytest.fixture(autouse=True)
    def stripped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        RELAYS.clear()
        monkeypatch.setattr(smtplib, "SMTP", StrippedRelay)

    def sender(self, url: str) -> mail.SmtpMailer:
        return mail.SmtpMailer(mail.SmtpConfig.from_url(url), sender="altero@example.org")

    async def test_a_remote_relay_without_it_is_refused(self) -> None:
        sent = await self.sender("smtp://user:s3cret@mail.example.org").send(message())

        relay = RELAYS[0]
        assert isinstance(relay, StrippedRelay)
        assert sent is False
        assert relay.logins == []
        assert relay.sent == 0

    @pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
    async def test_a_relay_on_this_host_may_go_without(self, host: str) -> None:
        assert await self.sender(f"smtp://{host}:25").send(message()) is True

    async def test_the_url_can_say_clear_text_on_purpose(self) -> None:
        assert await self.sender("smtp://relay:25?tls=none").send(message()) is True
        assert RELAYS[0].contexts == [None]

    def test_any_other_tls_value_is_refused_at_construction(self) -> None:
        with pytest.raises(ValueError, match="tls=none"):
            mail.SmtpConfig.from_url("smtp://relay:25?tls=maybe")
