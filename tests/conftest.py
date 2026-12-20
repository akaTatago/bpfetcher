from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from bpfetcher.scrapers.almedina import AlmedinaScraper
from bpfetcher.scrapers.base_scraper import BaseScraper
from bpfetcher.scrapers.bertrand import BertrandScraper
from bpfetcher.scrapers.fnac import FnacScraper
from bpfetcher.scrapers.wook import WookScraper

FIXTURES = Path(__file__).parent / "fixtures"

# Valid ISBN-13s used across the tests (fictional books)
ISBN = "9789896411886"
OTHER_ISBN = "9780306406157"


def read_fixture(store, name):
    return (FIXTURES / store / f"{name}.html").read_text(encoding="utf-8")


def make_soup(html):
    return BeautifulSoup(html, "lxml")


@pytest.fixture
def fixture_html():
    """The text of a saved store page: fixture_html("wook", "product")."""
    return read_fixture


@pytest.fixture
def fixture_soup():
    """A saved store page already parsed: fixture_soup("wook", "product")."""
    return lambda store, name: make_soup(read_fixture(store, name))


@pytest.fixture
def serve():
    """Make a scraper 'download' from memory instead of the network.

    serve(scraper, {"/pesquisa": html, "/livro/": html}) answers every URL that contains one of the
    keys with that page (first match wins) and with (None, None), like a 404, otherwise.
    The URLs asked are kept in scraper.requested.
    """
    def _serve(scraper, pages):
        scraper.requested = []

        def fake_fetch(url):
            scraper.requested.append(url)
            for key, html in pages.items():
                if key in url:
                    return make_soup(html), url
            return None, None

        scraper._fetch = fake_fetch
        return scraper

    return _serve


@pytest.fixture
def wook():
    return WookScraper()


@pytest.fixture
def bertrand():
    return BertrandScraper()


@pytest.fixture
def almedina():
    return AlmedinaScraper()


@pytest.fixture
def fnac():
    """A FnacScraper without starting the browser (its __init__ would open Chrome)."""
    scraper = object.__new__(FnacScraper)
    BaseScraper.__init__(scraper, "Fnac", "https://www.fnac.pt")
    scraper.playwright = scraper.context = scraper.page = None
    return scraper