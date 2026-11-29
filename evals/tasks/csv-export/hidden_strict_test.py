# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import csv
import io

from bookshelf import Book, Catalog
from bookshelf.export import to_csv


def test_order_follows_catalog_all_case_insensitively() -> None:
    c = Catalog()
    c.add(Book("1", "banana", "X", 1))
    c.add(Book("2", "Apple", "Y", 2))
    assert [row[1] for row in csv.reader(io.StringIO(to_csv(c)))][1:] == ["Apple", "banana"]


def test_round_trips_through_the_csv_module() -> None:
    c = Catalog()
    c.add(Book("1", "Two\nlines", 'He said "no"', 1999))
    c.add(Book("2", "Plain", "A, B", 2001))
    rows = list(csv.reader(io.StringIO(to_csv(c))))
    assert rows == [
        ["isbn", "title", "author", "year"],
        ["2", "Plain", "A, B", "2001"],
        ["1", "Two\nlines", 'He said "no"', "1999"],
    ]


def test_unix_line_endings_and_trailing_newline() -> None:
    c = Catalog()
    c.add(Book("1", "Dune", "Frank Herbert", 1965))
    out = to_csv(c)
    assert "\r" not in out and out.endswith("\n") and out.count("\n") == 2


def test_catalogue_is_not_modified() -> None:
    c = Catalog()
    c.add(Book("1", "Dune", "Frank Herbert", 1965))
    to_csv(c)
    assert [b.isbn for b in c.all()] == ["1"]
