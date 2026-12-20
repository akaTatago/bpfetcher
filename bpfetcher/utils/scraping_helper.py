import json
import math
import random
import re
import threading
import time
from urllib.parse import urlparse
from bpfetcher.errors import BlockedError, NetworkError

from bs4 import BeautifulSoup
from curl_cffi import requests
from unidecode import unidecode

AUTHOR_SEPARATOR = " e "
MIN_DELAY, MAX_DELAY = 2, 4
DEFAULT_DELAY = (MIN_DELAY, MAX_DELAY)
MAX_RETRIES = 2               # extra attempts after the first one
BACKOFF_SECONDS = 2           # base of the exponential wait between retries

_last_request = {}
_throttle_lock = threading.Lock()


def new_session():
    """One persistent curl_cffi session per store, so cookies are kept between requests."""
    return requests.Session(impersonate="chrome")


def _throttle(url, delay=DEFAULT_DELAY):
    domain = urlparse(url).netloc
    low, high = delay
    delay = random.uniform(low, high)
    with _throttle_lock:
        now = time.monotonic()
        start = max(now, _last_request.get(domain, 0) + delay)
        _last_request[domain] = start
    if start > now:
        time.sleep(start - now)


def _backoff(attempt, retry_after=None):
    delay = BACKOFF_SECONDS * 2 ** (attempt - 1) + random.uniform(0, 1)
    if retry_after and str(retry_after).isdigit():
        delay = max(delay, min(int(retry_after), 30))
    time.sleep(delay)


BLOCK_PAGE_TITLES = ("just a moment", "attention required", "access denied",
                     "pardon our interruption", "robot check", "verify you are human")
BLOCK_PAGE_MARKERS = ("captcha-delivery.com", "_cf_chl_opt")
MAX_BLOCK_PAGE_SIZE = 20_000   # a challenge page is tiny; a real store page is much bigger


def is_block_page(html, soup):
    """True if an HTTP 200 response is really an anti-bot challenge (Cloudflare, DataDome, Imperva...),
    so it is reported as 'Blocked' instead of being read as a book that does not exist."""
    if len(html) > MAX_BLOCK_PAGE_SIZE:
        return False
    title = soup.title.get_text(strip=True).lower() if soup.title else ""
    return title.startswith(BLOCK_PAGE_TITLES) or any(marker in html for marker in BLOCK_PAGE_MARKERS)


def get_soup(url, cookies=None, headers=None, session=None, delay=DEFAULT_DELAY):
    error = None
    retry_after = None
    attempt = 0

    while True:
        if attempt:
            _backoff(attempt, retry_after)
            retry_after = None

        try:
            _throttle(url, delay)
            if session is not None:
                response = session.get(url, cookies=cookies, headers=headers, timeout=15)
            else:
                response = requests.get(
                    url,
                    impersonate="chrome",
                    cookies=cookies,
                    headers=headers,
                    timeout=15
                )
        except Exception as e:
            error = NetworkError(f"{type(e).__name__} on {url}")
        else:
            status = response.status_code
            if status < 400:
                soup = BeautifulSoup(response.text, "lxml")
                if is_block_page(response.text, soup):
                    raise BlockedError(f"Anti-bot challenge page on {url}")
                return soup, response.url
            if status in (404, 410):
                return None, None
            if status in (401, 403):
                raise BlockedError(f"HTTP {status} on {url}", status=status)
            if status == 429:
                error = BlockedError(f"HTTP 429 (too many requests) on {url}", status=429)
                retry_after = response.headers.get("Retry-After")
            elif status >= 500:
                error = NetworkError(f"HTTP {status} on {url}")
            else:
                raise NetworkError(f"HTTP {status} on {url}")

        if attempt >= MAX_RETRIES:
            raise error
        attempt += 1

def clean_text(element):
    if element:
        return " ".join(element.get_text(separator=" ").split())
    return None

def has_text(element, needle):
    return needle.casefold() in (clean_text(element) or "").casefold()

def normalize_isbn(isbn):
    return isbn.replace('-', '').strip()

def normalize(text, keep_subtitle=False):
    """Lowercase, unaccented, punctuation-free version of a title or name, to compare or search with.

    By default the text is cut at the subtitle ("Title: Subtitle", "Title - Subtitle",
    "Title ou Other"), which is what we want for search queries. With keep_subtitle=True the
    subtitle is kept, so two different books of the same series do not look the same.
    Returns '' for empty text.
    """
    if not text:
        return ''

    text = re.sub(r'[\(\[].*?[\)\]]', '', text)

    if keep_subtitle:
        text = re.sub(r'\s[-–—]\s|[:–—]', ' ', text)
    else:
        text = re.split(r'\s[-–—]|:|\sou\s', text, maxsplit=1)[0]

    text = unidecode(text.strip().lower())
    text = re.sub(r'[^\w\s]', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def clean_price(element_or_text):
    """Price as a float from '12,50 €', '12.50' or '1.234,56 €'. None if the text is not a price."""
    if not element_or_text:
        return None

    text = element_or_text if isinstance(element_or_text, str) else element_or_text.text
    text = re.sub(r'€|EUR|\s', '', text, flags=re.IGNORECASE)

    if not re.fullmatch(r'-?[\d.,]+', text):
        return None

    if ',' in text and '.' in text:
        # The last separator is the decimal one: 1.234,56 (PT) or 1,234.56 (EN)
        if text.rfind(',') > text.rfind('.'):
            text = text.replace('.', '').replace(',', '.')
        else:
            text = text.replace(',', '')
    elif ',' in text:
        text = text.replace(',', '.') if text.count(',') == 1 else text.replace(',', '')
    elif re.fullmatch(r'-?\d{1,3}(\.\d{3})+', text):
        text = text.replace('.', '')  # 1.234 -> thousands separator

    try:
        return float(text)
    except ValueError:
        return None


def percent_off(price, old_price):
    """How much cheaper `price` is than `old_price`, in whole percent (a half rounds up).
    0 when there is no old price, or it is not higher than the price."""
    if not old_price or old_price <= price:
        return 0
    return math.floor(round((old_price - price) * 100 / old_price, 6) + 0.5)


def discount_percent(price, old_price_tag):
    """The discount of a book, in whole percent, from its price and the tag that shows the old (struck
    through) price, or None if the page has no such tag.

    0 for a book at its normal price; None when it cannot be told: no price, or an old price that is
    there but cannot be read (better an empty cell than a wrong 0%)."""
    if price is None:
        return None
    if old_price_tag is None:
        return 0
    old_price = clean_price(old_price_tag)
    if old_price is None:
        return None
    return percent_off(price, old_price)


def parse_int(value):
    try:
        return int(value) or None
    except (TypeError, ValueError):
        return None


def parse_jsonld_product(soup):
    for script in soup.find_all("script", type="application/ld+json"):
        if not script.string:
            continue
        try:
            parsed = json.loads(script.string)
        except json.JSONDecodeError:
            continue

        if isinstance(parsed, dict) and isinstance(parsed.get("@graph"), list):
            items = parsed["@graph"]
        elif isinstance(parsed, list):
            items = parsed
        else:
            items = [parsed]

        for item in items:
            if not isinstance(item, dict):
                continue
            types = item.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if "Product" in types or "Book" in types or "offers" in item:
                return item
    return None

def parse_jsonld_isbns(data):
    """Every ISBN/GTIN written in a JSON-LD product block, as strings (may be empty)."""
    values = []
    for key in ("isbn", "gtin13", "gtin"):
        value = data.get(key)
        values.extend(value if isinstance(value, list) else [value])
    return tuple(str(v) for v in values if v)

#join author names
def join_authors(names):
    return AUTHOR_SEPARATOR.join(n.strip() for n in names if n and n.strip())

#join authors of a json-ld block
def parse_authors(author_data):
    if not author_data:
        return ""
    if isinstance(author_data, (dict, str)):
        author_data = [author_data]

    return join_authors(
        a.get("name", "") if isinstance(a, dict) else str(a)
        for a in author_data
    )


AVAILABLE_SCHEMA_VALUES = {"InStock", "LimitedAvailability", "OnlineOnly"}


def is_available(availability_url):
    return (availability_url or "").rsplit("/", 1)[-1] in AVAILABLE_SCHEMA_VALUES

def parse_offer(data):
    offers = data.get("offers", {})
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if not isinstance(offers, dict):
        return None, ""

    price = clean_price(str(offers.get("price", "")))
    return price, offers.get("availability", "") or ""