# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest
from bookshelf import Book, Catalog


@pytest.fixture
def catalog() -> Catalog:
    c = Catalog()
    for i, title in enumerate(["saga a", "Saga B", "SAGA C", "Other"]):
        c.add(Book(str(i), title, "Author", 2000 + i))
    c.add(Book("9", "Unrelated", "Saga Writer", 1990))
    return c


def titles(books: list[Book]) -> list[str]:
    return [b.title for b in books]


def test_limit_zero_returns_nothing(catalog: Catalog) -> None:
    assert catalog.search("saga", limit=0) == []


def test_offset_without_limit_returns_the_rest(catalog: Catalog) -> None:
    assert titles(catalog.search("saga", offset=2)) == ["SAGA C", "Unrelated"]


def test_limit_larger_than_what_is_left(catalog: Catalog) -> None:
    assert titles(catalog.search("saga", limit=10, offset=3)) == ["Unrelated"]


def test_author_matches_and_case_insensitive_matching_kept(catalog: Catalog) -> None:
    assert titles(catalog.search("SAGA")) == ["saga a", "Saga B", "SAGA C", "Unrelated"]


@pytest.mark.parametrize("kwargs", [{"limit": -1}, {"offset": -1}, {"limit": -1, "offset": 5}])
def test_negative_rejected_even_without_matches(catalog: Catalog, kwargs: dict) -> None:
    with pytest.raises(ValueError):
        catalog.search("no such book", **kwargs)
