import pytest

from config.companies import DEFAULT_COMPANIES_FILE, load_companies
from config.settings import ConfigError


def write(tmp_path, text):
    path = tmp_path / "companies.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_real_companies_file_is_valid():
    companies = load_companies(DEFAULT_COMPANIES_FILE)
    assert companies, "at least one company should be enabled"
    assert all(c.enabled for c in companies)


def test_disabled_companies_are_skipped_unless_requested(tmp_path):
    path = write(tmp_path, '[[companies]]\nname="A"\n\n[[companies]]\nname="B"\nenabled=false\n')
    assert [c.name for c in load_companies(path)] == ["A"]
    assert [c.name for c in load_companies(path, include_disabled=True)] == ["A", "B"]


def test_typo_in_field_name_is_an_error(tmp_path):
    path = write(tmp_path, '[[companies]]\nname="A"\ncarrers_url="https://a.com"\n')
    with pytest.raises(ConfigError, match="company #1"):
        load_companies(path)


def test_duplicate_company_is_an_error(tmp_path):
    path = write(tmp_path, '[[companies]]\nname="CRED"\n\n[[companies]]\nname="cred"\n')
    with pytest.raises(ConfigError, match="twice"):
        load_companies(path)


def test_bad_url_is_an_error(tmp_path):
    path = write(tmp_path, '[[companies]]\nname="A"\ncareers_url="jobs.a.com"\n')
    with pytest.raises(ConfigError):
        load_companies(path)
