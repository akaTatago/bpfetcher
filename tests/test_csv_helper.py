import pandas as pd
import pytest

from bpfetcher.models import BookOffer, Status
from bpfetcher.utils.csv_helper import (
    book_isbn, book_label, build_row, load_books, normalize_isbn, save_results,
)

from conftest import ISBN, OTHER_ISBN


# ------------------------------------------------------------------ normalize_isbn

@pytest.mark.parametrize("value, expected", [
    (ISBN, ISBN),
    ("978-989-641-188-6", ISBN),
    ('="9789896411886"', ISBN),              # Goodreads wrapper
    (" 9789896411886 ", ISBN),
    ("9789896411886.0", ISBN),               # number read as a float
    ("9.789896411886E+12", ISBN),            # Excel scientific notation, still exact
    ("9.78990E+12", ""),                     # Excel already rounded it: the number is lost
    ("9789896411887", ""),                   # wrong checksum
    ("97898964118", ""),                     # wrong length
    ("0306406152", OTHER_ISBN),              # ISBN-10 -> ISBN-13
    ("306406152", OTHER_ISBN),               # ISBN-10 that lost its leading zero
    ("080442957X", "9780804429573"),         # ISBN-10 ending in X
    ("0306406153", ""),                      # ISBN-10 with a wrong checksum
    ("abc", ""),
    ("", ""),
    (None, ""),
    (float("nan"), ""),
])
def test_normalize_isbn(value, expected):
    assert normalize_isbn(value) == expected


# ------------------------------------------------------------------ load_books: ISBN mode

GOODREADS = (
    'Title,Author,ISBN,ISBN13,Exclusive Shelf\n'
    'A,X,"=""""","=""9789896411886""",to-read\n'    # ISBN empty, ISBN13 filled
    'B,Y,"=""0306406152""","=""""",read\n'          # only an ISBN-10
    'C,Z,"=""""","=""""",read\n'                    # no ISBN, but title + author
    ',,"=""""","=""""",read\n'                      # nothing to search with
)


def write_csv(tmp_path, content, encoding="utf-8", name="books.csv"):
    path = tmp_path / name
    path.write_bytes(content.encode(encoding))
    return str(path)


def test_isbn_is_chosen_per_row_not_per_file(tmp_path):
    books = load_books(write_csv(tmp_path, GOODREADS))

    assert [book_isbn(b) for b in books] == [ISBN, OTHER_ISBN, ""]


def test_original_columns_are_untouched(tmp_path):
    books = load_books(write_csv(tmp_path, GOODREADS))

    assert list(books[0]) == ["Title", "Author", "ISBN", "ISBN13", "Exclusive Shelf"]
    assert books[0]["Exclusive Shelf"] == "to-read"
    assert "Identifier" not in books[0]


def test_unsearchable_rows_are_reported_not_dropped_silently(tmp_path, capsys):
    books = load_books(write_csv(tmp_path, GOODREADS))

    assert len(books) == 3
    assert "1 row(s) skipped" in capsys.readouterr().out


def test_invalid_isbn_is_reported_with_its_line(tmp_path, capsys):
    csv = "Title,Author,ISBN13\nA,X,9.78990E+12\nB,Y,9789896411886\n"
    books = load_books(write_csv(tmp_path, csv))

    out = capsys.readouterr().out
    assert "1 row(s) with an invalid ISBN" in out and "line 2" in out
    assert len(books) == 2                      # row A is kept: it has title + author for the fallback
    assert book_isbn(books[0]) == ""


def test_row_without_isbn_and_without_title_is_skipped(tmp_path):
    csv = "ISBN13,Title,Author\n9789896411886,A,X\nnot-an-isbn,,\n"

    assert len(load_books(write_csv(tmp_path, csv))) == 1


def test_isbn_mode_needs_an_isbn_column(tmp_path, capsys):
    assert load_books(write_csv(tmp_path, "Title,Author\nA,X\n")) == []
    assert "No column with 'ISBN'" in capsys.readouterr().out


def test_missing_file(capsys):
    assert load_books("does-not-exist.csv") == []
    assert "not found" in capsys.readouterr().out


@pytest.mark.parametrize("header", ["isbn13", "ISBN-13", "ISBN 13", "Isbn_13"])
def test_isbn_column_name_variants(tmp_path, header):
    books = load_books(write_csv(tmp_path, f"{header},Title\n{ISBN},A\n"))

    assert book_isbn(books[0]) == ISBN


def test_isbn13_wins_over_isbn_when_both_are_valid(tmp_path):
    books = load_books(write_csv(tmp_path, f"ISBN,ISBN13\n0306406152,{ISBN}\n"))

    assert book_isbn(books[0]) == ISBN


# ------------------------------------------------------------------ load_books: delimiters and encodings

def test_semicolon_separator(tmp_path):
    books = load_books(write_csv(tmp_path, f"Title;Author;ISBN13\nA;X;{ISBN}\n"))

    assert books == [{"Title": "A", "Author": "X", "ISBN13": ISBN}]


def test_tab_separator(tmp_path):
    books = load_books(write_csv(tmp_path, f"Title\tAuthor\tISBN13\nA\tX\t{ISBN}\n"))

    assert book_isbn(books[0]) == ISBN


def test_excel_sep_line(tmp_path):
    books = load_books(write_csv(tmp_path, f"sep=;\nTitle;Author;ISBN\nA;X;978-989-641-188-6\n"))

    assert book_isbn(books[0]) == ISBN


def test_windows_encoding_and_accents(tmp_path):
    books = load_books(write_csv(tmp_path, "Título;Autor\nO Pastor;José\n", encoding="cp1252"), mode="text")

    assert books == [{"Title": "O Pastor", "Author": "José"}]


def test_utf8_bom(tmp_path):
    books = load_books(write_csv(tmp_path, "\ufeffTitle,Author\nA,X\n"), mode="text")

    assert books == [{"Title": "A", "Author": "X"}]


# ------------------------------------------------------------------ load_books: text mode

def test_text_mode_needs_title_and_author(tmp_path, capsys):
    assert load_books(write_csv(tmp_path, f"ISBN13\n{ISBN}\n"), mode="text") == []
    assert "'Title' and 'Author' required" in capsys.readouterr().out


def test_text_mode_skips_rows_without_title_or_author(tmp_path):
    books = load_books(write_csv(tmp_path, "Title,Author\nA,X\n,Y\nB,\n"), mode="text")

    assert [b["Title"] for b in books] == ["A"]


def test_author_called_na_is_not_turned_into_nan(tmp_path):
    books = load_books(write_csv(tmp_path, "Title,Author\nX,NA\n"), mode="text")

    assert books == [{"Title": "X", "Author": "NA"}]


# ------------------------------------------------------------------ build_row / save_results

def test_build_row_keeps_input_columns_that_clash_with_the_output():
    book = {"Title": "A", "Status": "to-read", "Price": "9", "Store": "mine"}
    offer = BookOffer("Wook", "A", "X", price=12.5, status=Status.AVAILABLE)

    row = build_row(book, offer.to_row())

    assert row["Input Status"] == "to-read" and row["Input Price"] == "9" and row["Input Store"] == "mine"
    assert row["Status"] == "Available" and row["Price"] == 12.5 and row["Store"] == "Wook"
    assert row["Title"] == "A"


def test_build_row_puts_input_columns_first():
    row = build_row({"Title": "A", "Notes": "n"}, BookOffer("Wook").to_row())

    assert list(row)[:2] == ["Title", "Notes"]
    assert list(row)[2] == "Store"


def test_book_label():
    book = {"Title": "A", "Author": "X", "ISBN13": ISBN}

    assert book_label(book, "isbn") == ISBN
    assert book_label(book, "text") == "A"
    assert book_label({"Title": "A", "Author": "X"}, "isbn") == "A"      # no ISBN: show the title


def test_save_results_round_trip(tmp_path):
    rows = [build_row({"Title": "A"}, BookOffer("Wook", "A", "X", price=12.5, pages=312).to_row()),
            build_row({"Title": "A"}, BookOffer.missing("Fnac").to_row())]
    output = tmp_path / "out" / "results.csv"          # the folder does not exist yet

    assert save_results(rows, str(output))

    df = pd.read_csv(output)
    assert list(df["Store"]) == ["Wook", "Fnac"]
    assert df["Pages"].iloc[0] == 312 and pd.isna(df["Pages"].iloc[1])
    assert list(df["Status"]) == ["Unavailable", "Not found"]