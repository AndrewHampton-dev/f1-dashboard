"""Every Streamlit page must at least load.

These tests run each page the way Streamlit does and fail on any uncaught error, so a syntax error,
a bad import or a crash on the first lines of a page is found by `pytest` and not by a visitor.

What they do NOT cover: the body of a page that only runs once the API has returned data. The API
here has an empty database, so the pages stop at their "no data" message. Look at those by eye.
"""
import subprocess
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import pytest
import requests
import streamlit as st
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from backend.database import get_db
from backend.main import app

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PAGES = [FRONTEND / "Home.py", *sorted((FRONTEND / "pages").glob("*.py"))]
PAGE_IDS = [page.relative_to(FRONTEND).as_posix() for page in PAGES]


@pytest.fixture(autouse=True)
def fresh_streamlit_cache():
    """The pages cache API answers for 5 minutes. A cached answer from an earlier test must not hide a crash."""
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def api_in_process(db_session):
    """Make the pages' requests.get() call the real FastAPI app (with the empty test database)."""

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    def get(url, params=None, timeout=None, **_):
        answer = client.get(urlsplit(url).path, params=params)
        response = requests.Response()  # the pages catch requests.HTTPError, so hand back a requests object
        response.status_code = answer.status_code
        response.reason = answer.reason_phrase
        response.url = url
        response.headers.update(answer.headers)
        response._content = answer.content
        return response

    with mock.patch("requests.get", side_effect=get):
        yield
    app.dependency_overrides.clear()


def run_page(page):
    return AppTest.from_file(str(page), default_timeout=60).run()


def errors_of(at):
    return [str(e.value) for e in at.exception]


def rendered_something(at):
    """True if the page put at least one element on the screen.

    Needed because Streamlit's test runner does NOT report a page it could not even compile (for example
    a syntax error) as an exception. It logs the problem and returns an empty page.
    """
    return any(len(elements) for elements in (
        at.title, at.header, at.subheader, at.markdown, at.text, at.info, at.warning, at.error, at.caption))


@pytest.mark.parametrize("page", PAGES, ids=PAGE_IDS)
def test_page_is_valid_python(page):
    # Names the file and line of a syntax error (a stray bracket, a missing quote).
    compile(page.read_text(encoding="utf-8"), str(page), "exec")


@pytest.mark.parametrize("page", PAGES, ids=PAGE_IDS)
def test_page_loads_when_the_api_is_down(page):
    with mock.patch("requests.get", side_effect=requests.ConnectionError("API is down")):
        at = run_page(page)
    assert not at.exception, errors_of(at)
    assert rendered_something(at), "the page showed nothing at all"


@pytest.mark.parametrize("page", PAGES, ids=PAGE_IDS)
def test_page_loads_against_the_real_api_with_an_empty_database(page, api_in_process):
    at = run_page(page)
    assert not at.exception, errors_of(at)
    assert rendered_something(at), "the page showed nothing at all"


def test_the_start_page_is_not_also_a_sub_page():
    # Streamlit refuses to start when frontend/Home.py and frontend/pages/Home.py both exist.
    start_pages = {p.name.lower() for p in FRONTEND.glob("*.py")}
    sub_pages = {p.name.lower() for p in (FRONTEND / "pages").glob("*.py")}
    assert not start_pages & sub_pages, f"Same file name in frontend/ and frontend/pages/: {start_pages & sub_pages}"


def test_git_tracks_page_files_with_the_capitalisation_they_have_on_disk():
    # Windows treats Home.py and home.py as the same file, Linux (and so CI and Docker) does not.
    # If git recorded the lowercase name, everything works on Windows and breaks on Linux.
    try:
        listing = subprocess.run(["git", "ls-files", "-z", "frontend"], cwd=ROOT,
                                 capture_output=True, text=True, encoding="utf-8")
    except FileNotFoundError:
        pytest.skip("git is not installed")
    if listing.returncode != 0:
        pytest.skip("not a git checkout")
    tracked = [name for name in listing.stdout.split("\0") if name]
    on_disk = {p.relative_to(ROOT).as_posix() for p in FRONTEND.rglob("*") if p.is_file()}
    disk_by_lowercase = {name.lower(): name for name in on_disk}
    mismatched = [(name, disk_by_lowercase[name.lower()]) for name in tracked
                  if name.lower() in disk_by_lowercase and disk_by_lowercase[name.lower()] != name]
    assert not mismatched, f"git has (tracked name, name on disk): {mismatched}. Rename it in two steps with git mv."
