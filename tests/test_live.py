"""Smoke test against the REAL stores. Skipped by default; run it with:  pytest -m live

It answers one question: do the selectors still work? A store that changes its HTML makes this
fail. A store that blocks our IP is skipped instead, because the page could not be checked.
It does not cover Fnac, which needs a visible browser and usually a CAPTCHA.
"""
import pytest

from bpfetcher.errors import BlockedError, NetworkError
from bpfetcher.scrapers.almedina import AlmedinaScraper
from bpfetcher.scrapers.bertrand import BertrandScraper
from bpfetcher.scrapers.wook import WookScraper

pytestmark = pytest.mark.live


def _is_blocked(error):
    # BlockedError covers 401/403/429 and challenge pages. Some WAFs answer 405 to datacenter IPs
    # (Almedina does this on GitHub's runners), which get_soup reports as NetworkError.
    return isinstance(error, BlockedError) or str(error).startswith("HTTP 405 ")


@pytest.mark.parametrize("scraper_class", [WookScraper, BertrandScraper, AlmedinaScraper])
def test_store_still_finds_a_famous_book(scraper_class):
    scraper = scraper_class()

    try:
        offers = scraper.search_by_text("Ensaio sobre a Cegueira", "José Saramago")
    except (BlockedError, NetworkError) as error:
        if _is_blocked(error):
            pytest.skip(f"{scraper.store_name}: store blocked this IP ({error})")
        raise
    finally:
        scraper.close()

    assert offers, f"{scraper.store_name}: no valid result (HTML changed?)"
    assert any(o.price for o in offers), f"{scraper.store_name}: results without a price (HTML changed?)"
    assert all(o.link.startswith("https://") for o in offers)