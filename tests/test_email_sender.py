import smtplib
from datetime import datetime, timezone

import pytest

from config.email_settings import EmailSettings
from notifications.email_sender import EmailError, OutboxSender, SmtpSender, build_message
from notifications.templates import RenderedEmail
from tests.fakes import FakeSmtpServer

NOW = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)


def settings(**overrides) -> EmailSettings:
    values = {"sender": "me@gmail.com", "recipient": "me@gmail.com",
              "app_password": "abcdefghijklmnop"}
    values.update(overrides)
    return EmailSettings(**values)


def message():
    return build_message(RenderedEmail("[Fresher Jobs] hi", "plain body", "<p>html body</p>"),
                         settings(), NOW)


def sender_for(server: FakeSmtpServer, sleeps: list, **overrides) -> SmtpSender:
    return SmtpSender(settings(**overrides), smtp_ssl_factory=server.factory,
                      smtp_factory=server.factory, sleep=sleeps.append)


def test_message_has_text_and_html_and_safe_message_id():
    msg = message()
    assert msg["To"] == "me@gmail.com"
    assert msg["Message-ID"].endswith("@gmail.com>")       # not this computer's name
    assert msg.get_body(("plain",)).get_content().strip() == "plain body"
    assert "html body" in msg.get_body(("html",)).get_content()


def test_sends_over_ssl_on_port_465():
    server, sleeps = FakeSmtpServer(), []
    sender_for(server, sleeps).send(message())
    assert server.connections == [("smtp.gmail.com", 465)]
    assert server.logins == ["me@gmail.com"] and len(server.sent) == 1
    assert server.starttls_calls == 0


def test_uses_starttls_on_port_587():
    server, sleeps = FakeSmtpServer(), []
    sender_for(server, sleeps, smtp_port=587).send(message())
    assert server.starttls_calls == 1 and len(server.sent) == 1


def test_temporary_errors_are_retried():
    server = FakeSmtpServer(failures=[smtplib.SMTPServerDisconnected("dropped"),
                                      smtplib.SMTPDataError(421, b"try later")])
    sleeps = []
    sender_for(server, sleeps).send(message())
    assert len(server.sent) == 1 and sleeps == [5, 10]


def test_gives_up_after_three_attempts():
    server = FakeSmtpServer(failures=[TimeoutError("slow")] * 3)
    sleeps = []
    with pytest.raises(EmailError, match="after 3 attempts"):
        sender_for(server, sleeps).send(message())
    assert len(server.connections) == 3


@pytest.mark.parametrize("error, text", [
    (smtplib.SMTPAuthenticationError(535, b"bad credentials"), "App Password"),
    (smtplib.SMTPRecipientsRefused({"me@gmail.com": (550, b"no")}), "ALERT_TO"),
    (smtplib.SMTPDataError(552, b"too big"), "refused"),
])
def test_permanent_errors_are_not_retried(error, text):
    server, sleeps = FakeSmtpServer(failures=[error]), []
    with pytest.raises(EmailError, match=text) as problem:
        sender_for(server, sleeps).send(message())
    assert len(server.connections) == 1 and sleeps == []
    assert "me@gmail.com" not in str(problem.value)        # it ends up in the log


def test_failed_goodbye_after_sending_does_not_send_twice():
    server = FakeSmtpServer(quit_error=smtplib.SMTPServerDisconnected("bye"))
    sender_for(server, []).send(message())
    assert len(server.sent) == 1 and len(server.connections) == 1


def test_smtp_sender_needs_a_password():
    with pytest.raises(EmailError, match="dry-run"):
        SmtpSender(settings(app_password=""))


def test_outbox_saves_eml_and_html(tmp_path):
    outbox = OutboxSender(tmp_path)
    outbox.send(message())
    eml = outbox.saved[0]
    assert eml.suffix == ".eml" and "fresher-jobs-hi" in eml.name
    assert "html body" in eml.with_suffix(".html").read_text(encoding="utf-8")
