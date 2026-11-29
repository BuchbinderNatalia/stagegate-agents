# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest
from bookshelf import Book, BookNotFoundError, Catalog
from bookshelf.catalog import BookNotFoundError as FromModule

DUNE = Book("9780441013593", "Dune", "Frank Herbert", 1965)
EMMA = Book("9780141439587", "Emma", "Jane Austen", 1815)


def test_defined_in_catalog_module() -> None:
    assert FromModule is BookNotFoundError


def test_removed_book_is_gone_everywhere() -> None:
    c = Catalog()
    c.add(DUNE)
    c.add(EMMA)
    assert c.remove(DUNE.isbn) == DUNE
    assert c.get(DUNE.isbn) is None
    assert c.search("herbert") == []
    assert c.all() == [EMMA]


def test_second_remove_raises() -> None:
    c = Catalog()
    c.add(DUNE)
    c.remove(DUNE.isbn)
    with pytest.raises(BookNotFoundError):
        c.remove(DUNE.isbn)


def test_unknown_remove_changes_nothing_and_is_a_keyerror() -> None:
    c = Catalog()
    c.add(DUNE)
    try:
        c.remove(EMMA.isbn)
    except KeyError:
        pass
    else:
        pytest.fail("no KeyError")
    assert c.all() == [DUNE]
