import json

from extraction.ats import description_from_greenhouse_json, detail_fetch_url, html_to_text


def test_greenhouse_job_pages_map_to_the_public_api():
    assert detail_fetch_url("https://job-boards.greenhouse.io/hackerrank/jobs/8273522") == \
        "https://boards-api.greenhouse.io/v1/boards/hackerrank/jobs/8273522"
    assert detail_fetch_url("https://boards.greenhouse.io/groww/jobs/42/") == \
        "https://boards-api.greenhouse.io/v1/boards/groww/jobs/42"


def test_other_urls_are_unchanged():
    for url in ("https://jobs.lever.co/cred/abc",
                "https://job-boards.greenhouse.io/hackerrank",          # listing page
                "https://evil.com/job-boards.greenhouse.io/x/jobs/1"):
        assert detail_fetch_url(url) == url


def test_description_is_decoded_from_api_json():
    api_json = json.dumps({"title": "SDE", "content": "&lt;h4&gt;About&lt;/h4&gt;&lt;p&gt;0–2 years&lt;/p&gt;"})
    page_text = f"```json\n{api_json}\n```"
    assert description_from_greenhouse_json(page_text) == "About\n\n0–2 years"


def test_missing_or_cut_off_content_gives_empty_string():
    assert description_from_greenhouse_json('{"title": "SDE", "conte') == ""


def test_html_to_text_collapses_blank_lines():
    assert html_to_text("<p>a</p><p></p><ul><li>b</li></ul>") == "a\n\nb"
