import pytest

from bpfetcher.models import BookOffer, Status

from conftest import ISBN, OTHER_ISBN


@pytest.mark.parametrize("isbns_found, expected", [
    ((ISBN,), True),
    (("978-989-641-188-6",), True),            # same ISBN written with hyphens
    (("9789896411886", OTHER_ISBN), True),     # the page declares several, one is ours
    (("0306406152",), False),                  # ISBN-10 of another book (= OTHER_ISBN)
    ((OTHER_ISBN,), False),                    # another book
    ((), True),                                # no ISBN on the page: cannot tell, benefit of the doubt
    (("ABC123",), True),                       # not an ISBN (a SKU): cannot tell
])
def test_matches_isbn(isbns_found, expected):
    assert BookOffer("Wook", isbns_found=isbns_found).matches_isbn(ISBN) is expected


def test_matches_isbn_converts_isbn10_of_the_same_book():
    assert BookOffer("Wook", isbns_found=("0306406152",)).matches_isbn(OTHER_ISBN)


def test_from_jsonld():
    data = {
        "name": "O Livro de Exemplo",
        "author": [{"name": "Ana Exemplo"}, {"name": "Rui Exemplo"}],
        "numberOfPages": "312",
        "gtin13": ISBN,
        "offers": {"price": "1.234,50", "availability": "https://schema.org/InStock"},
    }

    offer = BookOffer.from_jsonld("Wook", data, "https://www.wook.pt/livro")

    assert offer.store == "Wook"
    assert offer.title_found == "O Livro de Exemplo"
    assert offer.author_found == "Ana Exemplo e Rui Exemplo"
    assert offer.pages == 312 and offer.price == 1234.5
    assert offer.link == "https://www.wook.pt/livro"
    assert offer.isbns_found == (ISBN,)


def test_to_row_has_the_documented_columns_and_hides_internal_fields():
    row = BookOffer("Wook", "A", "X", price=12.5, pages=312, discount=20,
                    status=Status.AVAILABLE, link="https://x", isbns_found=(ISBN,)).to_row()

    assert list(row) == ["Store", "Title Found", "Author Found", "Status", "Price", "Pages", "Discount", "Link"]
    assert row["Status"] == "Available" and row["Discount"] == "20%"


def test_discount_column_says_zero_percent_for_a_normal_price():
    assert BookOffer("Wook", price=12.5, discount=0).to_row()["Discount"] == "0%"


def test_discount_column_is_empty_when_the_discount_is_unknown():
    assert BookOffer("Wook", price=12.5).to_row()["Discount"] is None


@pytest.mark.parametrize("status", [Status.BLOCKED, Status.ERROR, Status.SKIPPED, Status.NOT_FOUND])
def test_missing_offer_says_why(status):
    row = BookOffer.missing("Fnac", status).to_row()

    assert row["Store"] == "Fnac" and row["Status"] == status.value
    assert row["Price"] is None and row["Discount"] is None


def test_status_from_bool():
    assert Status.from_bool(True) is Status.AVAILABLE
    assert Status.from_bool(None) is Status.UNAVAILABLE