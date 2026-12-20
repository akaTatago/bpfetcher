import io
import os
import re
from decimal import Decimal, InvalidOperation

import pandas as pd
from unidecode import unidecode

from bpfetcher.utils import ui

# Input columns that can hold an ISBN, best first (an ISBN-13 is what the stores search by)
_ISBN_COLUMNS = {'isbn13': 0, 'isbn': 1, 'isbn10': 2}

_SCIENTIFIC = re.compile(r'\d+(?:\.\d+)?[eE]\+?\d+')
_TRAILING_ZEROS = re.compile(r'(\d+)\.0+')


def load_books(file_path, mode='isbn'):
    """Read the input CSV. Returns a list of dicts with the original columns untouched.

    The ISBN is NOT copied to a new column: use `book_isbn(book)`, which picks the best
    valid value of each row. This way the output keeps exactly the columns of the input.
    """
    if not os.path.exists(file_path):
        ui.say(f"Error: {file_path} not found.", soft_wrap=True)
        return []

    try:
        df = _read_csv_any_encoding(file_path)
        df.columns = df.columns.str.strip()

        if mode == 'isbn':
            if not any(_isbn_priority(col) is not None for col in df.columns):
                ui.say(f"Error: No column with 'ISBN' found in {file_path}", soft_wrap=True)
                return []
            return _keep_searchable(df.to_dict('records'))

        if mode == 'text':
            title_col = next((col for col in df.columns if _plain(col) in ('title', 'titulo')), None)
            author_col = next((col for col in df.columns if _plain(col) in ('author', 'autor')), None)

            if not title_col or not author_col:
                ui.say(f"Error: Columns 'Title' and 'Author' required for text mode not found in {file_path}",
                       soft_wrap=True)
                return []

            df = df.rename(columns={title_col: 'Title', author_col: 'Author'})
            books = df.to_dict('records')
            return [b for b in books if book_title(b) and book_author(b)]

        return []

    except Exception as e:
        ui.say(f"Error: {e}", soft_wrap=True)
        return []


def _keep_searchable(books):
    """ISBN mode: keep rows with a valid ISBN, or with Title + Author (the search fallback can use those).
    Says how many rows were dropped or have an invalid ISBN, instead of dropping them silently."""
    kept, dropped, invalid = [], 0, []

    for line, book in enumerate(books, start=2):  # line 1 is the header
        isbn = book_isbn(book)
        raw = _raw_isbn(book)

        if raw and not isbn:
            invalid.append(f"line {line}: {raw}")

        if isbn or (book_title(book) and book_author(book)):
            kept.append(book)
        else:
            dropped += 1

    if invalid:
        examples = "; ".join(invalid[:5]) + ("..." if len(invalid) > 5 else "")
        ui.say(f"Warning: {len(invalid)} row(s) with an invalid ISBN (bad checksum, wrong length or Excel "
               f"scientific notation, e.g. 9.78E+12): {examples}", style="yellow", soft_wrap=True)
    if dropped:
        ui.say(f"Warning: {dropped} row(s) skipped: no valid ISBN and no Title + Author to search with.",
               style="yellow", soft_wrap=True)

    return kept


def book_key(book):
    """What identifies a book of the input (or a row of the output made from it): the same book gives
    the same key however its ISBN is written. Used to tell which books a previous run already did."""
    return (book_isbn(book), book_title(book).lower(), book_author(book).lower())


def build_row(book, offer_row):
    """One output row. A column of the input that has the same name as an output column
    (Status, Price, Store...) is kept as 'Input <name>' instead of being overwritten."""
    row = {(f"Input {key}" if key in offer_row else key): value for key, value in book.items()}
    row.update(offer_row)
    return row


def _results_frame(rows, columns=None):
    df = pd.DataFrame(rows, columns=columns)
    if "Pages" in df.columns:
        # whole numbers ("312", not "312.0"), blank when unknown; also accepts text read from a previous file
        df["Pages"] = pd.to_numeric(df["Pages"], errors="coerce").astype("Int64")
    return df


def _make_output_dir(output_path):
    output_dir = os.path.dirname(output_path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)


def save_results(data, output_path):
    """Write a whole results file in one go."""
    try:
        df = _results_frame(data)
        _make_output_dir(output_path)
        df.to_csv(output_path, index=False, encoding='utf-8-sig')
        return True
    except Exception as e:
        ui.say(f"Error: {e}", style="red", soft_wrap=True)
        return False


class ResultsWriter:
    """Writes the output file a few rows at a time, as the books are finished, so a crash, a power cut
    or a closed laptop loses at most the book in progress instead of the whole run.

    The file is only created by the first write (a run that finds nothing leaves no empty file).
    If a write fails (typically the CSV is open in Excel on Windows) the rows are kept in memory
    and written with the next write(), so nothing is lost once the file is free again.
    """

    def __init__(self, path, columns, append=False):
        self.path = path
        self.columns = list(columns)
        self.started = append      # the file exists already and has its header (resuming a run)
        self.backlog = []          # rows that are not on disk yet
        self._failing = False

    def write(self, rows):
        """Write these rows (and any that are waiting). Returns False if they could not be written."""
        self.backlog.extend(rows)
        if not self.backlog:
            return True

        try:
            df = _results_frame(self.backlog, self.columns)
            if self.started:
                df.to_csv(self.path, mode='a', header=False, index=False, encoding='utf-8')
            else:
                _make_output_dir(self.path)
                df.to_csv(self.path, mode='w', index=False, encoding='utf-8-sig')
        except Exception as e:
            if not self._failing:    # once, not once per book
                ui.say(f"Warning: could not write {self.path} ({e}). The results are kept and "
                       f"will be written when the file is free.", style="yellow", soft_wrap=True)
            self._failing = True
            return False

        self.started = True
        self.backlog = []
        self._failing = False
        return True


def load_results(path):
    """A previous output file as (columns, rows), every value as text. None if there is no file or it
    is empty. Raises if it exists and cannot be read."""
    if not os.path.exists(path):
        return None

    try:
        df = _read_csv_any_encoding(path)
    except pd.errors.EmptyDataError:
        return None

    df.columns = df.columns.str.strip()
    return list(df.columns), df.to_dict('records')


def _read_csv_any_encoding(file_path):
    with open(file_path, 'rb') as f:
        raw = f.read()

    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"Could not decode {file_path} with any known encoding.")

    delimiter, text = _detect_delimiter(text)
    # keep_default_na=False: empty cells stay '' and an author called "NA" is not turned into NaN
    return pd.read_csv(io.StringIO(text), dtype=str, sep=delimiter, keep_default_na=False)


def _detect_delimiter(text):
    """Comma, semicolon (Excel in Portuguese) or tab, from the header line.
    Also understands the 'sep=;' first line that Excel sometimes writes."""
    first_line = text.split('\n', 1)[0].strip()

    if first_line.lower().startswith('sep=') and len(first_line) == 5:
        return first_line[4], text.split('\n', 1)[1] if '\n' in text else ''

    counts = {d: first_line.count(d) for d in (',', ';', '\t')}
    best = max(counts, key=counts.get)
    return (best if counts[best] else ','), text


# --- ISBN ---------------------------------------------------------------

def normalize_isbn(value):
    """Return a valid ISBN-13 (digits only) or '' if the value is not a valid ISBN.

    Handles Goodreads' ="978..." wrapper, hyphens, ISBN-10 (converted to ISBN-13),
    '9789896411886.0' and Excel scientific notation. The checksum is always verified,
    so a number Excel already rounded (9.78990E+12) is rejected instead of searched.
    """
    if not isinstance(value, str):
        return ''

    s = re.sub(r'[\s"\'=\-]', '', value).upper()

    if _SCIENTIFIC.fullmatch(s):
        try:
            s = str(int(Decimal(s)))
        except (InvalidOperation, ValueError):
            return ''
    elif _TRAILING_ZEROS.fullmatch(s):
        s = s.split('.')[0]

    if re.fullmatch(r'\d{9}', s):  # ISBN-10 that lost its leading zero
        s = '0' + s

    if re.fullmatch(r'\d{9}[\dX]', s):
        return _isbn10_to_isbn13(s)

    if re.fullmatch(r'\d{13}', s) and _isbn13_check_digit(s[:12]) == s[12]:
        return s

    return ''


def _isbn13_check_digit(first12):
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _isbn10_to_isbn13(isbn10):
    total = sum((10 if c == 'X' else int(c)) * (10 - i) for i, c in enumerate(isbn10))
    if total % 11 != 0:
        return ''
    first12 = '978' + isbn10[:9]
    return first12 + _isbn13_check_digit(first12)


def _isbn_priority(column_name):
    return _ISBN_COLUMNS.get(re.sub(r'[\s_\-]', '', column_name.lower()))


def _isbn_columns(book):
    """The ISBN columns of a row, best first (ISBN13, then ISBN, then ISBN10)."""
    columns = [(_isbn_priority(key), key) for key in book if _isbn_priority(key) is not None]
    return [key for _, key in sorted(columns)]


def _raw_isbn(book):
    """First non-empty ISBN cell as written in the file (for error messages)."""
    for key in _isbn_columns(book):
        value = book[key]
        # ="" (an empty Goodreads cell) is empty, not an invalid ISBN
        if isinstance(value, str) and re.sub(r'[\s"\'=]', '', value):
            return value.strip()
    return ''


def book_isbn(book):
    """Best valid ISBN-13 of a row: tries each ISBN column and returns the first one that validates."""
    for key in _isbn_columns(book):
        isbn = normalize_isbn(book[key])
        if isbn:
            return isbn
    return ''


# --- other fields -------------------------------------------------------

def _plain(name):
    """Column name without accents/case, so 'Título' matches 'titulo'."""
    return unidecode(name).lower().strip()


def _first_text(book, names):
    for key, value in book.items():
        if _plain(key) in names and isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def book_title(book):
    return _first_text(book, ('title', 'titulo'))


def book_author(book):
    return _first_text(book, ('author', 'autor'))


def book_label(book, mode):
    """What to show in the progress bar for this book."""
    if mode == 'isbn':
        return book_isbn(book) or book_title(book)
    return book_title(book)