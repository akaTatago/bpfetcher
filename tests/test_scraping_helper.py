import pytest
from bs4 import BeautifulSoup

from bpfetcher.errors import BlockedError, NetworkError
from bpfetcher.scrapers import base_scraper
from bpfetcher.utils import scraping_helper as sh
from bpfetcher.utils.scraping_helper import (
    clean_price, is_block_page, normalize, parse_authors, parse_jsonld_isbns, parse_jsonld_product,
)


# ------------------------------------------------------------------ normalize

def test_normalize_cuts_the_subtitle_by_default():
    assert normalize("Star Wars: Aftermath") == "star wars"
    assert normalize("Sapiens - Uma Breve História") == "sapiens"
    assert normalize("Meridiano de Sangue ou o Rubor do Poente") == "meridiano de sangue"


def test_normalize_keeps_the_subtitle_on_request():
    assert normalize("Star Wars: Aftermath", keep_subtitle=True) == "star wars aftermath"
    assert normalize("Sapiens - Uma Breve História", keep_subtitle=True) == "sapiens uma breve historia"


@pytest.mark.parametrize("text, expected", [
    ("Farmácia do Espírito (Edição Compacta)", "farmacia do espirito"),   # series / edition in brackets
    ("  Dom   Casmurro  ", "dom casmurro"),
    ("Children's Children", "childrens children"),
    ("", ""),
    (None, ""),
])
def test_normalize_cleaning(text, expected):
    assert normalize(text) == expected


# ------------------------------------------------------------------ clean_price

@pytest.mark.parametrize("text, expected", [
    ("12,50 €", 12.5),
    ("12,50€", 12.5),
    ("9,99\xa0€", 9.99),
    ("12.50", 12.5),
    ("1.234,56 €", 1234.56),                 # Portuguese thousands + decimal
    ("1,234.56", 1234.56),                   # English
    ("1.234", 1234.0),                       # thousands separator only
    ("0.5", 0.5),
    ("20", 20.0),
    ("EUR 15,00", 15.0),
    ("Esgotado", None),
    ("de 15,00 a 12,00", None),
    ("", None),
    (None, None),
])
def test_clean_price(text, expected):
    assert clean_price(text) == expected


def test_clean_price_from_a_tag():
    tag = BeautifulSoup("<span> 12,50&nbsp;€ </span>", "lxml").span

    assert clean_price(tag) == 12.5


# ------------------------------------------------------------------ block pages

def test_is_block_page():
    def check(html):
        return is_block_page(html, BeautifulSoup(html, "lxml"))

    assert check("<html><head><title>Just a moment...</title></head><body>wait</body></html>")
    assert check("<html><head><title>Attention Required! | Cloudflare</title></head></html>")
    assert check('<html><body><iframe src="https://geo.captcha-delivery.com/captcha/"></iframe></body></html>')
    assert not check("<html><head><title>Livro</title></head><body>sem resultados</body></html>")


def test_a_big_page_is_never_a_block_page():
    html = "<html><body>" + "<p>x</p>" * 5000 + "captcha-delivery.com</body></html>"

    assert not is_block_page(html, BeautifulSoup(html, "lxml"))


# ------------------------------------------------------------------ get_soup

class FakeResponse:
    def __init__(self, text="<html><body>ok</body></html>", status=200, headers=None):
        self.text, self.status_code, self.url, self.headers = text, status, "https://store.test/final", headers or {}


@pytest.fixture
def http(monkeypatch):
    """Replace the network. http(response, response, ...) -> list of the calls made."""
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: None)
    monkeypatch.setattr(sh, "_backoff", lambda *args, **kwargs: None)

    def install(*responses):
        queue, calls = list(responses), []

        def fake_get(url, **kwargs):
            calls.append(url)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(sh.requests, "get", fake_get)
        return calls

    return install


def test_get_soup_ok(http):
    http(FakeResponse())

    soup, url = sh.get_soup("https://store.test/x")

    assert soup.body.get_text() == "ok" and url == "https://store.test/final"


@pytest.mark.parametrize("status", [404, 410])
def test_get_soup_not_found(http, status):
    http(FakeResponse(status=status))

    assert sh.get_soup("https://store.test/x") == (None, None)


@pytest.mark.parametrize("status", [401, 403])
def test_get_soup_forbidden_is_blocked_and_not_retried(http, status):
    calls = http(FakeResponse(status=status))

    with pytest.raises(BlockedError) as error:
        sh.get_soup("https://store.test/x")
    assert len(calls) == 1
    assert error.value.status == status and not error.value.disable_store


def test_get_soup_429_is_retried_then_blocked(http):
    calls = http(FakeResponse(status=429, headers={"Retry-After": "1"}))

    with pytest.raises(BlockedError):
        sh.get_soup("https://store.test/x")
    assert len(calls) == sh.MAX_RETRIES + 1


def test_get_soup_recovers_after_a_server_error(http):
    calls = http(FakeResponse(status=503), FakeResponse())

    soup, _ = sh.get_soup("https://store.test/x")

    assert soup is not None and len(calls) == 2


def test_get_soup_network_errors_end_in_network_error(http):
    calls = http(ConnectionError("boom"))

    with pytest.raises(NetworkError):
        sh.get_soup("https://store.test/x")
    assert len(calls) == sh.MAX_RETRIES + 1


def test_get_soup_challenge_page_with_http_200_is_blocked(http):
    calls = http(FakeResponse("<html><head><title>Just a moment...</title></head></html>"))

    with pytest.raises(BlockedError):
        sh.get_soup("https://store.test/x")
    assert len(calls) == 1


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


def test_get_soup_uses_the_given_session_and_delay(monkeypatch):
    seen_delays = []
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: seen_delays.append(delay))
    session = FakeSession(FakeResponse())

    soup, _ = sh.get_soup("https://store.test/x", session=session, delay=(6, 12))

    assert soup is not None
    assert seen_delays == [(6, 12)]
    assert [(url, kwargs["timeout"]) for url, kwargs in session.calls] == [("https://store.test/x", 15)]
    assert "impersonate" not in session.calls[0][1]


def test_a_store_keeps_one_http_session_between_requests(wook, monkeypatch):
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: None)
    session = FakeSession(FakeResponse(), FakeResponse())
    created = []

    def new_session():
        created.append(session)
        return session

    monkeypatch.setattr(base_scraper, "new_session", new_session)

    wook._fetch("https://www.wook.pt/a")
    wook._fetch("https://www.wook.pt/b")

    assert created == [session] and len(session.calls) == 2
    wook.close()
    assert session.closed


def test_bertrand_uses_its_longer_request_delay(bertrand, monkeypatch):
    seen_delays = []
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: seen_delays.append(delay))
    monkeypatch.setattr(base_scraper, "new_session", lambda: FakeSession(FakeResponse()))

    bertrand._fetch("https://www.bertrand.pt/a")

    assert seen_delays == [(6, 12)]


def test_a_403_waits_once_and_is_retried(wook, monkeypatch):
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: None)
    sleeps = []
    monkeypatch.setattr(base_scraper.time, "sleep", lambda seconds: sleeps.append(seconds))
    session = FakeSession(FakeResponse(status=403), FakeResponse())
    monkeypatch.setattr(base_scraper, "new_session", lambda: session)

    soup, _ = wook._fetch("https://www.wook.pt/a")

    assert soup is not None and len(session.calls) == 2
    assert sleeps == [wook.FORBIDDEN_COOLDOWN]
    assert not wook.disabled


def test_a_persistent_403_disables_the_store_after_one_retry(wook, monkeypatch):
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: None)
    sleeps = []
    monkeypatch.setattr(base_scraper.time, "sleep", lambda seconds: sleeps.append(seconds))
    session = FakeSession(FakeResponse(status=403))
    monkeypatch.setattr(base_scraper, "new_session", lambda: session)

    with pytest.raises(BlockedError) as error:
        wook._fetch("https://www.wook.pt/a")

    assert len(session.calls) == 2
    assert sleeps == [wook.FORBIDDEN_COOLDOWN]
    assert error.value.disable_store


def test_a_later_403_does_not_wait_again_in_the_same_run(wook, monkeypatch):
    monkeypatch.setattr(sh, "_throttle", lambda url, delay=None: None)
    sleeps = []
    monkeypatch.setattr(base_scraper.time, "sleep", lambda seconds: sleeps.append(seconds))
    session = FakeSession(FakeResponse(status=403), FakeResponse(), FakeResponse(status=403))
    monkeypatch.setattr(base_scraper, "new_session", lambda: session)

    wook._fetch("https://www.wook.pt/a")
    with pytest.raises(BlockedError) as error:
        wook._fetch("https://www.wook.pt/b")

    assert len(session.calls) == 3
    assert sleeps == [wook.FORBIDDEN_COOLDOWN]
    assert error.value.disable_store


# ------------------------------------------------------------------ JSON-LD

def jsonld(payload):
    return BeautifulSoup(f'<script type="application/ld+json">{payload}</script>', "lxml")


def test_parse_jsonld_product_finds_the_product_in_a_graph():
    soup = jsonld('{"@graph": [{"@type": "WebSite"}, {"@type": "Product", "name": "A"}]}')

    assert parse_jsonld_product(soup)["name"] == "A"


def test_parse_jsonld_product_in_a_list_and_with_broken_json():
    assert parse_jsonld_product(jsonld('[{"@type": ["Thing", "Book"], "name": "B"}]'))["name"] == "B"
    assert parse_jsonld_product(jsonld('{not json')) is None
    assert parse_jsonld_product(BeautifulSoup("<html></html>", "lxml")) is None


def test_parse_jsonld_isbns():
    assert parse_jsonld_isbns({"isbn": "978-989-641-188-6", "gtin13": 9789896411886}) == \
        ("978-989-641-188-6", "9789896411886")
    assert parse_jsonld_isbns({"isbn": ["9789896411886", "0306406152"]}) == ("9789896411886", "0306406152")
    assert parse_jsonld_isbns({"name": "no isbn"}) == ()


def test_parse_authors():
    assert parse_authors([{"name": "Ana"}, {"name": "Rui"}]) == "Ana e Rui"
    assert parse_authors({"name": "Ana"}) == "Ana"
    assert parse_authors("Ana") == "Ana"
    assert parse_authors(None) == ""