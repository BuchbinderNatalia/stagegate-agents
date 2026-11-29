# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest
from bookshelf import Book, Catalog, DuplicateBookError, InvalidIsbnError
from bookshelf.catalog import InvalidIsbnError as FromModule

DUNE = "9780441013593"


@pytest.mark.parametrize("isbn", ["9780000000040", "978-0441 013593", "  9780441013593 "])
def test_more_valid_forms(isbn: str) -> None:
    c = Catalog()
    c.add(Book(isbn, "T", "A", 2000))
    assert c.get(isbn) is not None and c.all()[0].isbn == isbn


def test_defined_in_catalog_module() -> None:
    assert FromModule is InvalidIsbnError


def test_rejected_book_leaves_catalogue_unchanged() -> None:
    c = Catalog()
    c.add(Book(DUNE, "Dune", "Frank Herbert", 1965))
    with pytest.raises(InvalidIsbnError):
        c.add(Book(DUNE[:-1] + "0", "Fake", "X", 1))
    assert [b.title for b in c.all()] == ["Dune"]


@pytest.mark.parametrize("isbn", ["", "   "])
def test_empty_isbn_still_value_error(isbn: str) -> None:
    with pytest.raises(ValueError):
        Catalog().add(Book(isbn, "T", "A", 2000))


def test_unknown_isbn_not_found() -> None:
    c = Catalog()
    c.add(Book(DUNE, "Dune", "Frank Herbert", 1965))
    assert c.get("9780000000040") is None


def test_duplicate_is_not_invalid() -> None:
    c = Catalog()
    c.add(Book("978-0-441-01359-3", "Dune", "Frank Herbert", 1965))
    with pytest.raises(DuplicateBookError) as info:
        c.add(Book(DUNE, "Dune", "Frank Herbert", 1965))
    assert not isinstance(info.value, InvalidIsbnError)
