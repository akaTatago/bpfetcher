"""Offline tests of each store's parser, against saved pages (tests/fixtures/<store>/).

Every store has three pages: a product page, a list of results and a search without results.
When a store changes its HTML, replace the fixture with a fresh copy of the real page and fix
the parser until these tests pass again.
"""
from bpfetcher.models import Status

from conftest import ISBN, make_soup

EXAMPLE_BOOK = ("O Livro de Exemplo", "Ana Exemplo")


# ================================================================== Wook

def test_wook_product_page(wook, fixture_soup):
    offer = wook._parse_product_page(fixture_soup("wook", "product"), "https://www.wook.pt/livro/x")

    assert (offer.title_found, offer.author_found) == EXAMPLE_BOOK
    assert offer.price == 12.5 and offer.pages == 312
    assert offer.on_sale is True
    assert offer.status is Status.AVAILABLE
    assert offer.isbns_found == (ISBN,)
    assert offer.link == "https://www.wook.pt/livro/x"


def test_wook_product_page_without_price_box_is_unavailable(wook, fixture_html):
    html = fixture_html("wook", "product").replace("price text-black text-align-right", "other")
    offer = wook._parse_product_page(make_soup(html), "https://www.wook.pt/livro/x")

    assert offer.status is Status.UNAVAILABLE


def test_wook_results(wook, fixture_soup):
    cards = wook._find_cards(fixture_soup("wook", "results"))
    first, second = (wook._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == EXAMPLE_BOOK
    assert first.price == 12.5 and first.on_sale is True and first.status is Status.AVAILABLE
    assert first.link == "https://www.wook.pt/livro/o-livro-de-exemplo/111"
    assert second.title_found == "Outro Livro" and second.price == 9.99 and second.on_sale is False


def test_wook_search_without_results(wook, fixture_soup):
    soup = fixture_soup("wook", "no_results")

    assert wook._find_cards(soup) == []
    assert wook._parse_product_page(soup, "https://www.wook.pt/x") is None


def test_wook_isbn_search_goes_straight_to_the_product(wook, serve, fixture_html):
    serve(wook, {"/pesquisa?keyword=": fixture_html("wook", "product")})

    offer = wook.scrape_by_isbn(ISBN)

    assert offer.title_found == EXAMPLE_BOOK[0]
    assert wook.requested == [f"https://www.wook.pt/pesquisa?keyword={ISBN}"]


def test_wook_text_search_keeps_only_the_right_book(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "results")})

    offers = wook.search_by_text(*EXAMPLE_BOOK)

    assert [o.title_found for o in offers] == ["O Livro de Exemplo"]


def test_wook_text_search_finds_nothing(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "no_results")})

    assert wook.search_by_text(*EXAMPLE_BOOK) == []


def test_wook_text_search_landing_on_a_product_page(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "product")})

    offers = wook.search_by_text(*EXAMPLE_BOOK)

    assert [o.title_found for o in offers] == ["O Livro de Exemplo"]


# ================================================================== Bertrand

def test_bertrand_product_page(bertrand, fixture_soup):
    offer = bertrand._parse_product_page(fixture_soup("bertrand", "product"), "https://www.bertrand.pt/livro/x")

    assert (offer.title_found, offer.author_found) == EXAMPLE_BOOK
    assert offer.price == 12.5 and offer.pages == 312
    assert offer.on_sale is True and offer.status is Status.AVAILABLE
    assert offer.isbns_found == (ISBN,)


def test_bertrand_product_page_sold_out(bertrand, fixture_html):
    html = fixture_html("bertrand", "product").replace("Disponível", "Esgotado")

    offer = bertrand._parse_product_page(make_soup(html), "https://www.bertrand.pt/livro/x")

    assert offer.status is Status.UNAVAILABLE


def test_bertrand_results(bertrand, fixture_soup):
    cards = bertrand._find_cards(fixture_soup("bertrand", "results"))
    first, second = (bertrand._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == EXAMPLE_BOOK
    assert first.price == 12.5 and first.on_sale is True and first.status is Status.AVAILABLE
    assert first.link == "https://www.bertrand.pt/livro/o-livro-de-exemplo/111"
    assert second.status is Status.UNAVAILABLE and second.on_sale is False


def test_bertrand_search_without_results(bertrand, fixture_soup):
    assert bertrand._find_cards(fixture_soup("bertrand", "no_results")) == []


def test_bertrand_isbn_search_follows_the_first_result(bertrand, serve, fixture_html):
    serve(bertrand, {
        "/pesquisa/": fixture_html("bertrand", "results"),
        "/livro/": fixture_html("bertrand", "product"),
    })

    offer = bertrand.scrape_by_isbn(ISBN)

    assert offer.title_found == EXAMPLE_BOOK[0]
    assert bertrand.requested == [
        f"https://www.bertrand.pt/pesquisa/{ISBN}",
        "https://www.bertrand.pt/livro/o-livro-de-exemplo/111",
    ]


def test_bertrand_isbn_search_without_results(bertrand, serve, fixture_html):
    serve(bertrand, {"/pesquisa/": fixture_html("bertrand", "no_results")})

    assert bertrand.scrape_by_isbn(ISBN) is None


def test_bertrand_text_search(bertrand, serve, fixture_html):
    serve(bertrand, {"/pesquisa/": fixture_html("bertrand", "results")})

    offers = bertrand.search_by_text(*EXAMPLE_BOOK)

    assert [o.title_found for o in offers] == ["O Livro de Exemplo"]
    assert bertrand.requested[0].startswith("https://www.bertrand.pt/pesquisa/o+livro")   # spaces are '+'


# ================================================================== Almedina

def test_almedina_product_page(almedina, fixture_soup):
    offer = almedina._parse_product_page(fixture_soup("almedina", "product"), "https://www.almedina.net/x.html")

    assert (offer.title_found, offer.author_found) == EXAMPLE_BOOK
    assert offer.price == 12.5 and offer.pages == 312       # pages come from the details table
    assert offer.on_sale is True and offer.status is Status.AVAILABLE
    assert offer.isbns_found == (ISBN,)


def test_almedina_tells_product_pages_from_results_pages(almedina, fixture_soup):
    assert almedina._is_product_page(fixture_soup("almedina", "product")) is True
    assert almedina._is_product_page(fixture_soup("almedina", "results")) is False
    assert almedina._is_product_page(fixture_soup("almedina", "no_results")) is False


def test_almedina_results(almedina, fixture_soup):
    cards = almedina._find_cards(fixture_soup("almedina", "results"))
    first, second = (almedina._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == EXAMPLE_BOOK
    assert first.price == 12.5 and first.on_sale is True and first.status is Status.AVAILABLE
    assert first.link == "https://www.almedina.net/o-livro-de-exemplo.html"
    assert second.price == 9.99 and second.status is Status.UNAVAILABLE and second.on_sale is False


def test_almedina_isbn_search_goes_straight_to_the_product(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "product")})

    assert almedina.scrape_by_isbn(ISBN).title_found == EXAMPLE_BOOK[0]


def test_almedina_text_search(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "results")})

    offers = almedina.search_by_text(*EXAMPLE_BOOK)

    assert [o.title_found for o in offers] == ["O Livro de Exemplo"]


def test_almedina_text_search_without_results(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "no_results")})

    assert almedina.search_by_text(*EXAMPLE_BOOK) == []


# ================================================================== Fnac

def test_fnac_product_page(fnac, fixture_soup):
    offer = fnac._parse_product_page(fixture_soup("fnac", "product"), "https://www.fnac.pt/a111/x")

    assert (offer.title_found, offer.author_found) == EXAMPLE_BOOK
    assert offer.price == 12.5 and offer.pages == 312        # pages come from the properties list
    assert offer.on_sale is True and offer.status is Status.AVAILABLE
    assert offer.isbns_found == (ISBN,)


def test_fnac_results_skip_ebooks_and_marketplace(fnac, fixture_soup):
    cards = fnac._find_cards(fixture_soup("fnac", "results"))
    first, second = (fnac._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == EXAMPLE_BOOK
    assert first.price == 12.5 and first.on_sale is True and first.status is Status.AVAILABLE
    assert first.link == "https://www.fnac.pt/a111/O-Livro-de-Exemplo"
    assert second.author_found == "Rui Exemplo"               # author as plain text, without a link
    assert second.price == 9.99 and second.status is Status.UNAVAILABLE      # no "add to cart" button


def test_fnac_search_without_results(fnac, fixture_soup):
    assert fnac._find_cards(fixture_soup("fnac", "no_results")) == []


def test_fnac_marketplace_detection(fnac):
    assert fnac._is_marketplace("https://www.fnac.pt/mp123456/Livro")
    assert not fnac._is_marketplace("https://www.fnac.pt/a111/Livro")
    assert not fnac._is_marketplace("")


def test_fnac_isbn_search_follows_the_first_result(fnac, serve, fixture_html):
    serve(fnac, {
        "ResultList.aspx": fixture_html("fnac", "results"),
        "/a111/": fixture_html("fnac", "product"),
    })

    offer = fnac.scrape_by_isbn(ISBN)

    assert offer.title_found == EXAMPLE_BOOK[0]
    assert fnac.requested[1] == "https://www.fnac.pt/a111/O-Livro-de-Exemplo"


def test_fnac_isbn_search_landing_on_the_product_page(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "product")})

    assert fnac.scrape_by_isbn(ISBN).title_found == EXAMPLE_BOOK[0]
    assert len(fnac.requested) == 1


def test_fnac_isbn_search_without_results(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "no_results")})

    assert fnac.scrape_by_isbn(ISBN) is None


def test_fnac_does_not_follow_a_marketplace_product(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "results"), "/a111/": fixture_html("fnac", "product")})
    original_fetch = fnac._fetch
    fnac._fetch = lambda url: (original_fetch(url)[0], "https://www.fnac.pt/mp999/Livro") if "/a111/" in url \
        else original_fetch(url)

    assert fnac.scrape_by_isbn(ISBN) is None


def test_fnac_restricted_page_detection(fnac):
    assert fnac._is_restricted("<p>O acesso está temporariamente restrito</p>")
    assert fnac._is_restricted("Access is temporarily restricted")
    assert not fnac._is_restricted("<p>Resultados</p>")