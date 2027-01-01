"""Stocktakes (Inventur): confirm items one by one (sql/stocktake.sql).

Confirming an item records location and condition in the stocktake and
updates the item itself (location, serial number, last_seen).
"""

from datetime import date

import store
from store import InventoryError

CONDITIONS = {"ok": "in Ordnung", "damaged": "beschädigt", "defective": "defekt"}


def current() -> dict | None:
    """The open stocktake, if there is one."""
    with store._cursor() as cur:
        cur.execute("SELECT * FROM stocktakes WHERE finished_at IS NULL")
        return cur.fetchone()


def get(stocktake_id: int) -> dict | None:
    with store._cursor() as cur:
        cur.execute("SELECT * FROM stocktakes WHERE id = %s", (stocktake_id,))
        return cur.fetchone()


def finished() -> list[dict]:
    with store._cursor() as cur:
        cur.execute("""SELECT s.*, count(l.id) AS total,
                              count(l.id) FILTER (WHERE NOT l.found) AS missing
                         FROM stocktakes s LEFT JOIN stocktake_lines l ON l.stocktake_id = s.id
                        WHERE s.finished_at IS NOT NULL
                        GROUP BY s.id ORDER BY s.key_date DESC, s.id DESC""")
        return cur.fetchall()


def start(name: str, key_date: date) -> dict:
    name = name.strip()
    if not name:
        raise InventoryError("Name der Inventur fehlt")
    with store._cursor() as cur:
        cur.execute("""INSERT INTO stocktakes (name, key_date) VALUES (%s, %s)
                       ON CONFLICT DO NOTHING RETURNING *""", (name, key_date))
        row = cur.fetchone()
        if not row:
            raise InventoryError("Es läuft bereits eine Inventur")
        return row


def open_items(stocktake_id: int) -> list[dict]:
    """Active items without a line in this stocktake."""
    with store._cursor() as cur:
        cur.execute("""SELECT i.* FROM inventory_items i
                        WHERE i.status = 'active'
                          AND NOT EXISTS (SELECT 1 FROM stocktake_lines l
                                           WHERE l.stocktake_id = %s AND l.item_id = i.id)
                        ORDER BY i.inv_no""", (stocktake_id,))
        return cur.fetchall()


def lines(stocktake_id: int) -> list[dict]:
    """Recorded lines, latest first."""
    with store._cursor() as cur:
        cur.execute("""SELECT l.*, i.inv_no, i.name, i.serial_no
                         FROM stocktake_lines l JOIN inventory_items i ON i.id = l.item_id
                        WHERE l.stocktake_id = %s
                        ORDER BY l.recorded_at DESC, i.inv_no""", (stocktake_id,))
        return cur.fetchall()


def _lock_open(cur, stocktake_id: int) -> dict:
    cur.execute("SELECT * FROM stocktakes WHERE id = %s FOR UPDATE", (stocktake_id,))
    row = cur.fetchone()
    if not row or row["finished_at"]:
        raise InventoryError("Diese Inventur ist nicht (mehr) offen")
    return row


def confirm(stocktake_id: int, inv_no: str, location: str, condition: str,
            serial_no: str | None = None, note: str | None = None) -> dict:
    """Record an item as found; a second confirmation replaces the first."""
    location = location.strip()
    if not location:
        raise InventoryError("Standort fehlt")
    if condition not in CONDITIONS:
        raise InventoryError("Zustand fehlt")
    with store._cursor() as cur:
        st = _lock_open(cur, stocktake_id)
        data = {"location": location}
        if serial_no is not None:
            data["serial_no"] = serial_no.strip()
        item = store.apply_update(cur, inv_no, data, st["name"])
        if item["status"] != "active":
            raise InventoryError(f"{item['inv_no']} ist als Abgang gebucht")
        cur.execute("UPDATE inventory_items SET last_seen = CURRENT_DATE WHERE id = %s",
                    (item["id"],))
        cur.execute("""INSERT INTO stocktake_lines
                              (stocktake_id, item_id, found, location, condition, note)
                       VALUES (%s, %s, TRUE, %s, %s, %s)
                       ON CONFLICT (stocktake_id, item_id) DO UPDATE
                          SET location = EXCLUDED.location, condition = EXCLUDED.condition,
                              note = EXCLUDED.note, recorded_at = NOW()""",
                    (stocktake_id, item["id"], location, condition,
                     (note or "").strip() or None))
        return item


def finish(stocktake_id: int) -> int:
    """Close the stocktake; returns the number of items recorded as missing."""
    with store._cursor() as cur:
        _lock_open(cur, stocktake_id)
        cur.execute("""INSERT INTO stocktake_lines (stocktake_id, item_id, found)
                       SELECT %s, id, FALSE FROM inventory_items WHERE status = 'active'
                       ON CONFLICT (stocktake_id, item_id) DO NOTHING""", (stocktake_id,))
        missing = cur.rowcount
        cur.execute("UPDATE stocktakes SET finished_at = NOW() WHERE id = %s", (stocktake_id,))
        return missing
