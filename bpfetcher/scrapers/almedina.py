import urllib.parse
from .base_scraper import BaseScraper
from bpfetcher.models import BookOffer, Status
from bpfetcher.utils.scraping_helper import (
    clean_text, clean_price, discount_percent, normalize_isbn, has_text,
    parse_jsonld_product, parse_int
)


class AlmedinaScraper(BaseScraper):
    def __init__(self):
        super().__init__("Almedina", "https://www.almedina.net")

    def scrape_by_isbn(self, isbn):
        # Almedina redirects an ISBN search straight to the product page
        return self.scrape_product_page(f"{self.base_url}/catalogsearch/result/?q={normalize_isbn(isbn)}")

    def _parse_product_page(self, soup, url):
        data = parse_jsonld_product(soup)
        if not data:
            return None

        prod = soup.find("div", class_="product-info-main")
        price_area = prod.find("div", class_="price-box") if prod else None
        availability_tag = prod.find("div", class_="availability") if prod else None

        offer = BookOffer.from_jsonld(self.store_name, data, url)
        offer.discount = discount_percent(offer.price, self._old_price_tag(price_area))
        offer.status = Status.from_bool(not has_text(availability_tag, "Indisponível"))

        if prod:
            for row in prod.find_all("tr"):
                th, td = row.find("th"), row.find("td")
                if th and td and "páginas" in clean_text(th).lower():
                    offer.pages = parse_int(clean_text(td)) or offer.pages
                    break

        return offer

    @staticmethod
    def _old_price_tag(price_area):
        """The old ("Preço Normal") price of a price box, or None if the box has none. If the box is there but
        its price is not, the box itself is returned: its text is not a price, so the discount is unknown."""
        old_box = price_area.find("span", class_="old-price") if price_area else None
        return (old_box.find("span", class_="price") or old_box) if old_box else None

    def _search_url(self, query):
        return f"{self.base_url}/catalogsearch/result/?q={urllib.parse.quote(query)}"

    def _find_cards(self, soup):
        return soup.find_all("li", class_="product-item")

    def _is_product_page(self, soup):
        # Results pages have a filter sidebar; product pages do not (even though
        # they also contain "product-item" cards for related books).
        return not soup.find("div", class_="sidebar")

    def _parse_card(self, card):
        info = card.find("div", class_="product-item-details")
        if not info:
            return None

        title_tag = info.find("strong", class_="product-item-name")
        author_tag = info.find("div", class_="product-author-name")
        link_tag = info.find("a", href=True)

        if not title_tag or not author_tag or not link_tag:
            return None

        price_area = card.find("div", class_="price-box")

        # A card that can be bought has the "Adicionar ao Carrinho" button; one that cannot has no
        # button (or one that says "Indisponível"). Not the `disabled` attribute: Magento renders
        # every button disabled and turns it on with JavaScript.
        inner = card.find("div", class_="product-item-inner")
        buy_button = inner.find("button", class_="tocart") if inner else None

        price = clean_price(price_area.find("span", class_="price")) if price_area else None

        return BookOffer(
            store=self.store_name,
            title_found=clean_text(title_tag),
            author_found=clean_text(author_tag),
            price=price,
            discount=discount_percent(price, self._old_price_tag(price_area)),
            status=Status.from_bool(bool(buy_button) and not has_text(buy_button, "Indisponível")),
            link=self.absolute_url(link_tag["href"])
        )