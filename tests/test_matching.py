import pytest
from bs4 import BeautifulSoup

from bpfetcher.models import BookOffer, Status
from bpfetcher.scrapers.base_scraper import BaseScraper


class Scraper(BaseScraper):
    """The smallest scraper that can be created: only the matching rules are under test here."""

    def __init__(self, queries=("q1", "q2"), cards_by_query=None):
        super().__init__("Test", "https://store.test")
        self.queries = list(queries)
        self.cards_by_query = cards_by_query or {}
        self.asked = []

    def scrape_by_isbn(self, isbn): return None
    def _parse_product_page(self, soup, url): return None
    def _search_url(self, query): return query
    def _text_queries(self, title, author): return self.queries

    def _fetch(self, url):
        self.asked.append(url)
        return BeautifulSoup("<html><body></body></html>", "lxml"), url

    def _find_cards(self, soup): return self.cards_by_query[self.asked[-1]]
    def _parse_card(self, card): return card


def offer(title, author="Some Author"):
    return BookOffer("Test", title, author, price=10.0, status=Status.AVAILABLE)


# ------------------------------------------------------------------ _validate_match

MATCHES = [
    # (searched title, searched author, found title, found author, should match)
    ("Star Wars: Aftermath", "Chuck Wendig", "Star Wars: Aftermath", "Chuck Wendig", True),
    ("Star Wars: Aftermath", "Timothy Zahn", "Star Wars: Lords of the Sith", "Timothy Zahn", False),
    ("O Senhor dos Anéis", "J.R.R. Tolkien", "O Senhor dos Anéis - A Irmandade do Anel", "J.R.R. Tolkien", False),
    ("Sapiens: Uma Breve História da Humanidade", "Yuval Noah Harari", "Sapiens", "Yuval Noah Harari", True),
    ("Dune Messiah", "Frank Herbert", "Dune", "Frank Herbert", False),
    ("Dune", "Frank Herbert", "Dune Messiah", "Frank Herbert", False),
    ("Farmacia do Espirito (Edicao Compacta)", "Osho", "Farmácia do Espírito - Edição Compacta", "Osho", True),
    ("Dom Casmurro", "Machado de Assis", "Dom Casmurro - Edição Especial", "Machado de Assis", True),
    ("Meridiano de Sangue", "Cormac McCarthy", "Meridiano de Sangue ou o Rubor do Poente", "Cormac McCarthy", True),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha", "Pierce Brown", True),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha 2", "Pierce Brown", False),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha - Pack", "Pierce Brown", False),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha - Edição Especial Box", "Pierce Brown", False),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha - Livro 1", "Pierce Brown", True),
    ("Alvorada Vermelha", "Pierce Brown", "Alvorada Vermelha - Livro 2", "Pierce Brown", False),
    ("Harry Potter", "J.K. Rowling", "Harry Potter - Livro 1", "J.K. Rowling", True),
    ("Harry Potter", "J.K. Rowling", "Harry Potter e a Câmara Secreta - Livro 2", "J.K. Rowling", False),
    ("O Homem", "Autor X", "O Homem que Escreveu um Livro", "Autor X", False),
    # "<Title> - <Series> - Livro N": the book is the first part, whatever the number
    ("O Filho Dourado", "Pierce Brown", "O Filho Dourado - Alvorada Vermelha - Livro 2", "Pierce Brown", True),
    ("A Estrela do Amanhecer", "Pierce Brown", "A Estrela do Amanhecer – Alvorada Vermelha – Livro 3", "Pierce Brown", True),
    ("Harry Potter e a Câmara Secreta", "J.K. Rowling", "Harry Potter e a Câmara Secreta - Harry Potter - Livro 2",
     "J.K. Rowling", True),
    ("Alvorada Vermelha", "Pierce Brown", "O Filho Dourado - Alvorada Vermelha - Livro 2", "Pierce Brown", False),
    ("Alvorada Vermelha", "Pierce Brown", "A Estrela do Amanhecer - Alvorada Vermelha - Livro 3", "Pierce Brown", False),
    ("Harry Potter", "J.K. Rowling", "Harry Potter e a Câmara Secreta - Harry Potter - Livro 2", "J.K. Rowling", False),
    ("O Filho Dourado", "Pierce Brown", "O Filho Dourado - Alvorada Vermelha - Livro 2", "Outra Pessoa", False),
    ("O Filho Dourado", "Pierce Brown", "O Filho Dourado - Alvorada Vermelha - Pack", "Pierce Brown", False),
    ("A Natureza da Mordida", "Carla Madeira", "A Natureza da Mordida", "Outra Pessoa", False),
    ("A Natureza da Mordida", "Carla Madeira", "A Natureza da Mordida", "", False),
    ("Living A Sustainable Lifestyle For Our Children'S Children", "Willow Lisa Houser",
     "Living a Sustainable Lifestyle for Our Children's Children", "Willow Lisa Houser", True),
]


@pytest.mark.parametrize("search_title, search_author, found_title, found_author, expected", MATCHES)
def test_validate_match(search_title, search_author, found_title, found_author, expected):
    scraper = Scraper()

    assert scraper._validate_match(search_title, search_author, found_title, found_author) is expected


def test_author_may_be_written_partially_or_reversed_in_words():
    scraper = Scraper()

    assert scraper._validate_match("Dom Casmurro", "Machado de Assis", "Dom Casmurro", "Assis Machado de")
    assert scraper._validate_match("Dom Casmurro", "Machado", "Dom Casmurro", "Joaquim Maria Machado de Assis")


# ------------------------------------------------------------------ search_by_text

def test_a_query_whose_cards_do_not_match_does_not_stop_the_search():
    scraper = Scraper(cards_by_query={
        "q1": [offer("Wrong Book")],
        "q2": [offer("Right Book")],
    })

    results = scraper.search_by_text("Right Book", "Some Author")

    assert [o.title_found for o in results] == ["Right Book"]
    assert scraper.asked == ["q1", "q2"]


def test_search_stops_at_the_first_query_with_a_valid_result():
    scraper = Scraper(cards_by_query={"q1": [offer("Right Book")], "q2": [offer("Right Book")]})

    results = scraper.search_by_text("Right Book", "Some Author")

    assert len(results) == 1
    assert scraper.asked == ["q1"]


def test_search_returns_every_valid_edition_and_discards_the_rest():
    scraper = Scraper(cards_by_query={"q1": [offer("Right Book"), offer("Other"), offer("Right Book")], "q2": []})

    results = scraper.search_by_text("Right Book", "Some Author")

    assert len(results) == 2


def test_no_valid_result_in_any_query():
    scraper = Scraper(cards_by_query={"q1": [offer("Wrong")], "q2": []})

    assert scraper.search_by_text("Right Book", "Some Author") == []
    assert scraper.asked == ["q1", "q2"]


def test_cards_that_cannot_be_parsed_are_ignored():
    scraper = Scraper(cards_by_query={"q1": [None, offer("Right Book")], "q2": []})

    assert len(scraper.search_by_text("Right Book", "Some Author")) == 1


def test_a_results_page_is_read_only_up_to_max_unmatches():
    cards = [offer(f"Wrong {i}") for i in range(BaseScraper.MAX_UNMATCHES)] + [offer("Right Book")]
    scraper = Scraper(cards_by_query={"q1": cards, "q2": []})

    assert scraper.search_by_text("Right Book", "Some Author") == []


def test_default_queries_are_raw_then_normalized_without_duplicates():
    scraper = Scraper()

    queries = BaseScraper._text_queries(scraper, "Star Wars: Aftermath", "Chuck Wendig")

    assert queries == ["star wars: aftermath chuck wendig", "star wars chuck wendig", "star wars"]
    assert BaseScraper._text_queries(scraper, "Dune", "Frank Herbert") == ["dune frank herbert", "dune"]


# ------------------------------------------------------------------ store health

def test_a_store_is_disabled_after_three_failures_in_a_row():
    scraper = Scraper()

    scraper.record_failure()
    scraper.record_failure()
    assert not scraper.disabled

    scraper.record_failure()
    assert scraper.disabled

    scraper.record_success()
    assert not scraper.disabled