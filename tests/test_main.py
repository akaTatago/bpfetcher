import subprocess
import sys

import pandas as pd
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
    requires_browser = False

    def __init__(self, by_isbn=None, by_text=None, error=None, product_pages=None):
        self._by_isbn, self._by_text, self._error = by_isbn, by_text or [], error
        self._product_pages = product_pages or {}      # url -> BookOffer, an exception to raise, or None
        self.calls, self.page_calls, self.failures_in_a_row = [], [], 0

    @property
    def disabled(self):
        return self.failures_in_a_row >= self.MAX_FAILURES_IN_A_ROW

    def record_failure(self):
        self.failures_in_a_row += 1

    def record_success(self):
        self.failures_in_a_row = 0

    def close(self):
        pass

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

    def scrape_product_page(self, url):
        self.page_calls.append(url)
        result = self._product_pages.get(url)
        if isinstance(result, BaseException):
            raise result
        return result


def offer(isbns=(ISBN,), title="A", link="", pages=None):
    return BookOffer("Stub", title, "X", price=10.0, status=Status.AVAILABLE, isbns_found=isbns, link=link, pages=pages)


def card(n=1, pages=None):
    """A result as a results page gives it: it has a link to the product page and (usually) no page count."""
    return offer(title="A", link=f"https://store.test/book-{n}", pages=pages)


def product_page(n=1, pages=320):
    return offer(title="A", link=f"https://store.test/book-{n}", pages=pages)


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


# ------------------------------------------------------------------ --with-pages

def test_fill_pages_copies_the_page_count_from_the_product_page():
    scraper = StubScraper(product_pages={"https://store.test/book-1": product_page(1, pages=320)})
    offers = [card(1)]

    app.fill_pages(scraper, offers)

    assert offers[0].pages == 320
    assert scraper.page_calls == ["https://store.test/book-1"]


def test_fill_pages_only_changes_the_page_count():
    scraper = StubScraper(product_pages={"https://store.test/book-1": BookOffer(
        "Stub", "Another title", "Y", price=99.0, pages=320, status=Status.UNAVAILABLE, on_sale=True)})
    offers = [card(1)]

    app.fill_pages(scraper, offers)

    assert (offers[0].title_found, offers[0].price, offers[0].status, offers[0].on_sale) == \
           ("A", 10.0, Status.AVAILABLE, False)


def test_fill_pages_does_not_open_pages_it_does_not_need():
    scraper = StubScraper()
    offers = [card(1, pages=250), offer(link="")]      # one already has pages, the other has nowhere to go

    app.fill_pages(scraper, offers)

    assert scraper.page_calls == []
    assert offers[0].pages == 250


def test_fill_pages_when_the_page_has_no_page_count():
    scraper = StubScraper(product_pages={"https://store.test/book-1": product_page(1, pages=None)})
    offers = [card(1), card(2)]                         # the second page cannot be read at all

    app.fill_pages(scraper, offers)

    assert [o.pages for o in offers] == [None, None]
    assert len(scraper.page_calls) == 2


def test_fill_pages_a_page_count_of_zero_is_not_a_page_count():
    scraper = StubScraper(product_pages={"https://store.test/book-1": product_page(1, pages=0)})
    offers = [card(1)]

    app.fill_pages(scraper, offers)

    assert offers[0].pages is None


def test_fill_pages_fills_each_edition():
    scraper = StubScraper(product_pages={"https://store.test/book-1": product_page(1, pages=100),
                                         "https://store.test/book-2": product_page(2, pages=200)})
    offers = [card(1), card(2)]

    app.fill_pages(scraper, offers)

    assert [o.pages for o in offers] == [100, 200]


def test_fill_pages_a_blocked_page_keeps_the_offers_and_stops_asking(capsys):
    scraper = StubScraper(product_pages={"https://store.test/book-1": BlockedError("HTTP 403"),
                                         "https://store.test/book-2": product_page(2)})
    offers = [card(1), card(2)]

    app.fill_pages(scraper, offers)

    assert [o.pages for o in offers] == [None, None]
    assert scraper.page_calls == ["https://store.test/book-1"]      # a blocked store is not asked again
    assert "page count" in capsys.readouterr().out
    assert scraper.failures_in_a_row == 0                           # the book itself was found: not a store failure


def test_fill_pages_a_parser_bug_keeps_the_offers_and_goes_on():
    scraper = StubScraper(product_pages={"https://store.test/book-1": AttributeError("the HTML changed"),
                                         "https://store.test/book-2": product_page(2, pages=200)})
    offers = [card(1), card(2)]

    app.fill_pages(scraper, offers)

    assert [o.pages for o in offers] == [None, 200]


def test_fill_pages_does_not_swallow_ctrl_c():
    scraper = StubScraper(product_pages={"https://store.test/book-1": KeyboardInterrupt()})

    with pytest.raises(KeyboardInterrupt):
        app.fill_pages(scraper, [card(1)])


def text_scraper():
    return StubScraper(by_text=[card(1)], product_pages={"https://store.test/book-1": product_page(1, pages=320)})


def test_without_the_option_no_product_page_is_opened():
    scraper = text_scraper()

    offers = app.scrape_book(scraper, BOOK, "text")

    assert scraper.page_calls == [] and offers[0].pages is None


def test_with_the_option_text_results_get_their_pages():
    scraper = text_scraper()

    offers = app.scrape_book(scraper, BOOK, "text", with_pages=True)

    assert [o.pages for o in offers] == [320]


def test_with_the_option_the_text_fallback_also_gets_pages():
    scraper = StubScraper(by_isbn=None, by_text=[card(1)],
                          product_pages={"https://store.test/book-1": product_page(1, pages=320)})

    offers = app.scrape_book(scraper, BOOK, "isbn", with_pages=True)

    assert [o.pages for o in offers] == [320]


def test_isbn_results_are_not_reopened():
    """An ISBN search already ends on the product page: asking for it again would be a wasted request."""
    scraper = StubScraper(by_isbn=offer(isbns=(), link="https://store.test/book-1"),
                          product_pages={"https://store.test/book-1": product_page(1)})

    offers = app.scrape_book(scraper, BOOK, "isbn", with_pages=True)

    assert scraper.page_calls == [] and offers[0].pages is None


def test_nothing_found_means_no_page_requests():
    scraper = StubScraper()

    assert app.scrape_book(scraper, BOOK, "text", with_pages=True) == []
    assert scraper.page_calls == []


def test_run_store_passes_the_option_on():
    scraper = text_scraper()

    rows = app.run_store(scraper, BOOK, "text", with_pages=True)

    assert [r.pages for r in rows] == [320]


def test_with_pages_is_off_by_default():
    assert app.parse_args(["books.csv"]).with_pages is False
    assert app.parse_args(["books.csv", "--with-pages"]).with_pages is True


def test_a_blocked_product_page_does_not_discard_the_book(capsys):
    scraper = StubScraper(by_text=[card(1)], product_pages={"https://store.test/book-1": NetworkError("timeout")})

    rows = app.run_store(scraper, BOOK, "text", with_pages=True)

    assert [(r.status, r.pages) for r in rows] == [(Status.AVAILABLE, None)]
    assert scraper.failures_in_a_row == 0


def test_real_scraper_with_pages(almedina, serve, fixture_html):
    """A real Almedina results card has no page count; its product page has one (400)."""
    serve(almedina, {
        "/catalogsearch/result/": fixture_html("almedina", "results"),
        "alvorada-vermelha-1766023266.html": fixture_html("almedina", "product"),
    })

    without = app.scrape_book(almedina, {"Title": "Alvorada Vermelha", "Author": "Pierce Brown"}, "text")
    assert [o.pages for o in without] == [None]
    assert almedina.requested and not any(".html" in url for url in almedina.requested)

    with_pages = app.scrape_book(almedina, {"Title": "Alvorada Vermelha", "Author": "Pierce Brown"}, "text",
                                 with_pages=True)
    assert [o.pages for o in with_pages] == [400]
    assert almedina.requested[-1] == "https://www.almedina.net/alvorada-vermelha-1766023266.html"


# ------------------------------------------------------------------ report_problems

def test_report_problems_names_the_stores_that_could_not_be_read(capsys):
    rows = [{"Store": "Fnac", "Status": "Blocked"}, {"Store": "Fnac", "Status": "Skipped"},
            {"Store": "Wook", "Status": "Available"}]

    app.report_problems(rows)

    out = capsys.readouterr().out
    assert "Fnac could not be read" in out and "Wook" not in out


# ------------------------------------------------------------------ exit codes

@pytest.mark.parametrize("saved, interrupted, problems, expected", [
    (True, False, False, app.EXIT_OK),
    (True, False, True, app.EXIT_PARTIAL),
    (False, False, False, app.EXIT_FAILED),
    (False, False, True, app.EXIT_FAILED),
    (True, True, False, app.EXIT_INTERRUPTED),
    (False, True, True, app.EXIT_INTERRUPTED),
])
def test_exit_code(saved, interrupted, problems, expected):
    assert app.exit_code(saved, interrupted, problems) == expected


def test_exit_codes_are_the_documented_numbers():
    assert (app.EXIT_OK, app.EXIT_FAILED, app.EXIT_PARTIAL, app.EXIT_INTERRUPTED) == (0, 1, 3, 130)


def test_has_problems():
    assert app.has_problems([{"Status": "Available"}, {"Status": "Blocked"}])
    assert app.has_problems([{"Status": "Error"}]) and app.has_problems([{"Status": "Skipped"}])
    assert not app.has_problems([{"Status": "Available"}, {"Status": "Unavailable"}, {"Status": "Not found"}])
    assert not app.has_problems([])


BOOKS_CSV = f"Title,Author,ISBN13\nA,X,{ISBN}\nB,Y,{OTHER_ISBN}\n"


@pytest.fixture
def run_cli(tmp_path, monkeypatch):
    """Run the whole program on a small CSV with stub stores: run_cli({"stub": factory}) -> (exit code, output file).

    A page without ISBN is accepted for any book, so a stub that finds something finds both books.
    """
    def run(stores, csv=BOOKS_CSV, *extra_args):
        input_file = tmp_path / "books.csv"
        input_file.write_text(csv, encoding="utf-8")
        output = tmp_path / "out" / "results.csv"
        monkeypatch.setattr(app, "SCRAPERS", stores)
        return app.main([str(input_file), "--output", str(output), *extra_args]), output

    return run


def finds_everything():
    return StubScraper(by_isbn=offer(isbns=()))


def test_everything_read_exits_0(run_cli):
    code, output = run_cli({"stub": finds_everything})

    assert code == 0
    assert len(pd.read_csv(output)) == 2


def test_a_book_the_store_does_not_list_is_not_a_failure(run_cli):
    code, output = run_cli({"stub": StubScraper})

    assert code == 0
    assert set(pd.read_csv(output)["Status"]) == {"Not found"}


def test_a_blocked_store_exits_3_but_the_results_are_saved(run_cli):
    code, output = run_cli({"good": finds_everything, "bad": lambda: StubScraper(error=BlockedError("HTTP 403"))})

    assert code == 3
    assert set(pd.read_csv(output)["Status"]) == {"Available", "Blocked"}


def test_a_store_that_fails_to_start_exits_3(run_cli):
    def broken():
        raise RuntimeError("no browser")

    code, output = run_cli({"good": finds_everything, "broken": broken})

    assert code == 3
    assert len(pd.read_csv(output)) == 2


def test_no_store_could_be_started_exits_1(run_cli):
    def broken():
        raise RuntimeError("no browser")

    code, output = run_cli({"broken": broken})

    assert code == 1 and not output.exists()


def test_empty_input_exits_1(run_cli):
    code, output = run_cli({"stub": finds_everything}, "Title,Author,ISBN13\n")

    assert code == 1 and not output.exists()


def test_input_without_the_needed_columns_exits_1(run_cli):
    code, output = run_cli({"stub": finds_everything}, "Name,Writer\nA,X\n")

    assert code == 1 and not output.exists()


def test_missing_input_file_exits_1(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "SCRAPERS", {"stub": finds_everything})

    assert app.main([str(tmp_path / "nope.csv"), "--output", str(tmp_path / "out.csv")]) == 1


def test_failing_to_save_exits_1(run_cli, monkeypatch):
    monkeypatch.setattr(app, "save_results", lambda rows, path: False)

    code, output = run_cli({"stub": finds_everything})

    assert code == 1


class InterruptedOnTheSecondBook(StubScraper):
    def scrape_by_isbn(self, isbn):
        if self.calls:
            raise KeyboardInterrupt
        return super().scrape_by_isbn(isbn)


def test_ctrl_c_exits_130_and_keeps_what_was_collected(run_cli):
    code, output = run_cli({"stub": lambda: InterruptedOnTheSecondBook(by_isbn=offer(isbns=()))})

    assert code == 130
    assert len(pd.read_csv(output)) == 1       # the first book was saved


def text_stub():
    return StubScraper(by_text=[card(1)], product_pages={"https://store.test/book-1": product_page(1, pages=320)})


def test_cli_with_pages_fills_the_pages_column(run_cli):
    code, output = run_cli({"stub": text_stub}, BOOKS_CSV, "--mode", "text", "--with-pages")

    assert code == 0
    assert list(pd.read_csv(output)["Pages"]) == [320, 320]


def test_cli_with_pages_also_works_for_browser_stores(run_cli):
    """Browser stores (Fnac) run in the main thread, a different code path from the request-based ones."""
    def browser_stub():
        scraper = text_stub()
        scraper.requires_browser = True
        return scraper

    code, output = run_cli({"stub": browser_stub}, BOOKS_CSV, "--mode", "text", "--with-pages")

    assert code == 0
    assert list(pd.read_csv(output)["Pages"]) == [320, 320]


def test_cli_without_the_option_leaves_pages_empty(run_cli):
    code, output = run_cli({"stub": text_stub}, BOOKS_CSV, "--mode", "text")

    assert code == 0
    assert pd.read_csv(output)["Pages"].isna().all()


def test_cli_a_failed_page_lookup_keeps_the_rows_and_exits_0(run_cli):
    def blocked_pages():
        return StubScraper(by_text=[card(1)], product_pages={"https://store.test/book-1": BlockedError("HTTP 403")})

    code, output = run_cli({"stub": blocked_pages}, BOOKS_CSV, "--mode", "text", "--with-pages")

    results = pd.read_csv(output)
    assert code == 0                                    # the books were read: only the page count is missing
    assert list(results["Status"]) == ["Available", "Available"] and results["Pages"].isna().all()


def test_invalid_arguments_exit_2():
    with pytest.raises(SystemExit) as stop:
        app.main(["books.csv", "--stores", "not-a-store"])

    assert stop.value.code == 2


def test_the_python_m_entry_point_passes_the_exit_code_on(tmp_path):
    """The real process, not a call to main(): `python -m bpfetcher` must exit with the code."""
    result = subprocess.run([sys.executable, "-m", "bpfetcher", str(tmp_path / "missing.csv")],
                            cwd=tmp_path, capture_output=True, text=True, timeout=120)

    assert result.returncode == 1
    assert "not found" in result.stdout.lower()