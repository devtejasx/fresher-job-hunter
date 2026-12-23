from utils.urls import is_http_url, normalize_url, resolve_url


def test_is_http_url():
    assert is_http_url("https://jobs.lever.co/cred")
    assert not is_http_url("mailto:hr@example.com")
    assert not is_http_url("/jobs/123")
    assert not is_http_url("javascript:void(0)")


def test_resolve_relative_and_reject_non_web_links():
    base = "https://job-boards.greenhouse.io/groww"
    assert resolve_url(base, "/groww/jobs/1") == "https://job-boards.greenhouse.io/groww/jobs/1"
    assert resolve_url(base, "mailto:x@y.com") is None
    assert resolve_url(base, "") is None
    assert resolve_url(base, None) is None


def test_normalize_removes_noise_but_keeps_identity():
    messy = "HTTPS://Jobs.Lever.co:443/cred/abc/?utm_source=linkedin&lever-source=x#apply"
    assert normalize_url(messy) == "https://jobs.lever.co/cred/abc"


def test_normalize_keeps_meaningful_query_params_sorted():
    url = "https://example.com/job?gh_jid=42&b=2&utm_medium=email"
    assert normalize_url(url) == "https://example.com/job?b=2&gh_jid=42"
