import argparse
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from rich.console import Console
from rich.markup import escape
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeRemainingColumn

from bpfetcher.errors import BlockedError, ScraperError
from bpfetcher.models import BookOffer, Status
from bpfetcher.scrapers import SCRAPERS
from bpfetcher.utils.csv_helper import load_books, save_results, build_row, book_isbn, book_title, book_author, book_label

console = Console()

# Exit codes (argparse itself exits with 2 on invalid arguments)
EXIT_OK = 0                 # finished, saved, every store was read
EXIT_FAILED = 1             # nothing usable was produced (bad input, no store started, could not save)
EXIT_PARTIAL = 3            # finished and saved, but some books or stores could not be read
EXIT_INTERRUPTED = 130      # Ctrl+C (128 + SIGINT); the results so far are saved

PROBLEM_STATUSES = (Status.BLOCKED.value, Status.ERROR.value, Status.SKIPPED.value)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='bpfetcher', description='BPFetcher - Price comparison helper')

    parser.add_argument('--output', type=str, default='data/results.csv', help='CSV output file path')

    parser.add_argument('--stores', nargs='+', default=['all'],
                        choices=['all', *SCRAPERS],
                        help='Choose bookstores being scraped (ex: --stores wook fnac)')

    parser.add_argument('--mode', type=str, default='isbn', choices=['isbn', 'text'],
                        help='Search mode: "isbn" (default) or "text" (Title + Author)')

    parser.add_argument('--no-fallback', action='store_true',
                        help='Do not try the other search mode (ISBN <-> Title + Author) when nothing is found')

    parser.add_argument('--with-pages', action='store_true',
                        help='In text mode, open the page of each book found to fill the "Pages" column '
                             '(one extra request per result: slower, and Fnac may ask for a CAPTCHA more often)')

    parser.add_argument('--no-interactive', action='store_true',
                        help='Never ask for help (CAPTCHA, IP block): treat it as a failure and move on')

    parser.add_argument('input_file', type=str, help='CSV input file path')

    return parser.parse_args(argv)


def create_scrapers(store_names, interactive=True):
    """Start the requested scrapers. A store that fails to start is skipped."""
    scrapers = []
    for name in store_names:
        try:
            scraper = SCRAPERS[name]()
            scraper.interactive = interactive
            scrapers.append(scraper)
        except Exception as e:
            console.print(f"[red]Failed to init {name}: {e}[/red]")
    return scrapers


def _by_isbn(scraper, book):
    isbn = book_isbn(book)
    offer = scraper.scrape_by_isbn(isbn) if isbn else None
    if offer and not offer.matches_isbn(isbn):
        return []  # the store showed a different book from the one we asked for
    return [offer] if offer else []


def _by_text(scraper, book):
    title, author = book_title(book), book_author(book)
    return scraper.search_by_text(title, author) if title and author else []


def fill_pages(scraper, offers):
    """Open the product page of each offer without a page count and copy the count from it.

    A results card never shows the pages, only the product page does. This is an extra request per
    offer, and it is optional: the offers were already found, so when it fails they are kept as
    they are (without pages) and the run goes on.
    """
    for offer in offers:
        if offer.pages is not None or not offer.link:
            continue

        try:
            page = scraper.scrape_product_page(offer.link)

        except ScraperError as e:
            # Blocked or unreachable: asking again for the next edition would only get the same answer
            console.print(f"[yellow]{scraper.store_name}: could not get the page count ({escape(str(e))})[/yellow]")
            break

        except Exception as e:
            console.print(f"[yellow]{scraper.store_name}: could not read the page count of "
                          f"{escape(offer.title_found)} ({escape(str(e))})[/yellow]")
            continue

        if page and page.pages:
            offer.pages = page.pages


def scrape_book(scraper, book, mode, fallback=True, with_pages=False):
    """Run one scraper on one book. Returns a list of BookOffer (empty if nothing was found).

    With `fallback`, if the first search mode finds nothing the other one is tried
    (ISBN <-> Title + Author), as long as the CSV has the data for it.
    With `with_pages`, the results of a text search get their page count from the product page.
    (An ISBN search already ends on the product page, so it needs no extra request.)
    """
    methods = [_by_isbn, _by_text]
    if mode == 'text':
        methods.reverse()

    for method in methods if fallback else methods[:1]:
        offers = method(scraper, book)
        if offers:
            if with_pages and method is _by_text:
                fill_pages(scraper, offers)
            return offers
    return []


def run_store(scraper, book, mode, fallback=True, with_pages=False):
    """Run one store on one book. Always returns at least one BookOffer: the offers
    found, or a placeholder row saying why there is none (not found, blocked, error, skipped)."""
    name = scraper.store_name

    if scraper.disabled:
        return [BookOffer.missing(name, Status.SKIPPED)]

    try:
        offers = scrape_book(scraper, book, mode, fallback, with_pages)

    except ScraperError as e:
        scraper.record_failure()
        console.print(f"[yellow]{name}: {escape(str(e))}[/yellow]")
        if scraper.disabled:
            console.print(f"[bold red]{name} disabled after {scraper.failures_in_a_row} failures in a row. "
                          f"Its remaining books will be marked as skipped.[/bold red]")
        return [BookOffer.missing(name, Status.BLOCKED if isinstance(e, BlockedError) else Status.ERROR)]

    except Exception as e:
        # A bug (e.g. the store changed its HTML), not a site problem: report it, don't disable the store
        console.print(f"[bold red]Error in scraper {name}: {escape(str(e))}[/bold red]")
        console.print_exception()
        return [BookOffer.missing(name, Status.ERROR)]

    scraper.record_success()
    return offers or [BookOffer.missing(name, Status.NOT_FOUND)]


def save_and_report(results, output_path, completed):
    """Save the results and say so. Returns True only if the file was written."""
    if not results:
        console.print("\n[yellow]No results to save.[/yellow]")
        return False

    if not save_results(results, output_path):
        console.print("\n[bold red]Saving output file error.[/bold red]")
        return False

    status = "[dodger_blue1]Done![/dodger_blue1]" if completed else "[yellow]Partial results saved.[/yellow]"
    console.print(f"\n{status} Output saved in: [underline]{output_path}[/underline]")
    return True


def has_problems(results):
    """Is there any book that a store could not check (blocked, error or skipped)?"""
    return any(row["Status"] in PROBLEM_STATUSES for row in results)


def exit_code(saved, interrupted, problems):
    """The process exit code: what a script that runs BPFetcher can rely on."""
    if interrupted:
        return EXIT_INTERRUPTED
    if not saved:
        return EXIT_FAILED
    return EXIT_PARTIAL if problems else EXIT_OK


def report_problems(results):
    """Say which stores could not be read, so a 'missing' price is not mistaken for 'not sold there'."""
    problems = {}
    for row in results:
        if row["Status"] in PROBLEM_STATUSES:
            problems.setdefault(row["Store"], Counter())[row["Status"]] += 1

    for store, counts in problems.items():
        details = ", ".join(f"{n} {status.lower()}" for status, n in counts.items())
        console.print(f"[yellow]{store} could not be read for some books ({details}). Check the Status column.[/yellow]")


def close_all(scrapers):
    for scraper in scrapers:
        try:
            scraper.close()
        except Exception as e:
            console.print(f"[red]Failed to close {scraper.store_name}: {e}[/red]")


def main(argv=None):
    """Run BPFetcher. Returns the exit code (see EXIT_* above)."""
    args = parse_args(argv)

    console.print("\n[bold yellow]--- BPFetcher CLI ---[/bold yellow]")

    books = load_books(args.input_file, mode=args.mode)

    if not books:
        console.print("[bold red]Empty input file or missing required columns.[/bold red]")
        return EXIT_FAILED

    store_names = list(SCRAPERS) if 'all' in args.stores else list(dict.fromkeys(args.stores))
    scrapers = create_scrapers(store_names, interactive=not args.no_interactive)

    if not scrapers:
        console.print("[bold red]No bookstore could be started.[/bold red]")
        return EXIT_FAILED

    fast_scrapers = [s for s in scrapers if not s.requires_browser]
    browser_scrapers = [s for s in scrapers if s.requires_browser]
    fallback = not args.no_fallback

    console.print(f"Mode: [dodger_blue1]{args.mode.upper()}[/dodger_blue1]")
    console.print(f"Bookstores scraped: [dodger_blue1]{', '.join(s.store_name for s in fast_scrapers + browser_scrapers)}[/dodger_blue1]")

    results = []
    completed = False
    interrupted = False

    try:
        with Progress(
            SpinnerColumn(),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TimeRemainingColumn(),
            console=console
        ) as progress:

            task = progress.add_task("[dodger_blue1]Starting...", total=len(books))

            with ThreadPoolExecutor(max_workers=max(len(fast_scrapers), 1)) as executor:

                for book in books:
                    progress.update(task, description=f"[dodger_blue1]{escape(book_label(book, args.mode))}")

                    # Request-based scrapers run in worker threads, starting right away...
                    jobs = [executor.submit(run_store, s, book, args.mode, fallback, args.with_pages) for s in fast_scrapers]

                    # ...while browser scrapers run here, since a browser can't be shared between threads.
                    browser_offers = [o for s in browser_scrapers for o in run_store(s, book, args.mode, fallback, args.with_pages)]
                    fast_offers = [o for job in jobs for o in job.result()]

                    # One row per offer found; a store with none gets a single row saying why
                    results.extend(build_row(book, offer.to_row()) for offer in fast_offers + browser_offers)

                    progress.advance(task)

        completed = True

    except KeyboardInterrupt:
        interrupted = True
        console.print("\n[bold red]Process interrupted by user.[/bold red]")

    finally:
        # Save first: a failure while closing the browser must never lose the results.
        saved = save_and_report(results, args.output, completed)
        report_problems(results)
        close_all(scrapers)

    # A store that was asked for and did not start counts as a problem too
    problems = has_problems(results) or len(scrapers) < len(store_names)
    return exit_code(saved, interrupted, problems)


if __name__ == "__main__":
    sys.exit(main())