"""Print what each store's parser extracts from the saved pages in tests/fixtures/.

    python tools/inspect_fixtures.py

Use it to write the asserts of tests/test_parsers.py after replacing a fixture with a real page,
and to check by eye that the values match what the page shows in the browser.
"""
import re
from pathlib import Path

from bs4 import BeautifulSoup

from bpfetcher.scrapers.almedina import AlmedinaScraper
from bpfetcher.scrapers.base_scraper import BaseScraper
from bpfetcher.scrapers.bertrand import BertrandScraper
from bpfetcher.scrapers.fnac import FnacScraper
from bpfetcher.scrapers.wook import WookScraper

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
HINTS = re.compile(r"dispon[ií]vel|esgotad|indispon[ií]vel|em stock|sem stock|adicionar ao cesto", re.I)


def fnac_scraper():
    scraper = object.__new__(FnacScraper)
    BaseScraper.__init__(scraper, "Fnac", "https://www.fnac.pt")
    return scraper


def soup_of(store, name):
    path = FIXTURES / store / f"{name}.html"
    if not path.exists():
        return None
    return BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")


def show(offer):
    if offer is None:
        return "None"
    return (f"title={offer.title_found!r} author={offer.author_found!r} price={offer.price} "
            f"pages={offer.pages} discount={offer.discount} status={offer.status.name} "
            f"isbns={offer.isbns_found} link={offer.link!r}")


def hints(soup):
    """Short snippets of visible text that talk about stock, to see how the store words it."""
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = " ".join(soup.get_text(" ").split())
    found = [text[max(0, m.start() - 40):m.end() + 40] for m in HINTS.finditer(text)]
    return found[:4]


def main():
    scrapers = {"wook": WookScraper(), "bertrand": BertrandScraper(),
                "almedina": AlmedinaScraper(), "fnac": fnac_scraper()}
    for store, scraper in scrapers.items():
        print(f"\n=================== {store}")

        soup = soup_of(store, "product")
        if soup is not None:
            print(f"[product] {show(scraper._parse_product_page(soup, 'https://example.test/product'))}")
            print(f"[product] stock hints: {hints(soup_of(store, 'product'))}")
            if store == "almedina":
                print(f"[product] _is_product_page={scraper._is_product_page(soup_of(store, 'product'))}")

        soup = soup_of(store, "results")
        if soup is not None:
            cards = scraper._find_cards(soup)
            print(f"[results] {len(cards)} cards")
            for index, card in enumerate(cards[:6]):
                print(f"  {index}: {show(scraper._parse_card(card))}")
            if len(cards) > 6:
                print(f"  ... {len(cards) - 6} more")
            if store == "almedina":
                print(f"[results] _is_product_page={scraper._is_product_page(soup)}")

        soup = soup_of(store, "no_results")
        if soup is not None:
            print(f"[no_results] cards={len(scraper._find_cards(soup))}")
            if store == "almedina":
                print(f"[no_results] _is_product_page={scraper._is_product_page(soup)}")


if __name__ == "__main__":
    main()