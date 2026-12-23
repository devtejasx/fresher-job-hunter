"""Fake objects that imitate Firecrawl, so tests never use real credits."""

from __future__ import annotations

from types import SimpleNamespace

from config.settings import Settings


def make_settings(**overrides) -> Settings:
    values = {"firecrawl_api_key": "fc-test-key-123456", "request_delay_seconds": 3.0,
              "max_credits_per_run": 20, "max_jobs_per_company": 3}
    values.update(overrides)
    return Settings(**values)


def fake_document(json_data=None, links=(), markdown="page text", url="https://x.com",
                  credits=5):
    """Shaped like firecrawl.v2.types.Document (only the fields we read)."""
    metadata = SimpleNamespace(credits_used=credits, source_url=url, status_code=200)
    return SimpleNamespace(json=json_data, links=list(links), markdown=markdown,
                           metadata=metadata, warning=None)


class FakeFirecrawl:
    """Returns queued documents from scrape() and records every call."""

    def __init__(self, documents=(), search_results=()):
        self.documents = list(documents)
        self.search_results = list(search_results)
        self.scrape_calls: list[str] = []

    def scrape(self, url, **kwargs):
        self.scrape_calls.append(url)
        return self.documents.pop(0)

    def search(self, query, limit=5):
        return SimpleNamespace(web=self.search_results)


class AllowAllRobots:
    def is_allowed(self, url):
        return True

    def crawl_delay(self, url):
        return None


class FakeClock:
    """A clock we move by hand; sleep() just advances it."""

    def __init__(self):
        self.now = 100.0
        self.sleeps: list[float] = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


# ---- email fakes (Phase 5) ------------------------------------------------

class FakeSmtpServer:
    """Imitates Gmail's SMTP server. ``failures`` are raised by send_message, in order."""

    def __init__(self, failures=(), quit_error=None):
        self.failures = list(failures)
        self.quit_error = quit_error
        self.connections: list[tuple[str, int]] = []
        self.logins: list[str] = []
        self.starttls_calls = 0
        self.sent = []

    def factory(self, host, port, context=None, timeout=None):
        self.connections.append((host, port))
        return _FakeConnection(self)


class _FakeConnection:
    def __init__(self, server):
        self.server = server

    def starttls(self, context=None):
        self.server.starttls_calls += 1

    def login(self, user, password):
        self.server.logins.append(user)

    def send_message(self, message):
        if self.server.failures:
            raise self.server.failures.pop(0)
        self.server.sent.append(message)

    def quit(self):
        if self.server.quit_error:
            raise self.server.quit_error

    def close(self):
        pass


class RecordingSender:
    """A Sender that keeps messages in a list; can be told to fail."""

    def __init__(self, error=None):
        self.error = error
        self.messages = []

    def send(self, message):
        if self.error:
            raise self.error
        self.messages.append(message)
