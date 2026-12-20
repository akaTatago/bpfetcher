"""Save a store page exactly as BPFetcher receives it, to use as a test fixture.

    python tools/save_fixture.py wook product "https://www.wook.pt/pesquisa?keyword=9789896411886"

store: wook, bertrand or almedina (Fnac is saved by hand, see the guide)
name:  product, product_unavailable, results or no_results
"""
import sys
from pathlib import Path

from bpfetcher.errors import BlockedError, NetworkError
from bpfetcher.utils.scraping_helper import get_soup

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
STORES = ("wook", "bertrand", "almedina")
NAMES = ("product", "product_unavailable", "results", "no_results")


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in STORES or sys.argv[2] not in NAMES:
        sys.exit(__doc__)
    store, name, url = sys.argv[1:]

    try:
        soup, final_url = get_soup(url)
    except (BlockedError, NetworkError) as error:
        sys.exit(f"Could not download the page: {error}")
    if soup is None:
        sys.exit("The store answered 'not found' (404) for that URL.")

    path = FIXTURES / store / f"{name}.html"
    path.write_text(str(soup), encoding="utf-8")
    print(f"Saved {path.relative_to(FIXTURES.parent.parent)} ({path.stat().st_size / 1024:.0f} KB) from {final_url}")


if __name__ == "__main__":
    main()