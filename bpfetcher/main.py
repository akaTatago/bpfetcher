import argparse
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from rich.markup import escape
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeRemainingColumn

from bpfetcher.errors import BlockedError, ScraperError
from bpfetcher.models import BookOffer, Status
from bpfetcher.scrapers import SCRAPERS
from bpfetcher.utils import ui
from bpfetcher.utils.csv_helper import (
    ResultsWriter, load_books, load_results, save_results, build_row,
    book_isbn, book_title, book_author, book_label, book_key,
)

console = ui.console      # the same one the scrapers use, so their messages and the progress bar share the screen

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

    parser.add_argument('--resume', action='store_true',
                        help='Continue a previous run: keep the books already in --output, search only the '
                             'missing ones and retry those a store could not read (Blocked, Error, Skipped)')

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
            console.print(f"[red]Failed to init {name}: {escape(str(e))}[/red]")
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
            if getattr(e, "disable_store", False):
                scraper.disable()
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
        if getattr(e, "disable_store", False):
            scraper.disable()
        console.print(f"[yellow]{name}: {escape(str(e))}[/yellow]")
        if scraper.disabled:
            if getattr(e, "disable_store", False):
                console.print(f"[bold red]{name} kept refusing requests and was disabled for the rest of this run. "
                              f"Its remaining books will be marked as skipped.[/bold red]")
            else:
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


def plan_resume(books, previous_rows):
    """Split the books of a resumed run. Returns (pending books, rows to keep, books being retried).

    A book is done when its rows in the previous output were read properly (Available, Unavailable or
    Not found). If any store could not read it (Blocked, Error, Skipped) the whole book is searched
    again and its old rows are dropped, so the new run's rows replace them instead of duplicating them.
    Rows of books that are not in the input any more are kept.
    """
    rows_by_book = {}
    for row in previous_rows:
        rows_by_book.setdefault(book_key(row), []).append(row)

    done = {key for key, rows in rows_by_book.items()
            if not any(row["Status"] in PROBLEM_STATUSES for row in rows)}

    pending = [book for book in books if book_key(book) not in done]
    kept = [row for row in previous_rows if book_key(row) in done]
    retried = len({book_key(book) for book in pending} & set(rows_by_book))
    return pending, kept, retried


def keep_previous_rows(output_path, rows):
    """Rewrite the output with only the rows that are kept (a new file next to it, then swapped in, so a
    failure half way never destroys the previous output). Returns True on success."""
    temp_path = f"{output_path}.tmp"
    if not save_results(rows, temp_path):
        _remove_quietly(temp_path)
        return False

    try:
        os.replace(temp_path, output_path)
    except OSError as e:
        console.print(f"[red]Could not replace {escape(output_path)}: {escape(str(e))}[/red]")
        _remove_quietly(temp_path)
        return False
    return True


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def finish_output(writer, completed):
    """Write what is still waiting and say where the results are. Returns True if the output file is complete."""
    if not writer.write([]):
        console.print("\n[bold red]Saving output file error.[/bold red]")
        return False

    if not writer.started:
        console.print("\n[yellow]No results to save.[/yellow]")
        return False

    status = "[dodger_blue1]Done![/dodger_blue1]" if completed else "[yellow]Partial results saved.[/yellow]"
    console.print(f"\n{status} Output saved in: [underline]{escape(writer.path)}[/underline]")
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

    # The columns of the output, which a resumed file has to have too
    columns = list(build_row(books[0], BookOffer.missing("").to_row()))
    kept_rows = []

    if args.resume:
        try:
            previous = load_results(args.output)
        except Exception as e:
            console.print(f"[bold red]Could not read {escape(args.output)} to resume: {escape(str(e))}[/bold red]")
            return EXIT_FAILED

        if previous is None:
            console.print("[yellow]Nothing to resume: starting a new run.[/yellow]")
        else:
            previous_columns, previous_rows = previous
            if previous_columns != columns:
                console.print(f"[bold red]{escape(args.output)} has different columns from the ones this run would "
                              f"write (another input file?). Use another --output, or run without --resume.[/bold red]")
                return EXIT_FAILED

            total = len(books)
            books, kept_rows, retried = plan_resume(books, previous_rows)
            retry_note = f", {retried} to retry because a store could not read them" if retried else ""
            console.print(f"Resuming: {total - len(books)} of {total} books already in "
                          f"[underline]{escape(args.output)}[/underline]{retry_note}.")

            if not books:
                console.print("[dodger_blue1]Nothing left to do.[/dodger_blue1]")
                return EXIT_OK

    elif os.path.exists(args.output):
        console.print(f"[yellow]{escape(args.output)} already exists and will be overwritten "
                      f"(use --resume to continue it instead).[/yellow]")

    store_names = list(SCRAPERS) if 'all' in args.stores else list(dict.fromkeys(args.stores))
    scrapers = create_scrapers(store_names, interactive=not args.no_interactive)

    if not scrapers:
        console.print("[bold red]No bookstore could be started.[/bold red]")
        return EXIT_FAILED

    # Only now, with the stores running, is the previous output rewritten to hold just the rows that are kept
    if kept_rows and not keep_previous_rows(args.output, kept_rows):
        console.print(f"[bold red]Could not prepare {escape(args.output)} to resume.[/bold red]")
        close_all(scrapers)
        return EXIT_FAILED

    writer = ResultsWriter(args.output, columns, append=bool(kept_rows))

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

            ui.attach_progress(progress)      # a store that needs the user (CAPTCHA) stops the bar while it asks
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
                    rows = [build_row(book, offer.to_row()) for offer in fast_offers + browser_offers]
                    results.extend(rows)
                    writer.write(rows)      # on disk now, not at the end: a crash loses at most this book

                    progress.advance(task)

        completed = True

    except KeyboardInterrupt:
        interrupted = True
        console.print("\n[bold red]Process interrupted by user.[/bold red]")

    finally:
        ui.detach_progress()
        # Write first: a failure while closing the browser must never lose the results.
        saved = finish_output(writer, completed)
        report_problems(results)
        close_all(scrapers)

    # A store that was asked for and did not start counts as a problem too
    problems = has_problems(results) or len(scrapers) < len(store_names)
    return exit_code(saved, interrupted, problems)


if __name__ == "__main__":
    sys.exit(main())