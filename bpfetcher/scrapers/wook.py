import urllib.parse
from .base_scraper import BaseScraper
from bpfetcher.models import BookOffer, Status
from bpfetcher.utils.scraping_helper import (
    clean_text, clean_price, discount_percent, normalize_isbn, parse_jsonld_product
)


# Wook sells other things besides the paper book, with other prices: they are not what we are looking for
OTHER_FORMATS = ("/ebook/", "/audiolivro/")

# What a results card says in its stock line when only other sellers (the marketplace) have the book
MARKETPLACE_ONLY = "disponível"


class WookScraper(BaseScraper):
    def __init__(self):
        super().__init__("Wook", "https://www.wook.pt")

    def scrape_by_isbn(self, isbn):
        # Wook redirects an ISBN search straight to the product page
        return self.scrape_product_page(f"{self.base_url}/pesquisa?keyword={normalize_isbn(isbn)}")

    def _parse_product_page(self, soup, url):
        data = parse_jsonld_product(soup)
        if not data:
            return None

        right_flex = soup.find("div", class_="right d-flex flex-column")
        wook_sale = soup.find("div", class_="wook-container") or right_flex     # what Wook itself sells

        offer = BookOffer.from_jsonld(self.store_name, data, url)
        offer.discount = discount_percent(offer.price, soup.find("s", class_="text-red text-align-right"))
        offer.status = Status.from_bool(
            right_flex and right_flex.find("span", class_="price text-black text-align-right")
            and not self._is_sold_out(wook_sale)
        )
        return offer

    @staticmethod
    def _is_sold_out(wook_sale):
        """Wook keeps showing the price of a book it has no stock of, and replaces the buy button with
        "ESGOTADO OU NÃO DISPONÍVEL" (plus an alert to be told when it is back). A book that only other sellers
        have (the "MARKETPLACE" tab) is the same on Wook's own tab: Wook does not have it."""
        return "esgotado" in wook_sale.get_text(" ").lower()

    def _search_url(self, query):
        return f"{self.base_url}/pesquisa?keyword={urllib.parse.quote(query)}"

    @staticmethod
    def _all_cards(soup):
        return soup.find_all("li", class_="product d-flex")

    @staticmethod
    def _card_link(card):
        title_area = card.find("div", class_="title")
        link_tag = title_area.find("a", href=True) if title_area else None
        return link_tag["href"] if link_tag else ""

    def _find_cards(self, soup):
        # Wook lists ebooks and audiobooks among the books: other products, with other prices
        return [c for c in self._all_cards(soup) if not any(f in self._card_link(c) for f in OTHER_FORMATS)]

    @staticmethod
    def _card_availability(card):
        """The stock line of a results card ("EM STOCK", "ESGOTADO OU NÃO DISPONÍVEL", "DISPONÍVEL"...), lower case."""
        return (clean_text(card.find("div", class_="availability")) or "").casefold()

    def _is_product_page(self, soup):
        # With a single result Wook goes straight to the product page
        return not self._all_cards(soup)

    def _parse_card(self, card):
        title_area = card.find("div", class_="title")
        title_tag = title_area.find("span", class_="font-bold") if title_area else None
        link_tag = title_area.find("a", href=True) if title_area else None
        authors_area = card.find("div", class_="authors")
        author_tag = authors_area.find("a") if authors_area else None

        if not title_tag or not author_tag or not link_tag:
            return None

        price_tag = card.find("span", class_="pvp")
        price = clean_price(price_tag.find("span", class_="font-bold")) if price_tag else None

        availability = self._card_availability(card)
        if availability == MARKETPLACE_ONLY:
            price = None            # Wook has none: the price on the card is a seller's, not Wook's

        # A sold-out card does not show the crossed out price: its discount is unknown, not 0%
        old_price_tag = price_tag.find("s", class_="text-red") if price_tag else None
        discount = None if "esgotado" in availability else discount_percent(price, old_price_tag)

        return BookOffer(
            store=self.store_name,
            title_found=clean_text(title_tag),
            author_found=clean_text(author_tag),
            price=price,
            discount=discount,
            status=Status.from_bool(price and "esgotado" not in availability),
            link=self.absolute_url(link_tag["href"])
        )