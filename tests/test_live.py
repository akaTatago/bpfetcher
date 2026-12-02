"""Smoke test against the REAL stores. Skipped by default; run it with:  pytest -m live

It answers one question: do the selectors still work? A store that changes its HTML makes this
fail, and so does one that blocks your IP (the error says which). It does not cover Fnac, which
needs a visible browser and usually a CAPTCHA.
"""
import pytest

from bpfetcher.scrapers.almedina import AlmedinaScraper
from bpfetcher.scrapers.bertrand import BertrandScraper
from bpfetcher.scrapers.wook import WookScraper

pytestmark = pytest.mark.live


@pytest.mark.parametrize("scraper_class", [WookScraper, BertrandScraper, AlmedinaScraper])
def test_store_still_finds_a_famous_book(scraper_class):
    scraper = scraper_class()

    offers = scraper.search_by_text("Ensaio sobre a Cegueira", "José Saramago")

    assert offers, f"{scraper.store_name}: no valid result (HTML changed?)"
    assert any(o.price for o in offers), f"{scraper.store_name}: results without a price (HTML changed?)"
    assert all(o.link.startswith("https://") for o in offers)