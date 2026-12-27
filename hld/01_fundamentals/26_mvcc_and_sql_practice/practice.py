"""Runs every query of the page against real rows (SQLite, in memory).

The queries are read from README.md, so the page and this check cannot disagree.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, status TEXT, cents INTEGER, day TEXT);
CREATE TABLE items (order_id INTEGER, sku TEXT, quantity INTEGER);
CREATE TABLE events (id INTEGER PRIMARY KEY, event_key TEXT NOT NULL);
INSERT INTO customers VALUES (1, 'Asha'), (2, 'Ben'), (3, 'Cho');
INSERT INTO orders VALUES
    (1, 1, 'PAID', 500, '2026-12-01'), (2, 1, 'PAID', 900, '2026-12-02'), (3, 1, 'FAILED', 900, '2026-12-02'),
    (4, 1, 'PAID', 100, '2026-12-04'), (5, 2, 'FAILED', 300, '2026-12-01'),
    (6, NULL, NULL, 50, '2026-12-04');  -- a guest order
INSERT INTO items VALUES (1, 'pen', 1), (1, 'ink', 2), (1, 'pad', 1), (2, 'pen', 5);
INSERT INTO events VALUES (1, 'a'), (2, 'b'), (3, 'a'), (4, 'a');
"""


def queries_from_page() -> dict[int, list[str]]:
    page = Path(__file__).with_name("README.md").read_text(encoding="utf-8")
    found = re.findall(r"^\*\*(\d)\. .*?\*\*\n```sql\n(.*?)```", page, flags=re.M | re.S)
    return {int(number): [q for q in sql.split(";") if q.strip()] for number, sql in found}


if __name__ == "__main__":
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    page = queries_from_page()
    assert sorted(page) == [1, 2, 3, 4, 5, 6, 7]

    def run(sql: str) -> list[tuple[object, ...]]:
        return db.execute(sql).fetchall()

    def answer(number: int) -> list[tuple[object, ...]]:
        (sql,) = page[number]
        return run(sql)

    # 1. Ben has only a failed order, and Cho has none: both must appear with 0
    assert sorted(answer(1)) == [("Asha", 1500), ("Ben", 0), ("Cho", 0)]
    moved = page[1][0].replace("AND o.status = 'PAID'", "WHERE o.status = 'PAID'")
    assert run(moved) == [("Asha", 1500)], "in WHERE, the filter removes the others"

    # 2. The guest order has customer_id NULL, which breaks NOT IN
    assert answer(2) == [("Cho",)]
    assert run("SELECT name FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)") == []

    # 3. Equal amounts: ROW_NUMBER keeps exactly two
    assert [row for row in answer(3) if row[0] == 1] == [(1, 2, 900), (1, 3, 900)]
    ranks = run("SELECT RANK() OVER w, DENSE_RANK() OVER w FROM orders WHERE customer_id = 1 "
                "WINDOW w AS (ORDER BY cents DESC)")
    assert ranks == [(1, 1), (1, 1), (3, 2), (4, 3)]

    # 4 and 5. Running total, and change from the previous day with orders
    assert answer(4) == [("2026-12-01", 500, 500), ("2026-12-02", 900, 1400), ("2026-12-04", 100, 1500)]
    assert answer(5) == [("2026-12-01", 800, None), ("2026-12-02", 1800, 1000), ("2026-12-04", 150, -1650)]

    # 6. Keep the newest of each key
    db.execute(page[6][0])
    assert run("SELECT id, event_key FROM events ORDER BY id") == [(2, "b"), (4, "a")]

    # 7. The join counts order 1 three times
    wrong, right = page[7]
    assert run(wrong) == [(500 * 3 + 900,)] and run(right) == [(1400,)]

    # NULL traps from "What goes wrong"
    assert run("SELECT COUNT(*), COUNT(status) FROM orders") == [(6, 5)]
    assert run("SELECT COUNT(*) FROM orders WHERE status <> 'PAID'") == [(2,)], "the NULL row is missing"

    print("All SQL answers verified!")
