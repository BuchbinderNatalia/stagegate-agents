# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest
from bookshelf import Book, Catalog


def make(*books: Book) -> Catalog:
    c = Catalog()
    for b in books:
        c.add(b)
    return c


def test_same_title_in_different_case_ordered_by_isbn() -> None:
    c = make(Book("b", "dune", "X", 1965), Book("a", "Dune", "Y", 1965))
    assert [b.isbn for b in c.by_year(1965, 1965)] == ["a", "b"]


def test_neighbours_of_the_bounds_are_excluded() -> None:
    c = make(
        Book("1", "Before", "X", 1999),
        Book("2", "Start", "X", 2000),
        Book("3", "End", "X", 2010),
        Book("4", "After", "X", 2011),
    )
    assert [b.title for b in c.by_year(2000, 2010)] == ["Start", "End"]


def test_negative_years() -> None:
    c = make(Book("1", "Old", "X", -500), Book("2", "Older", "X", -800))
    assert [b.title for b in c.by_year(-1000, 0)] == ["Older", "Old"]


def test_invalid_range_raises_on_an_empty_catalogue() -> None:
    with pytest.raises(ValueError):
        Catalog().by_year(2001, 2000)


def test_year_sort_beats_title_sort() -> None:
    c = make(Book("1", "Zebra", "X", 1900), Book("2", "Aardvark", "X", 1950))
    assert [b.title for b in c.by_year(1800, 2000)] == ["Zebra", "Aardvark"]
