import re
import time
from abc import ABC, abstractmethod
from urllib.parse import urljoin
from unidecode import unidecode
from bpfetcher.errors import BlockedError
from bpfetcher.utils import ui
from bpfetcher.utils.scraping_helper import DEFAULT_DELAY, get_soup, new_session, normalize


class BaseScraper(ABC):

    requires_browser = False   # True for scrapers that drive a real browser (not thread-safe)
    MAX_UNMATCHES = 10         # stop reading a results page after this many non-matching cards

    MAX_FAILURES_IN_A_ROW = 3      # blocked/unreachable this many books in a row -> store is disabled
    REQUEST_DELAY = DEFAULT_DELAY  # (min, max) seconds between requests to the same domain
    FORBIDDEN_COOLDOWN = 60        # wait once after an HTTP 403 before retrying it

    # Words that, added to a title, only say which edition it is ("Dom Casmurro - Edição Especial")
    EDITION_MARKERS = {
        'edicao', 'volume', 'vol', 'bolso', 'capa', 'dura',
        'ilustrada', 'especial', 'comemorativa', 'definitiva', 'integral', 'unico'
    }
    # Words that, in the found title only, point to another book of a series ("Livro 2", "Box")
    SEQUEL_MARKERS = {'2', '3', '4', '5', 'ii', 'iii', 'iv', 'parte', 'pack', 'box', 'conjunto'}
    # Some stores name the books of a series "<Title> - <Series> - Livro 2"; this is the "Livro 2" part
    SERIES_VOLUME = re.compile(r'^livro \d+$')

    def __init__(self, store_name, base_url):
        self.store_name = store_name
        self.base_url = base_url
        self.interactive = True    # may ask the user for help (CAPTCHA, network change)
        self.failures_in_a_row = 0
        self.session = None
        self._forbidden_retry_used = False


    @abstractmethod
    def scrape_by_isbn(self, isbn):
        """Return a BookOffer, or None if the book is not found."""

    @abstractmethod
    def _parse_product_page(self, soup, url):
        """Build a BookOffer from an already fetched product page, or None."""

    @abstractmethod
    def _search_url(self, query):
        """URL of the results page for a text query."""

    @abstractmethod
    def _find_cards(self, soup):
        """The result cards (one per book) of a results page."""

    @abstractmethod
    def _parse_card(self, card):
        """Build a BookOffer from one result card, or None if it is incomplete."""

    def _text_queries(self, title, author):
        raw = f"{title} {author}".lower()
        return list(dict.fromkeys([raw, *self.normalized_queries(title, author)]))

    def _is_product_page(self, soup):
        return False

    def _fetch(self, url):
        try:
            return get_soup(url, session=self._http_session(), delay=self.REQUEST_DELAY)
        except BlockedError as error:
            if error.status != 403:
                raise
            if self._forbidden_retry_used:
                error.disable_store = True
                raise

            # One store-level cooldown per run: a transient rate limit gets a second chance;
            # a persistent block disables the store instead of retrying every remaining book.
            self._forbidden_retry_used = True
            ui.say(f"{self.store_name}: HTTP 403 on {url}. Waiting {self.FORBIDDEN_COOLDOWN}s before retrying...",
                   style="yellow")
            time.sleep(self.FORBIDDEN_COOLDOWN)
            try:
                return get_soup(url, session=self.session, delay=self.REQUEST_DELAY)
            except BlockedError as retry_error:
                if retry_error.status == 403:
                    retry_error.disable_store = True
                raise

    def _http_session(self):
        if self.session is None:
            self.session = new_session()
        return self.session


    def scrape_product_page(self, url):
        soup, final_url = self._fetch(url)
        return self._parse_product_page(soup, final_url) if soup else None

    def search_by_text(self, title, author):
        """Try each query in turn; the first one that gives at least one VALID result wins.
        A query whose cards are all different books does not stop the search."""
        for query in self._text_queries(title, author):
            soup, url = self._fetch(self._search_url(query))
            if not soup:
                continue

            if self._is_product_page(soup):
                offer = self._parse_product_page(soup, url)
                if offer:
                    return [offer]
                continue

            results = self._match_cards(self._find_cards(soup), title, author)
            if results:
                return results

        return []

    def _match_cards(self, cards, title, author):
        """The cards of a results page that really are the book we are looking for."""
        results = []
        unmatches = 0
        for card in cards:
            if unmatches >= self.MAX_UNMATCHES:
                break

            offer = self._parse_card(card)
            if offer and self._validate_match(title, author, offer.title_found, offer.author_found):
                results.append(offer)
            else:
                unmatches += 1

        return results

    # ----------------------------------------------------------------- helpers

    def absolute_url(self, href):
        return urljoin(self.base_url, href) if href else ""

    def normalized_queries(self, title, author):
        safe_title = normalize(title) or title
        safe_author = normalize(author) or author
        return [f"{safe_title} {safe_author}".lower(), safe_title.lower()]

    def close(self):
        if self.session is not None:
            self.session.close()
            self.session = None

    def _validate_match(self, search_title, search_author, found_title, found_author):
        n_author, f_author = normalize(search_author), normalize(found_author)

        if not n_author or not f_author or not normalize(found_title, keep_subtitle=True):
            return False

        n_author_words = n_author.split()
        f_author_words = f_author.split()
        author_match = (
            all(w in f_author_words for w in n_author_words) or
            all(w in n_author_words for w in f_author_words)
        )
        if not author_match:
            return False

        # "O Filho Dourado - Alvorada Vermelha - Livro 2" IS the book "O Filho Dourado": the number is
        # part of how the store names a book of a series, not a sign of another book
        if self._is_volume_of_series(search_title, found_title):
            return True

        raw_n_words = set(re.sub(r'[^\w\s]', ' ', unidecode(search_title.lower())).split())
        raw_f_words = set(re.sub(r'[^\w\s]', ' ', unidecode(found_title.lower())).split())

        if any(w in self.SEQUEL_MARKERS and w not in raw_n_words for w in raw_f_words):
            return False

        return self._same_title(search_title, found_title)

    @classmethod
    def _is_volume_of_series(cls, search_title, found_title):
        """Is found_title written "<Title> - <Series> - Livro N", with <Title> being what we searched?
        The first part is the book's own title; searching the series name must not match (it is
        the first part that has to be equal), and two parts ("Alvorada Vermelha - Livro 2") are
        not enough: that one is a sequel of the series we searched."""
        parts = re.split(r'\s+[-–—]\s+', found_title.strip())
        if len(parts) < 3 or not cls.SERIES_VOLUME.match(normalize(parts[-1], keep_subtitle=True)):
            return False

        return normalize(parts[0], keep_subtitle=True) == normalize(search_title, keep_subtitle=True)

    @classmethod
    def _same_title(cls, search_title, found_title):
        """Do both titles name the same book? Subtitles count: "Star Wars: Aftermath" is not
        "Star Wars: Lords of the Sith", and "O Senhor dos Anéis" is not "O Senhor dos Anéis - A Irmandade do Anel"."""
        n_full = normalize(search_title, keep_subtitle=True)
        f_full = normalize(found_title, keep_subtitle=True)

        if not n_full or not f_full:
            return False

        if n_full == f_full:
            return True

        # We search "Title: Subtitle" and the store only shows "Title"
        if f_full == normalize(search_title):
            return True

        # The store adds an edition note ("Edição Especial") or an alternative title ("... ou ...")
        n_words, f_words = n_full.split(), f_full.split()
        if len(f_words) > len(n_words) and f_words[:len(n_words)] == n_words:
            extra_words = f_words[len(n_words):]
            # "Title - Livro 1": some stores spell out that it is the first book of a series
            if extra_words == ['livro', '1']:
                return True
            return extra_words[0] == 'ou' or any(w in cls.EDITION_MARKERS for w in extra_words)

        return False

    # ----------------------------------------------------------------- health

    @property
    def disabled(self):
        return self.failures_in_a_row >= self.MAX_FAILURES_IN_A_ROW

    def record_failure(self):
        self.failures_in_a_row += 1

    def record_success(self):
        self.failures_in_a_row = 0

    def disable(self):
        self.failures_in_a_row = self.MAX_FAILURES_IN_A_ROW