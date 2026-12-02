import pytest

from bpfetcher import main as app
from bpfetcher.errors import BlockedError, NetworkError
from bpfetcher.models import BookOffer, Status

from conftest import ISBN, OTHER_ISBN

BOOK = {"Title": "A", "Author": "X", "ISBN13": ISBN}


class StubScraper:
    """A store that answers what we tell it to, and remembers what it was asked."""

    store_name = "Stub"
    MAX_FAILURES_IN_A_ROW = 3

    def __init__(self, by_isbn=None, by_text=None, error=None):
        self._by_isbn, self._by_text, self._error = by_isbn, by_text or [], error
        self.calls, self.failures_in_a_row = [], 0

    @property
    def disabled(self):
        return self.failures_in_a_row >= self.MAX_FAILURES_IN_A_ROW

    def record_failure(self):
        self.failures_in_a_row += 1

    def record_success(self):
        self.failures_in_a_row = 0

    def scrape_by_isbn(self, isbn):
        self.calls.append(("isbn", isbn))
        if self._error:
            raise self._error
        return self._by_isbn

    def search_by_text(self, title, author):
        self.calls.append(("text", title, author))
        if self._error:
            raise self._error
        return self._by_text


def offer(isbns=(ISBN,), title="A"):
    return BookOffer("Stub", title, "X", price=10.0, status=Status.AVAILABLE, isbns_found=isbns)


# ------------------------------------------------------------------ _by_isbn

def test_by_isbn_returns_the_offer():
    scraper = StubScraper(by_isbn=offer())

    assert len(app._by_isbn(scraper, BOOK)) == 1
    assert scraper.calls == [("isbn", ISBN)]


def test_by_isbn_rejects_a_different_book():
    assert app._by_isbn(StubScraper(by_isbn=offer(isbns=(OTHER_ISBN,))), BOOK) == []


def test_by_isbn_accepts_a_page_without_isbn():
    assert len(app._by_isbn(StubScraper(by_isbn=offer(isbns=())), BOOK)) == 1


def test_by_isbn_without_a_valid_isbn_does_not_ask_the_store():
    scraper = StubScraper(by_isbn=offer())

    assert app._by_isbn(scraper, {"Title": "A", "Author": "X", "ISBN13": "9789896411887"}) == []
    assert scraper.calls == []


def test_by_isbn_store_found_nothing():
    assert app._by_isbn(StubScraper(by_isbn=None), BOOK) == []


# ------------------------------------------------------------------ scrape_book

def test_a_wrong_isbn_page_falls_back_to_title_and_author():
    right = offer(title="Right")
    scraper = StubScraper(by_isbn=offer(isbns=(OTHER_ISBN,)), by_text=[right])

    assert app.scrape_book(scraper, BOOK, "isbn") == [right]
    assert [c[0] for c in scraper.calls] == ["isbn", "text"]


def test_no_fallback_stops_after_the_first_mode():
    scraper = StubScraper(by_isbn=None, by_text=[offer()])

    assert app.scrape_book(scraper, BOOK, "isbn", fallback=False) == []
    assert [c[0] for c in scraper.calls] == ["isbn"]


def test_text_mode_tries_text_first_then_isbn():
    scraper = StubScraper(by_isbn=offer(), by_text=[])

    assert len(app.scrape_book(scraper, BOOK, "text")) == 1
    assert [c[0] for c in scraper.calls] == ["text", "isbn"]


def test_text_search_needs_title_and_author():
    scraper = StubScraper(by_text=[offer()])

    assert app.scrape_book(scraper, {"ISBN13": ISBN}, "text", fallback=False) == []
    assert scraper.calls == []


# ------------------------------------------------------------------ run_store

def test_run_store_returns_the_offers():
    found = offer()

    assert app.run_store(StubScraper(by_isbn=found), BOOK, "isbn") == [found]


def test_run_store_not_found_gives_a_placeholder_row():
    rows = app.run_store(StubScraper(), BOOK, "isbn")

    assert [(r.store, r.status) for r in rows] == [("Stub", Status.NOT_FOUND)]


def test_run_store_blocked_is_reported_and_counted():
    scraper = StubScraper(error=BlockedError("HTTP 403"))

    rows = app.run_store(scraper, BOOK, "isbn")

    assert rows[0].status is Status.BLOCKED and scraper.failures_in_a_row == 1


def test_run_store_network_error():
    scraper = StubScraper(error=NetworkError("timeout"))

    assert app.run_store(scraper, BOOK, "isbn")[0].status is Status.ERROR
    assert scraper.failures_in_a_row == 1


def test_run_store_bug_is_an_error_but_does_not_disable_the_store():
    scraper = StubScraper(error=AttributeError("the HTML changed"))

    assert app.run_store(scraper, BOOK, "isbn")[0].status is Status.ERROR
    assert scraper.failures_in_a_row == 0


def test_a_store_is_skipped_after_three_failures_in_a_row():
    scraper = StubScraper(error=BlockedError("HTTP 403"))

    statuses = [app.run_store(scraper, BOOK, "isbn")[0].status for _ in range(5)]

    assert statuses == [Status.BLOCKED] * 3 + [Status.SKIPPED] * 2
    assert len(scraper.calls) == 3          # once disabled, the store is not asked again


def test_a_success_resets_the_failure_count():
    scraper = StubScraper(by_isbn=offer())
    scraper.failures_in_a_row = 2

    app.run_store(scraper, BOOK, "isbn")

    assert scraper.failures_in_a_row == 0


# ------------------------------------------------------------------ report_problems

def test_report_problems_names_the_stores_that_could_not_be_read(capsys):
    rows = [{"Store": "Fnac", "Status": "Blocked"}, {"Store": "Fnac", "Status": "Skipped"},
            {"Store": "Wook", "Status": "Available"}]

    app.report_problems(rows)

    out = capsys.readouterr().out
    assert "Fnac could not be read" in out and "Wook" not in out