"""Offline tests of each store's parser, against saved REAL pages (tests/fixtures/<store>/).

Every store has three pages: a product page, a list of results and a search without results.
When a store changes its HTML, replace the fixture with a fresh copy of the real page, run
`python tools/inspect_fixtures.py` to see what the parser extracts, and fix the parser (or these
values) until the tests pass again.

A few tests start with an `assert tag` on a piece of the real page ("probes"): they change that
piece to its "out of stock" form. If the store ever drops that element, the message says which
selector to look for again.
"""
import pytest

from bpfetcher.models import Status

from conftest import ISBN, make_soup

# The ISBN of the book in each product fixture (Bertrand's is the shared test ISBN)
WOOK_ISBN = "9789722378291"
BERTRAND_ISBN = ISBN
ALMEDINA_ISBN = "9789722378291"
FNAC_ISBN = "9789897832550"


# ================================================================== Wook  (Alvorada Vermelha, Pierce Brown)

def test_wook_product_page(wook, fixture_soup):
    offer = wook._parse_product_page(fixture_soup("wook", "product"), "https://www.wook.pt/livro/x")

    assert (offer.title_found, offer.author_found) == ("Alvorada Vermelha", "Pierce Brown")
    assert offer.price == 16.72 and offer.pages == 400
    assert offer.discount == 20                  # 16,72 € against the 20,90 € crossed out
    assert offer.status is Status.AVAILABLE
    assert offer.isbns_found == (WOOK_ISBN,)
    assert offer.link == "https://www.wook.pt/livro/x"


def test_wook_product_page_without_price_box_is_unavailable(wook, fixture_html):
    html = fixture_html("wook", "product").replace("price text-black text-align-right", "other")
    offer = wook._parse_product_page(make_soup(html), "https://www.wook.pt/livro/x")

    assert offer.status is Status.UNAVAILABLE


# Wook keeps the price on a book it has no stock of: only the "ESGOTADO OU NÃO DISPONÍVEL" text tells.
# product_unavailable (Belos Cavalos) and product_unavailable_2 (Heat 2) are sold out everywhere;
# product_marketplace_only (Filhos de Duna) is sold out at Wook but another seller has it (tab "MARKETPLACE(1)").
WOOK_SOLD_OUT = [
    ("product_unavailable", "Belos Cavalos", 17.60, "9789896412098"),
    ("product_unavailable_2", "Heat 2", 15.92, "9788491398073"),
    ("product_marketplace_only", "Filhos de Duna", 17.60, "9789897832550"),
]


@pytest.mark.parametrize("name, title, price, isbn", WOOK_SOLD_OUT)
def test_wook_sold_out_book_is_unavailable_even_though_the_price_is_shown(wook, fixture_soup, name, title, price, isbn):
    offer = wook._parse_product_page(fixture_soup("wook", name), "https://www.wook.pt/livro/x")

    assert offer.title_found == title and offer.isbns_found == (isbn,)
    assert offer.status is Status.UNAVAILABLE
    assert offer.price == price                  # the listed price is kept, as for any other store
    assert offer.discount == 20                  # and so is its crossed out price


@pytest.mark.parametrize("name", [n for n, *_ in WOOK_SOLD_OUT])
def test_wook_sold_out_text_is_what_decides(wook, fixture_html, name):
    html = fixture_html("wook", name)
    assert "ESGOTADO OU NÃO DISPONÍVEL" in html, "Wook changed the sold-out text: look for the new one in the page"

    offer = wook._parse_product_page(make_soup(html.replace("ESGOTADO OU NÃO DISPONÍVEL", "")), "https://www.wook.pt/x")

    assert offer.status is Status.AVAILABLE      # nothing else on the page says it is sold out


def test_wook_marketplace_tab_does_not_make_a_book_available(wook, fixture_html):
    html = fixture_html("wook", "product_marketplace_only")
    assert "MARKETPLACE(1)" in html, "Wook changed the marketplace tab"

    offer = wook._parse_product_page(make_soup(html), "https://www.wook.pt/livro/x")

    assert offer.status is Status.UNAVAILABLE


def test_wook_sold_out_text_is_also_found_without_the_wook_tab(wook, fixture_soup):
    """If Wook drops the "wook-container" block, the whole price column is searched instead."""
    soup = fixture_soup("wook", "product")
    for container in soup.find_all("div", class_="wook-container"):
        container["class"] = ["renamed"]                    # as if the page had never had it
    assert soup.find("div", class_="wook-container") is None
    soup.find("div", class_="right d-flex flex-column").append(make_soup("<span>Esgotado</span>").span)

    assert wook._parse_product_page(soup, "https://www.wook.pt/livro/x").status is Status.UNAVAILABLE


def test_wook_isbn_search_of_a_sold_out_book(wook, serve, fixture_html):
    serve(wook, {"/pesquisa?keyword=": fixture_html("wook", "product_unavailable")})

    offer = wook.scrape_by_isbn("9789896412098")

    assert offer.status is Status.UNAVAILABLE and offer.price == 17.60


def test_wook_results(wook, fixture_soup):
    cards = wook._find_cards(fixture_soup("wook", "results"))
    offers = [wook._parse_card(c) for c in cards]

    assert len(cards) == 4                      # the page has 6: two of them are ebooks
    assert [o.title_found for o in offers] == [
        "Alvorada Vermelha", "A Estrela do Amanhecer", "O Filho Dourado", "Alvorada Vermelha",
    ]
    assert all("/ebook/" not in o.link for o in offers)
    first, estrela, filho = offers[0], offers[1], offers[2]
    assert first.author_found == "Pierce Brown"
    assert first.price == 16.72 and first.discount == 20 and first.status is Status.AVAILABLE
    assert estrela.price == 18.32 and estrela.discount == 20
    assert first.link == "https://www.wook.pt/livro/alvorada-vermelha-pierce-brown/32925343"
    assert filho.status is Status.UNAVAILABLE and filho.price is None      # only marketplace sellers have it
    assert filho.discount is None                                          # no Wook price, so no discount


def test_wook_card_without_a_price_is_unavailable(wook, fixture_soup):
    card = wook._find_cards(fixture_soup("wook", "results"))[0]
    card.find("span", class_="pvp").decompose()

    offer = wook._parse_card(card)

    assert offer.price is None and offer.status is Status.UNAVAILABLE and offer.discount is None


def test_wook_card_without_a_crossed_out_price_is_at_its_normal_price(wook, fixture_soup):
    card = wook._find_cards(fixture_soup("wook", "results"))[0]
    card.find("span", class_="pvp").find("s").decompose()

    assert wook._parse_card(card).discount == 0


def test_wook_card_with_an_unreadable_crossed_out_price_has_an_unknown_discount(wook, fixture_soup):
    card = wook._find_cards(fixture_soup("wook", "results"))[0]
    card.find("span", class_="pvp").find("s").string = "desconto"

    assert wook._parse_card(card).discount is None


def test_wook_product_page_without_a_crossed_out_price_is_at_its_normal_price(wook, fixture_soup):
    soup = fixture_soup("wook", "product")
    for crossed_out in soup.find_all("s", class_="text-red"):
        crossed_out.decompose()

    assert wook._parse_product_page(soup, "https://www.wook.pt/livro/x").discount == 0


def test_wook_product_page_with_an_unreadable_crossed_out_price_has_an_unknown_discount(wook, fixture_soup):
    soup = fixture_soup("wook", "product")
    for crossed_out in soup.find_all("s", class_="text-red"):
        crossed_out.string = "preço de capa"

    assert wook._parse_product_page(soup, "https://www.wook.pt/livro/x").discount is None


# The stock line of a results card says what the card is about: "EM STOCK" (Wook has it), "ESGOTADO OU NÃO
# DISPONÍVEL" (sold out) or a bare "DISPONÍVEL" (only other sellers, the marketplace, have it: the price on the
# card is theirs, not Wook's). results_unavailable and results_marketplace are searches for a sold-out book and
# for one that only the marketplace has.
def test_wook_card_in_stock(wook, fixture_soup):
    card = wook._find_cards(fixture_soup("wook", "results"))[0]
    assert wook._card_availability(card) == "em stock", "Wook changed the stock line of the cards"

    offer = wook._parse_card(card)

    assert offer.status is Status.AVAILABLE and offer.price == 16.72


def test_wook_sold_out_card_is_unavailable_and_keeps_the_wook_price(wook, fixture_soup):
    card = wook._find_cards(fixture_soup("wook", "results_unavailable"))[0]
    assert wook._card_availability(card) == "esgotado ou não disponível", "Wook changed the stock line of the cards"

    offer = wook._parse_card(card)

    assert (offer.title_found, offer.status, offer.price) == ("Belos Cavalos", Status.UNAVAILABLE, 17.6)
    assert offer.discount is None                # a sold-out card does not show the crossed out price: unknown, not 0%


@pytest.mark.parametrize("page, index", [
    ("results", 2), ("results", 3), ("results_marketplace", 0), ("results_unavailable", 1),
])
def test_wook_card_only_in_the_marketplace_is_unavailable_without_a_price(wook, fixture_soup, page, index):
    card = wook._find_cards(fixture_soup("wook", page))[index]
    assert wook._card_availability(card) == "disponível", "Wook changed the stock line of the cards"

    offer = wook._parse_card(card)

    assert offer.status is Status.UNAVAILABLE and offer.price is None       # the price shown is a seller's
    assert offer.discount is None


@pytest.mark.parametrize("stock_line, status, price, discount", [
    ("EM STOCK", Status.AVAILABLE, 16.72, 20),
    ("ESGOTADO OU NÃO DISPONÍVEL", Status.UNAVAILABLE, 16.72, None),
    ("DISPONÍVEL", Status.UNAVAILABLE, None, None),
    ("Disponível em 3 dias", Status.AVAILABLE, 16.72, 20),      # any other wording is left as a book Wook has
    (None, Status.AVAILABLE, 16.72, 20),                        # no stock line at all: the price decides
])
def test_wook_card_stock_line_decides(wook, fixture_soup, stock_line, status, price, discount):
    card = wook._find_cards(fixture_soup("wook", "results"))[0]
    line = card.find("div", class_="availability")
    if stock_line is None:
        line.decompose()
    else:
        line.string = stock_line

    offer = wook._parse_card(card)

    assert (offer.status, offer.price, offer.discount) == (status, price, discount)


def test_wook_results_skip_audiobooks_too(wook, fixture_html):
    html = fixture_html("wook", "results_marketplace")
    assert "/audiolivro/" in html and "/ebook/" in html, "the page should mix an ebook and an audiobook with the book"

    cards = wook._find_cards(make_soup(html))

    assert [wook._card_link(c) for c in cards] == ["/livro/filhos-de-duna-frank-herbert/27162075"]


def test_wook_text_search_for_a_book_only_the_marketplace_has(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "results_marketplace")})

    offers = wook.search_by_text("Filhos de Duna", "Frank Herbert")

    # one row: not the ebook or the audiobook, and not available (Wook does not have it)
    assert [(o.title_found, o.status, o.price) for o in offers] == [("Filhos de Duna", Status.UNAVAILABLE, None)]


def test_wook_text_search_for_a_sold_out_book(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "results_unavailable")})

    offers = wook.search_by_text("Belos Cavalos", "Cormac McCarthy")

    assert [(o.status, o.price) for o in offers] == [(Status.UNAVAILABLE, 17.6), (Status.UNAVAILABLE, None)]


def test_wook_search_without_results(wook, fixture_soup):
    soup = fixture_soup("wook", "no_results")

    assert wook._find_cards(soup) == []
    assert wook._parse_product_page(soup, "https://www.wook.pt/x") is None


def test_wook_isbn_search_goes_straight_to_the_product(wook, serve, fixture_html):
    serve(wook, {"/pesquisa?keyword=": fixture_html("wook", "product")})

    offer = wook.scrape_by_isbn(WOOK_ISBN)

    assert offer.title_found == "Alvorada Vermelha"
    assert wook.requested == [f"https://www.wook.pt/pesquisa?keyword={WOOK_ISBN}"]


def test_wook_text_search_finds_the_right_book(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "results")})

    offers = wook.search_by_text("Alvorada Vermelha", "Pierce Brown")

    assert {o.title_found for o in offers} == {"Alvorada Vermelha"}     # not the sequels
    assert 16.72 in [o.price for o in offers]


def test_wook_text_search_skips_ebooks(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "results")})

    offers = wook.search_by_text("Alvorada Vermelha", "Pierce Brown")

    # the paper book and the other edition (which only marketplace sellers have), but not the 10.39 EUR ebook
    assert [(o.price, o.status) for o in offers] == [(16.72, Status.AVAILABLE), (None, Status.UNAVAILABLE)]
    assert all("/ebook/" not in o.link for o in offers)


WOOK_ONLY_EBOOKS = """
<html><body><ul>
  <li class="product d-flex">
    <div class="title"><a href="/ebook/alvorada-vermelha-brown-pierce/16286099"><span class="font-bold">Alvorada Vermelha</span></a></div>
    <div class="authors"><a href="/autor/pierce-brown">Pierce Brown</a></div>
    <span class="pvp"><span class="font-bold">10,39 €</span></span>
  </li>
</ul></body></html>
"""


def test_wook_results_with_only_ebooks_are_not_mistaken_for_a_product_page(wook, serve):
    serve(wook, {"/pesquisa": WOOK_ONLY_EBOOKS})

    assert wook._is_product_page(make_soup(WOOK_ONLY_EBOOKS)) is False
    assert wook.search_by_text("Alvorada Vermelha", "Pierce Brown") == []


def test_wook_text_search_finds_nothing(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "no_results")})

    assert wook.search_by_text("Alvorada Vermelha", "Pierce Brown") == []


def test_wook_text_search_landing_on_a_product_page(wook, serve, fixture_html):
    serve(wook, {"/pesquisa": fixture_html("wook", "product")})

    offers = wook.search_by_text("Alvorada Vermelha", "Pierce Brown")

    assert [o.title_found for o in offers] == ["Alvorada Vermelha"]


# ================================================================== Bertrand  (Meridiano de Sangue, Cormac McCarthy)

def test_bertrand_product_page(bertrand, fixture_soup):
    offer = bertrand._parse_product_page(fixture_soup("bertrand", "product"), "https://www.bertrand.pt/livro/x")

    assert (offer.title_found, offer.author_found) == ("Meridiano de Sangue", "Cormac McCarthy")
    assert offer.price == 16.0 and offer.pages == 352
    assert offer.discount == 20 and offer.status is Status.AVAILABLE      # 16,00 € against 20,00 €
    assert offer.isbns_found == (BERTRAND_ISBN,)


def test_bertrand_product_page_sold_out(bertrand, fixture_soup):
    soup = fixture_soup("bertrand", "product")
    stock = soup.find("span", class_="availability")
    assert stock, "no <span class='availability'> in the real page: the stock detection needs a new selector"
    stock.string = "Esgotado"

    offer = bertrand._parse_product_page(soup, "https://www.bertrand.pt/livro/x")

    assert offer.status is Status.UNAVAILABLE


def test_bertrand_results(bertrand, fixture_soup):
    cards = bertrand._find_cards(fixture_soup("bertrand", "results"))
    first, second = (bertrand._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == ("Meridiano de Sangue", "Cormac McCarthy")
    assert first.price == 16.0 and first.discount == 20 and first.status is Status.AVAILABLE
    assert first.link == "https://www.bertrand.pt/livro/meridiano-de-sangue-cormac-mccarthy/10017507"
    assert second.title_found == "Meridiano de Sangue ou o Crepúsculo Vermelho no Oeste"
    assert second.price == 16.15 and second.discount == 20 and second.status is Status.UNAVAILABLE      # 16,15 / 20,19


def test_bertrand_without_a_crossed_out_price_is_at_its_normal_price(bertrand, fixture_soup):
    soup = fixture_soup("bertrand", "product")
    soup.find("span", class_="old").decompose()
    card = bertrand._find_cards(fixture_soup("bertrand", "results"))[0]
    card.find("span", class_="pch__price-old").decompose()

    assert bertrand._parse_product_page(soup, "https://www.bertrand.pt/livro/x").discount == 0
    assert bertrand._parse_card(card).discount == 0


def test_bertrand_with_an_unreadable_crossed_out_price_has_an_unknown_discount(bertrand, fixture_soup):
    soup = fixture_soup("bertrand", "product")
    soup.find("span", class_="old").string = "antes"
    card = bertrand._find_cards(fixture_soup("bertrand", "results"))[0]
    card.find("span", class_="pch__price-old").string = "antes"

    assert bertrand._parse_product_page(soup, "https://www.bertrand.pt/livro/x").discount is None
    assert bertrand._parse_card(card).discount is None


def test_bertrand_search_without_results(bertrand, fixture_soup):
    assert bertrand._find_cards(fixture_soup("bertrand", "no_results")) == []


def test_bertrand_isbn_search_follows_the_first_result(bertrand, serve, fixture_html):
    serve(bertrand, {
        "/pesquisa/": fixture_html("bertrand", "results"),
        "/livro/": fixture_html("bertrand", "product"),
    })

    offer = bertrand.scrape_by_isbn(BERTRAND_ISBN)

    assert offer.title_found == "Meridiano de Sangue"
    assert bertrand.requested == [
        f"https://www.bertrand.pt/pesquisa/{BERTRAND_ISBN}",
        "https://www.bertrand.pt/livro/meridiano-de-sangue-cormac-mccarthy/10017507",
    ]


def test_bertrand_isbn_search_without_results(bertrand, serve, fixture_html):
    serve(bertrand, {"/pesquisa/": fixture_html("bertrand", "no_results")})

    assert bertrand.scrape_by_isbn(BERTRAND_ISBN) is None


def test_bertrand_text_search(bertrand, serve, fixture_html):
    serve(bertrand, {"/pesquisa/": fixture_html("bertrand", "results")})

    offers = bertrand.search_by_text("Meridiano de Sangue", "Cormac McCarthy")

    # the plain title and the same book with an alternative title ("... ou ...")
    assert [o.title_found for o in offers] == [
        "Meridiano de Sangue", "Meridiano de Sangue ou o Crepúsculo Vermelho no Oeste",
    ]
    assert bertrand.requested[0].startswith("https://www.bertrand.pt/pesquisa/meridiano+de+sangue")   # spaces are '+'


# ================================================================== Almedina  (Alvorada Vermelha - Livro 1, Pierce Brown)

def test_almedina_product_page(almedina, fixture_soup):
    offer = almedina._parse_product_page(fixture_soup("almedina", "product"), "https://www.almedina.net/x.html")

    assert (offer.title_found, offer.author_found) == ("Alvorada Vermelha - Livro 1", "Pierce Brown")
    assert offer.price == 18.82 and offer.pages == 400       # pages come from the details table
    assert offer.discount == 10 and offer.status is Status.AVAILABLE      # 18,82 € against 20,90 € (9.95%)
    assert offer.isbns_found == (ALMEDINA_ISBN,)


def test_almedina_unavailable_product_page(almedina, fixture_soup):
    url = "https://www.almedina.net/junior-plus-3-livro-do-aluno-1625131043.html"
    offer = almedina._parse_product_page(fixture_soup("almedina", "product_unavailable"), url)

    assert offer.title_found == "Junior Plus 3 Livro Do Aluno"
    assert offer.price == 14.35 and offer.discount == 0
    assert offer.status is Status.UNAVAILABLE
    assert offer.isbns_found == ("9782090354089",)
    assert offer.link == url


def test_almedina_product_page_out_of_stock(almedina, fixture_soup):
    soup = fixture_soup("almedina", "product")
    main = soup.find("div", class_="product-info-main")
    stock = main.find("div", class_="availability") if main else None
    assert stock, "no <div class='availability'> in the real page: the stock detection needs a new selector"
    stock.string = "Indisponível"

    offer = almedina._parse_product_page(soup, "https://www.almedina.net/x.html")

    assert offer.status is Status.UNAVAILABLE


def test_almedina_without_an_old_price_is_at_its_normal_price(almedina, fixture_soup):
    soup = fixture_soup("almedina", "product")
    soup.find("div", class_="product-info-main").find("span", class_="old-price").decompose()
    card = almedina._find_cards(fixture_soup("almedina", "results"))[0]
    card.find("span", class_="old-price").decompose()

    assert almedina._parse_product_page(soup, "https://www.almedina.net/x.html").discount == 0
    assert almedina._parse_card(card).discount == 0


def test_almedina_with_an_unreadable_old_price_has_an_unknown_discount(almedina, fixture_soup):
    soup = fixture_soup("almedina", "product")
    soup.find("div", class_="product-info-main").find("span", class_="old-price").find("span", class_="price").string = "?"
    card = almedina._find_cards(fixture_soup("almedina", "results"))[0]
    card.find("span", class_="old-price").string = "Preço Normal"       # the box is there, the price is not

    assert almedina._parse_product_page(soup, "https://www.almedina.net/x.html").discount is None
    assert almedina._parse_card(card).discount is None


def test_almedina_tells_product_pages_from_results_pages(almedina, fixture_soup):
    assert almedina._is_product_page(fixture_soup("almedina", "product")) is True
    assert almedina._is_product_page(fixture_soup("almedina", "results")) is False
    assert almedina._is_product_page(fixture_soup("almedina", "no_results")) is False


def test_almedina_results(almedina, fixture_soup):
    cards = almedina._find_cards(fixture_soup("almedina", "results"))
    offers = [almedina._parse_card(c) for c in cards]

    assert len(cards) == 3
    assert [o.title_found for o in offers] == [
        "A Estrela do Amanhecer - Alvorada Vermelha - Livro 3",
        "Alvorada Vermelha - Livro 1",
        "O Filho Dourado - Alvorada Vermelha - Livro 2",
    ]
    assert {o.author_found for o in offers} == {"Pierce Brown"}
    assert [o.price for o in offers] == [20.61, 18.82, 18.82]
    assert [o.discount for o in offers] == [10, 10, 10]                   # 20,61 / 22,90 and 18,82 / 20,90
    assert all(o.status is Status.AVAILABLE for o in offers)
    assert offers[1].link == "https://www.almedina.net/alvorada-vermelha-1766023266.html"


def test_almedina_card_without_the_buy_button_is_unavailable(almedina, fixture_soup):
    card = almedina._find_cards(fixture_soup("almedina", "results"))[0]
    button = card.find("button", class_="tocart")
    assert button, "no <button class='tocart'> in a real result card: the stock detection needs a new selector"
    button.find_parent("form").decompose()

    assert almedina._parse_card(card).status is Status.UNAVAILABLE


def test_almedina_card_with_an_unavailable_button_is_unavailable(almedina, fixture_soup):
    card = almedina._find_cards(fixture_soup("almedina", "results"))[0]
    button = card.find("button", class_="tocart")
    assert button, "no <button class='tocart'> in a real result card: the stock detection needs a new selector"
    button.string = "Indisponível"

    assert almedina._parse_card(card).status is Status.UNAVAILABLE


def test_almedina_isbn_search_goes_straight_to_the_product(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "product")})

    assert almedina.scrape_by_isbn(ALMEDINA_ISBN).title_found == "Alvorada Vermelha - Livro 1"


def test_almedina_text_search(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "results")})

    # Almedina writes the book as "Alvorada Vermelha - Livro 1"; books 2 and 3 of the series must not match
    offers = almedina.search_by_text("Alvorada Vermelha", "Pierce Brown")

    assert [o.title_found for o in offers] == ["Alvorada Vermelha - Livro 1"]
    assert offers[0].price == 18.82


def test_almedina_text_search_for_a_later_book_of_the_series(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "results")})

    # Almedina writes it "O Filho Dourado - Alvorada Vermelha - Livro 2": the number does not make it another book
    offers = almedina.search_by_text("O Filho Dourado", "Pierce Brown")

    assert [o.title_found for o in offers] == ["O Filho Dourado - Alvorada Vermelha - Livro 2"]
    assert offers[0].price == 18.82


def test_almedina_text_search_without_results(almedina, serve, fixture_html):
    serve(almedina, {"/catalogsearch/result/": fixture_html("almedina", "no_results")})

    assert almedina.search_by_text("Alvorada Vermelha", "Pierce Brown") == []


# ================================================================== Fnac  (Filhos de Duna, Frank Herbert)

# A tiny hand-written results page with the kinds of listing the real one mixes together
FNAC_CARDS = """
<html><body>
  <article class="Article-itemGroup">
    <a class="Article-title" href="/mp123456/Livro-Um">Livro Um</a>
    <p class="Article-descSub"><a href="/autor/x">Ana Exemplo</a></p>
    <div class="blocPriceBorder">Preço base <span class="price">7,00 €</span></div>
  </article>
  <article class="Article-itemGroup Article-itemGroup--subPE">
    <a class="Article-title" href="/a1/Livro-Um-ebook">Livro Um (ebook)</a>
    <p class="Article-descSub"><a href="/autor/x">Ana Exemplo</a></p>
  </article>
  <article class="Article-itemGroup">
    <a class="Article-title" href="/a1/Livro-Um">Livro Um</a>
    <p class="Article-descSub"><a href="/autor/x">Ana Exemplo</a></p>
    <div class="blocPriceBorder">Preço base <span class="price">12,50 €</span></div>
    <span class="oldPrice">15,00 €</span>
    <button class="js-ProductBuy-add">Adicionar ao cesto</button>
  </article>
  <article class="Article-itemGroup Article-itemGroup--subPT hidden" data-automation-id="associated-product-block">
    <a href="javascript:void(0)">Ver o produto</a>
    <div class="Mp-seller">Vendido por Alguém. Estado: Segunda-mão</div>
  </article>
  <article class="Article-itemGroup">
    <a class="Article-title" href="/a2/Livro-Dois">Livro Dois</a>
    <p class="Article-descSub">Rui Exemplo</p>
    <div class="blocPriceBorder">Preço base <span class="price">9,99 €</span></div>
  </article>
</body></html>
"""


def test_fnac_product_page(fnac, fixture_soup):
    offer = fnac._parse_product_page(fixture_soup("fnac", "product"), "https://www.fnac.pt/a1/x")

    assert (offer.title_found, offer.author_found) == ("Filhos de Duna", "Frank Herbert")
    assert offer.price == 22.0 and offer.pages == 492
    assert offer.discount == 0 and offer.status is Status.AVAILABLE       # nothing crossed out
    assert offer.isbns_found == (FNAC_ISBN,)


def test_fnac_results(fnac, fixture_soup):
    cards = fnac._find_cards(fixture_soup("fnac", "results"))
    offers = [fnac._parse_card(c) for c in cards]

    # the page mixes books with marketplace listings, an ebook sub-card and hidden second-hand sub-offers:
    # none of those may be left in, and every card that is left must be readable
    assert not any("Article-itemGroup--sub" in " ".join(c.get("class", [])) for c in cards)
    assert not any("/mp" in (c.find("a", class_="Article-title") or {}).get("href", "") for c in cards)
    assert None not in offers[:5]
    first, dune, imperador = offers[0], offers[2], offers[3]
    assert (first.title_found, first.author_found) == ("Filhos de Duna", "Frank Herbert")
    assert first.price == 22.0 and first.discount == 0 and first.status is Status.AVAILABLE
    assert first.link == "https://www.fnac.pt/Filhos-de-Duna-Frank-Herbert/a10085158"
    assert dune.title_found == "Dune" and dune.price == 14.29
    assert imperador.author_found == "Frank Herbert e Elsa T. S. Vieira"      # two authors


def test_fnac_results_skip_ebooks_marketplace_and_second_hand_sub_offers(fnac):
    cards = fnac._find_cards(make_soup(FNAC_CARDS))
    first, second = (fnac._parse_card(c) for c in cards)

    assert len(cards) == 2
    assert (first.title_found, first.author_found) == ("Livro Um", "Ana Exemplo")
    assert first.price == 12.5 and first.discount == 17 and first.status is Status.AVAILABLE     # 12,50 / 15,00
    assert first.link == "https://www.fnac.pt/a1/Livro-Um"
    assert second.author_found == "Rui Exemplo"               # author as plain text, without a link
    assert second.price == 9.99 and second.status is Status.UNAVAILABLE      # no "add to cart" button
    assert second.discount == 0                                              # nothing crossed out


def active_price_box(soup):
    return next(box for box in soup.find_all("div", class_="f-faPriceBox__radioWrapper") if box.find(class_="checked"))


def test_fnac_product_page_with_a_crossed_out_price(fnac, fixture_soup):
    soup = fixture_soup("fnac", "product")
    active_price_box(soup).append(make_soup('<strong class="f-faPriceBox__price--striked">25 €</strong>').strong)

    offer = fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x")

    assert offer.price == 22.0 and offer.discount == 12                    # 22 / 25


def test_fnac_ignores_a_crossed_out_price_of_the_offer_that_is_not_selected(fnac, fixture_soup):
    """The member price (Preço Aderente) is another offer: it does not change the price of the standard one."""
    soup = fixture_soup("fnac", "product")
    member_box = next(b for b in soup.find_all("div", class_="f-faPriceBox__radioWrapper") if not b.find(class_="checked"))
    member_box.append(make_soup('<strong class="f-faPriceBox__price--striked">25 €</strong>').strong)

    assert fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x").discount == 0


def test_fnac_with_an_unreadable_crossed_out_price_has_an_unknown_discount(fnac, fixture_soup):
    soup = fixture_soup("fnac", "product")
    active_price_box(soup).append(make_soup('<strong class="f-faPriceBox__price--striked">antes</strong>').strong)

    assert fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x").discount is None


def test_fnac_page_without_price_boxes_looks_for_a_crossed_out_price_anywhere(fnac, fixture_soup):
    soup = fixture_soup("fnac", "product")
    for box in soup.find_all("div", class_="f-faPriceBox__radioWrapper"):
        box.decompose()
    assert fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x").discount == 0       # nothing crossed out

    soup.body.append(make_soup('<strong class="f-faPriceBox__price--striked">25 €</strong>').strong)

    assert fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x").discount == 12


def test_fnac_member_discount_label_is_not_a_discount_of_the_price_we_report(fnac, fixture_soup):
    """"10% Desconto Aderente" belongs to the member price; the Price column is the standard one."""
    soup = fixture_soup("fnac", "product")
    assert "Desconto Aderente" in soup.get_text(), "Fnac changed the member discount label"

    assert fnac._parse_product_page(soup, "https://www.fnac.pt/a1/x").discount == 0


def test_fnac_search_without_results(fnac, fixture_soup):
    assert fnac._find_cards(fixture_soup("fnac", "no_results")) == []


def test_fnac_marketplace_detection(fnac):
    assert fnac._is_marketplace("https://www.fnac.pt/mp123456/Livro")
    assert not fnac._is_marketplace("https://www.fnac.pt/Livro/a111")
    assert not fnac._is_marketplace("")


def test_fnac_isbn_search_follows_the_first_result(fnac, serve, fixture_html):
    serve(fnac, {
        "ResultList.aspx": fixture_html("fnac", "results"),
        "/a10085158": fixture_html("fnac", "product"),
    })

    offer = fnac.scrape_by_isbn(FNAC_ISBN)

    assert offer.title_found == "Filhos de Duna"
    assert fnac.requested[1] == "https://www.fnac.pt/Filhos-de-Duna-Frank-Herbert/a10085158"


def test_fnac_isbn_search_skips_marketplace_and_ebook_listings(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": FNAC_CARDS, "/a1/Livro-Um": fixture_html("fnac", "product")})

    offer = fnac.scrape_by_isbn(FNAC_ISBN)

    assert offer is not None
    assert fnac.requested[1] == "https://www.fnac.pt/a1/Livro-Um"       # not the /mp123456/ listing that comes first


def test_fnac_isbn_search_landing_on_the_product_page(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "product")})

    assert fnac.scrape_by_isbn(FNAC_ISBN).title_found == "Filhos de Duna"
    assert len(fnac.requested) == 1


def test_fnac_isbn_search_without_results(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "no_results")})

    assert fnac.scrape_by_isbn(FNAC_ISBN) is None


def test_fnac_does_not_follow_a_marketplace_product(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "results"), "/a10085158": fixture_html("fnac", "product")})
    original_fetch = fnac._fetch
    fnac._fetch = lambda url: (original_fetch(url)[0], "https://www.fnac.pt/mp999/Livro") if "/a10085158" in url \
        else original_fetch(url)

    assert fnac.scrape_by_isbn(FNAC_ISBN) is None
    assert len(fnac.requested) == 2           # it did open the first result, and then refused it


def test_fnac_text_search(fnac, serve, fixture_html):
    serve(fnac, {"ResultList.aspx": fixture_html("fnac", "results")})

    offers = fnac.search_by_text("Filhos de Duna", "Frank Herbert")

    assert offers[0].title_found == "Filhos de Duna"
    assert "Dune" not in [o.title_found for o in offers]        # a different book of the same author


def test_fnac_restricted_page_detection(fnac):
    assert fnac._is_restricted("<p>O acesso está temporariamente restrito</p>")
    assert fnac._is_restricted("Access is temporarily restricted")
    assert not fnac._is_restricted("<p>Resultados</p>")