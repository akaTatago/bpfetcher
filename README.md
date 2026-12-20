<div align="center">

# BPFetcher

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
[![Tests](https://github.com/akaTatago/bpfetcher/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/akaTatago/bpfetcher/actions/workflows/tests.yml)
![curl-cffi](https://img.shields.io/badge/curl--cffi-HTTP-informational)
![patchright](https://img.shields.io/badge/patchright-browser-informational)
![pandas](https://img.shields.io/badge/pandas-CSV-informational)
![License](https://img.shields.io/badge/license-MIT-green)

A **web scraping** CLI tool for price comparison across Portuguese bookstores.

Scrapes book prices and availability from **Wook**, **Bertrand**, **Fnac** and **Almedina**, searching by ISBN or by title + author.

[Getting Started](#getting-started) •
[Usage](#usage) •
[Output](#output) •
[How it works](#how-it-works) •
[Architecture](#architecture) •
[Development](#development) •
[Limitations](#limitations-and-legal-notice)

</div>

## Getting Started

Requires **Python 3.10+**.

```bash
git clone https://github.com/akaTatago/bpfetcher.git
cd bpfetcher

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -e .
```

Fnac is scraped with a real browser. If you do not have Google Chrome installed, download the bundled Chromium:

```bash
patchright install chromium
```

Run it:

```bash
bpfetcher input.csv --output results.csv
# or, without installing the command:
python -m bpfetcher input.csv --output results.csv
```

<br />

## Usage

```
bpfetcher [--mode {isbn,text}] [--stores STORE [STORE ...]] [--output FILE]
          [--no-fallback] [--with-pages] [--resume] [--no-interactive] input_file
```

| Option             | Default            | Description                                                                          |
|--------------------|--------------------|--------------------------------------------------------------------------------------|
| `input_file`       | (required)         | CSV with the books to look up                                                        |
| `--mode`           | `isbn`             | `isbn` or `text` (title + author)                                                    |
| `--stores`         | `all`              | Any of `wook`, `bertrand`, `fnac`, `almedina`, or `all`                              |
| `--output`         | `data/results.csv` | Where to save the results                                                            |
| `--no-fallback`    | off                | Do not try the other search mode when nothing is found                               |
| `--with-pages`     | off                | In text mode, open each book found to fill `Pages` (one extra request per result)    |
| `--resume`         | off                | Continue a previous run: skip the books already in `--output`, retry the failed ones |
| `--no-interactive` | off                | Never ask for help (CAPTCHA, IP block): treat it as a failure and move on            |

### Input CSV

**ISBN mode** needs a column named `ISBN13`, `ISBN` or `ISBN10`:

| ISBN13        | Title                  | Author        |
|---------------|------------------------|---------------|
| 9780316769174 | The Catcher in the Rye | J.D. Salinger |

**Text mode** needs `Title` and `Author` columns (`Titulo` and `Autor` also work, with or without accents).

How the file is read:

- **ISBN per row**: for each book the best valid value is used (`ISBN13`, then `ISBN`, then `ISBN10`), so a row with an empty `ISBN` and a filled `ISBN13` is not lost. Goodreads exports work as they are.
- **ISBN validation**: the checksum is verified. ISBN-10 is converted to ISBN-13, and hyphens, the `="978..."` wrapper and `.0` endings are accepted. A value that Excel already rounded (e.g. `9.78990E+12`) is rejected with a warning, because the original number is lost.
- **Separator**: comma, semicolon (Excel in Portuguese) and tab are detected automatically.
- **Rows that cannot be searched** are reported with a warning (with the line number) instead of being dropped silently. A row without a valid ISBN is still searched by title + author if it has them.

Any other columns are kept and copied to the output. If the CSV has both an ISBN and a title + author, BPFetcher uses the other one as a fallback when the first finds nothing.

### Examples

```bash
bpfetcher books.csv --mode text --stores wook bertrand
bpfetcher books.csv --stores fnac --no-interactive     # unattended run
bpfetcher books.csv --no-fallback                      # ISBN only, no title + author retry
bpfetcher books.csv --mode text --with-pages           # also fill the number of pages
bpfetcher books.csv --resume                           # continue a run that was cut short
```

### Long runs and `--resume`

Each book is written to the output file as soon as every store has answered, not at the end. If the run is cut short (`Ctrl+C`, a crash, a power cut, the laptop going to sleep, a network failure) every finished book is already in the file.

To pick up where it stopped, run the same command again with `--resume`:

- books already in the output are **not searched again**;
- books that some store could not read (`Blocked`, `Error` or `Skipped` rows) **are retried**, and their old rows are replaced, not duplicated. The retry redoes that book in every store you asked for;
- books you added to the input file since are searched as new ones;
- books that are retried or new are added at the end of the file, so the row order can differ from the input.

Use the same options as the first run (`--mode`, `--stores`, ...), because `--resume` decides what is done by book, not by store. If the output was made from an input with different columns, `--resume` stops instead of mixing them: use another `--output`. If the output does not exist yet, `--resume` simply starts a new run.

Without `--resume`, an existing output file is **overwritten** (a warning is printed). On Windows, a CSV that is open in Excel cannot be written to: BPFetcher keeps the rows in memory, warns once, and writes them as soon as the file is free again.

### Exit codes

| Code  | Meaning                                                                                                           |
|-------|-------------------------------------------------------------------------------------------------------------------|
| `0`   | Finished, the results were saved and every store was read                                                         |
| `1`   | Nothing usable was produced: unreadable or empty input, no store could start, or the output could not be saved    |
| `2`   | Invalid command-line arguments                                                                                    |
| `3`   | Finished and saved, but some books could not be checked (`Blocked`, `Error` or `Skipped` rows) or a store did not start |
| `130` | Interrupted with `Ctrl+C` (the results so far are saved)                                                          |

A book that a store reads correctly and does not list (`Not found`) is not a failure. In a script:

```bash
bpfetcher books.csv --no-interactive || echo "exit code $? (3 = saved, but some stores could not be read)"
```

<br />

## Output

A CSV with your input columns followed by:

| Column         | Meaning                                                                               |
|----------------|---------------------------------------------------------------------------------------|
| `Store`        | Bookstore name                                                                        |
| `Title Found`  | Title as shown by the store                                                           |
| `Author Found` | Author(s) as shown by the store                                                       |
| `Status`       | See below                                                                             |
| `Price`        | Current price in €                                                                    |
| `Pages`        | Number of pages, when the store provides it (see below)                               |
| `Discount`     | % off the price the store crosses out (see below), e.g. `20%`                         |
| `Link`         | Link to the book on the store                                                         |

If your input already has a column with one of these names (for example `Status` or `Price`), it is kept as `Input Status`, `Input Price`, etc., so your data is never overwritten.

**About `Discount`:** the discount is in whole percent, against the price the store crosses out (the publisher's price, or what the store calls the normal price). It is `0%` for a book at its normal price, and empty when it cannot be told: the book has no price (`Not found`, `Blocked`, `Error` and `Skipped` rows) or the store shows an old price that could not be read. It is not a comparison between stores, so on Wook, which crosses out the cover price, nearly every book in stock shows `20%`. On Fnac the price is the standard one, so the member price (*Preço Aderente*) is not counted. On Wook, extra discounts that require the Wook card (e.g. *desconto com Cartão Wookmais*) are not counted either. A sold-out book in Wook's text search results does not show its crossed-out price, so its `Discount` is empty there (an ISBN search reads it from the product page).

**About `Pages`:** a store's results list never shows the number of pages, only the page of each book does. An ISBN search ends on that page, so it fills `Pages` for free. A text search only sees the results list, so `Pages` is empty unless you pass `--with-pages`, which opens the page of each book found (one extra request per result). It is off by default because it makes the run slower, and on Fnac, which is driven by a real browser, it also makes a CAPTCHA more likely. If one of those pages cannot be opened the book is kept, only without `Pages`, and a warning is printed.

There is **one row per store per book**. In text mode a store can return several rows for the same book (one per matching edition).

| Status        | Meaning                                                              |
|---------------|----------------------------------------------------------------------|
| `Available`   | Found and can be bought                                              |
| `Unavailable` | Found but out of stock                                               |
| `Not found`   | The store was read correctly and does not list the book              |
| `Blocked`     | The store refused the request (HTTP 403/429, CAPTCHA, anti-bot page) |
| `Error`       | Network failure, timeout or unexpected error                         |
| `Skipped`     | Store disabled after 3 failed books in a row or a persistent HTTP 403 |

`Blocked`, `Error` and `Skipped` mean the book could not be checked there, not that the store does not sell it. A summary of these is printed at the end of each run.

<br />

## How it works

- **Request-based stores** (Wook, Bertrand, Almedina) use `curl-cffi` with browser impersonation, each keeping its own HTTP session (cookies included), and run concurrently. Requests to the same domain are spaced by a randomized delay: 2–4 seconds by default and 6–12 seconds for Bertrand, which refuses requests faster than that.
- **Fnac** has anti-bot protection (DataDome), so it is driven with a real browser through `patchright`. The browser window opens visibly; if a CAPTCHA or IP block appears you are asked to solve it, unless you pass `--no-interactive`. While it waits for you, the progress bar is paused so it does not redraw over the message or over what you type, and it comes back afterwards. Its session is stored in `.fnac_browser_profile/`.
- **Retries**: network errors, HTTP 5xx and 429 are retried up to 2 times with exponential backoff (and `Retry-After` is respected). An HTTP 403 pauses once for 60 seconds and retries the request; if the store still answers 403, it is disabled for the rest of the run and its remaining books are marked `Skipped` (use `--resume` later to retry them).
- **Block detection**: an anti-bot challenge page (Cloudflare, DataDome, Imperva...) returned with HTTP 200 is reported as `Blocked`, not as a book that does not exist.
- **Smart matching**: results are validated with normalized titles and authors. Subtitles count, so a different book of the same series, sequels and box sets are discarded, while edition notes ("Edição Especial") and a missing subtitle are accepted. If a text search query finds only different books, the next query is tried.
- **ISBN check**: in ISBN mode, if the store page declares an ISBN that is not the one you asked for, the result is discarded.
- **Incremental output**: results are appended to the CSV book by book (see [Long runs and `--resume`](#long-runs-and---resume)).
- **Fallbacks**: if the ISBN finds nothing, title + author is tried (and vice versa); a store that fails repeatedly is skipped for the rest of the run.

<br />

## Architecture

```
bpfetcher/
├── pyproject.toml
├── input.csv                  # Example input
├── bpfetcher/
│   ├── __main__.py            # python -m bpfetcher
│   ├── main.py                # CLI entry point
│   ├── models.py              # BookOffer, Status
│   ├── errors.py              # BlockedError, NetworkError
│   ├── scrapers/
│   │   ├── base_scraper.py    # Shared search flow (template method)
│   │   ├── wook.py
│   │   ├── bertrand.py
│   │   ├── fnac.py            # Browser-based (patchright)
│   │   └── almedina.py
│   └── utils/
│       ├── scraping_helper.py # HTTP with retries, parsing helpers
│       ├── csv_helper.py      # CSV loading/saving, ISBN validation
│       └── ui.py              # Terminal output shared by the CLI and the scrapers
├── tests/
│   ├── fixtures/              # Saved store pages (product, results, no results)
│   └── test_*.py
├── tools/
│   ├── save_fixture.py        # Save a real store page as a test fixture
│   └── inspect_fixtures.py    # Summarise what the parsers read from the fixtures
└── .github/workflows/         # Tests (Python 3.10-3.14) and weekly live check
```

To add a store, subclass `BaseScraper`, implement its hooks (URLs and HTML selectors) and register it in `bpfetcher/scrapers/__init__.py`.

<br />

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests run offline: each store's parser is tested against saved pages in `tests/fixtures/<store>/`. When a store changes its HTML, save a fresh copy of the real page over the fixture and fix the parser until the tests pass again.

To check the real stores (needs internet, skipped by default):

```bash
pytest -m live
```

GitHub Actions runs the tests on Python 3.10-3.14 for every push and pull request, and runs the live check every Monday. A failing live check means a store changed its HTML; a store that blocks the runner's IP is skipped with a message saying so.

<br />

## Limitations and legal notice

BPFetcher is a personal, educational project. It is not affiliated with, endorsed by or supported by Wook, Bertrand, Fnac or Almedina.

- **Stores can change or block**: each store can change its HTML, add anti-bot protection or block requests at any time. A scraper may stop working without warning; the saved test pages and CI help detect this, but they cannot prevent it.
- **Your responsibility**: you are responsible for using BPFetcher in accordance with each store's terms of service, `robots.txt` and applicable laws. Only scrape the sites you are allowed to scrape, and keep request rates reasonable.
- **Prices are informational**: prices, discounts and availability are collected automatically and may be outdated or wrong. Always confirm on the store's own page before relying on them.
- **Wook marketplace excluded**: offers from third-party sellers on Wook's marketplace are not included; only Wook's own listings are reported.
- **Fnac needs a visible browser**: Fnac is protected by DataDome and is scraped with a real browser window through `patchright`, so it cannot run headless and requires Chrome or the bundled Chromium. CAPTCHAs and IP blocks may require you to intervene unless you run with `--no-interactive`.

<br />

## License

[MIT](LICENSE)