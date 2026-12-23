import pytest

from config.email_settings import PREVIEW_ADDRESS, get_email_settings
from config.settings import ConfigError

EMAIL_VARS = ["GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "ALERT_TO", "ALERT_VERDICTS",
              "MAX_JOBS_PER_EMAIL", "DIGEST_WHEN_EMPTY", "SMTP_HOST", "SMTP_PORT"]


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Start every test with NO email settings, and never read the real .env."""
    for name in EMAIL_VARS:
        monkeypatch.delenv(name, raising=False)
    empty_env_file = tmp_path / ".env"
    empty_env_file.write_text("")

    def load(**values):
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        return lambda **kw: get_email_settings(empty_env_file, **kw)

    return load


def test_valid_settings_and_spaces_in_app_password_are_removed(env):
    settings = env(GMAIL_ADDRESS="me@gmail.com", GMAIL_APP_PASSWORD="abcd efgh ijkl mnop")()
    assert settings.app_password == "abcdefghijklmnop"
    assert settings.recipient == "me@gmail.com"            # defaults to the sender
    assert (settings.smtp_host, settings.smtp_port) == ("smtp.gmail.com", 465)
    assert settings.alert_verdicts == ("eligible",)


def test_password_is_never_in_repr(env):
    settings = env(GMAIL_ADDRESS="me@gmail.com", GMAIL_APP_PASSWORD="abcdefghijklmnop")()
    assert "abcdefghijklmnop" not in repr(settings)


@pytest.mark.parametrize("values, message", [
    ({}, "GMAIL_ADDRESS"),
    ({"GMAIL_ADDRESS": "you@gmail.com"}, "GMAIL_ADDRESS"),       # the placeholder
    ({"GMAIL_ADDRESS": "not-an-email"}, "does not look like"),
    ({"GMAIL_ADDRESS": "me@gmail.com"}, "App Password"),
    ({"GMAIL_ADDRESS": "me@gmail.com", "GMAIL_APP_PASSWORD": "MyNormalPass1"}, "16 letters"),
    ({"GMAIL_ADDRESS": "me@gmail.com", "GMAIL_APP_PASSWORD": "a" * 16,
      "ALERT_VERDICTS": "rejected"}, "ALERT_VERDICTS"),
    ({"GMAIL_ADDRESS": "me@gmail.com", "GMAIL_APP_PASSWORD": "a" * 16,
      "SMTP_PORT": "smtp"}, "SMTP_PORT"),
    ({"GMAIL_ADDRESS": "me@gmail.com", "GMAIL_APP_PASSWORD": "a" * 16,
      "DIGEST_WHEN_EMPTY": "maybe"}, "DIGEST_WHEN_EMPTY"),
])
def test_bad_settings_give_clear_errors(env, values, message):
    load = env(**values)
    with pytest.raises(ConfigError, match=message):
        load()


def test_dry_run_needs_no_credentials(env):
    settings = env()(require_credentials=False)
    assert settings.sender == settings.recipient == PREVIEW_ADDRESS


def test_optional_values(env):
    settings = env(GMAIL_ADDRESS="me@gmail.com", GMAIL_APP_PASSWORD="a" * 16,
                   ALERT_TO="other@example.com", ALERT_VERDICTS="eligible, unknown",
                   SMTP_PORT="587", MAX_JOBS_PER_EMAIL="5", DIGEST_WHEN_EMPTY="false")()
    assert settings.recipient == "other@example.com"
    assert settings.alert_verdicts == ("eligible", "unknown")
    assert (settings.smtp_port, settings.max_jobs_per_email) == (587, 5)
    assert settings.digest_when_empty is False
