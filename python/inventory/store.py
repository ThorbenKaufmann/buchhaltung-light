"""Database access for inventory_items (sql/inventory.sql).

Shared by the command line tool and the web interface. Every change is
written to audit_log with entity 'inventory_item'.
"""

import re
import sys
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import get_connection  # noqa: E402

INV_RE = re.compile(r"^INV\d{4}$")

FIELDS = ("name", "category", "manufacturer", "model", "serial_no", "location",
          "origin", "acquisition_date", "acquisition_value", "transfer_date",
          "transfer_value", "valuation_basis", "seller_book_value",
          "voucher_id", "depreciation_id", "note")

ORIGINS = {"purchase": "Kauf UG", "private": "Privatbestand",
           "sole_prop": "Einzelunternehmen"}


class InventoryError(Exception):
    pass


@contextmanager
def _cursor():
    """Cursor in one transaction; commits on success, always closes."""
    conn = get_connection(dict_cursor=True)
    try:
        with conn, conn.cursor() as cur:
            yield cur
    finally:
        conn.close()


def _text(value):
    return None if value is None else str(value)


def normalize(code: str) -> str:
    """Scanner or keyboard input to 'INVnnnn'; accepts 'inv12' and '12'."""
    code = code.strip().upper()
    if code.startswith("INV"):
        code = code[3:]
    if not code.isdigit() or not 0 < int(code) <= 9999:
        raise InventoryError(f"Keine gültige Inventarnummer: {code!r}")
    return f"INV{int(code):04d}"


def _audit(cur, item_id, action, field=None, old=None, new=None, reason=None):
    cur.execute(
        """INSERT INTO audit_log (entity, entity_id, action, field, old_value, new_value, reason)
           VALUES ('inventory_item', %s, %s, %s, %s, %s, %s)""",
        (item_id, action, field, _text(old), _text(new), reason))


def _highest_reserved(cur) -> int:
    cur.execute("SELECT last_value, is_called FROM inventory_no_seq")
    row = cur.fetchone()
    # Before the first nextval (or after RESTART) last_value is the next number.
    return row["last_value"] if row["is_called"] else row["last_value"] - 1


def get(inv_no: str) -> dict | None:
    with _cursor() as cur:
        cur.execute("SELECT * FROM inventory_items WHERE inv_no = %s", (normalize(inv_no),))
        return cur.fetchone()


def is_reserved(inv_no: str) -> bool:
    """True if the number was handed out (e.g. printed in a series)."""
    with _cursor() as cur:
        return int(normalize(inv_no)[3:]) <= _highest_reserved(cur)


def list_items(include_disposed: bool = False, search: str | None = None,
               unseen_since: date | None = None) -> list[dict]:
    """Items, optionally filtered; unseen_since keeps those not scanned since then."""
    sql = "SELECT * FROM inventory_items WHERE TRUE"
    args = []
    if not include_disposed:
        sql += " AND status = 'active'"
    if unseen_since:
        sql += " AND (last_seen IS NULL OR last_seen < %s)"
        args.append(unseen_since)
    if search:
        sql += (" AND concat_ws(' ', inv_no, name, category, manufacturer, model,"
                " serial_no, location, note, valuation_basis) ILIKE %s")
        args.append(f"%{search}%")
    sql += " ORDER BY inv_no"
    with _cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def reserve(count: int) -> list[str]:
    """Hand out the next `count` numbers without creating items (label series)."""
    with _cursor() as cur:
        cur.execute("SELECT nextval('inventory_no_seq') AS n FROM generate_series(1, %s)",
                    (count,))
        return [f"INV{r['n']:04d}" for r in cur.fetchall()]


def create(data: dict, inv_no: str | None = None) -> dict:
    """Create an item. Without inv_no the next free number is taken; with
    inv_no the number must already be reserved (pre-printed label)."""
    values = {k: data.get(k) for k in FIELDS if data.get(k) not in (None, "")}
    if not values.get("name"):
        raise InventoryError("Bezeichnung fehlt")
    with _cursor() as cur:
        if inv_no:
            inv_no = normalize(inv_no)
            if int(inv_no[3:]) > _highest_reserved(cur):
                raise InventoryError(f"{inv_no} wurde noch nicht vergeben "
                                     "(nur Nummern aus einer gedruckten Serie)")
        else:
            cur.execute("SELECT nextval('inventory_no_seq') AS n")
            inv_no = f"INV{cur.fetchone()['n']:04d}"
        cols = ["inv_no", *values]
        cur.execute(
            f"INSERT INTO inventory_items ({', '.join(cols)}) "
            f"VALUES ({', '.join(['%s'] * len(cols))}) RETURNING *",
            [inv_no, *values.values()])
        item = cur.fetchone()
        _audit(cur, item["id"], "create", new=inv_no)
        return item


def update(inv_no: str, data: dict, reason: str | None = None) -> dict:
    """Change fields; only real changes are written and audited."""
    with _cursor() as cur:
        return apply_update(cur, inv_no, data, reason)


def apply_update(cur, inv_no: str, data: dict, reason: str | None = None) -> dict:
    """update() within the caller's transaction."""
    cur.execute("SELECT * FROM inventory_items WHERE inv_no = %s FOR UPDATE",
                (normalize(inv_no),))
    item = cur.fetchone()
    if not item:
        raise InventoryError(f"{inv_no} nicht gefunden")
    changes = {}
    for k in FIELDS:
        if k not in data:
            continue
        new = None if data[k] == "" else data[k]
        if _text(new) != _text(item[k]):
            changes[k] = new
    if not changes:
        return item
    sets = ", ".join(f"{k} = %s" for k in changes)
    cur.execute(f"UPDATE inventory_items SET {sets}, updated_at = NOW() "
                "WHERE id = %s RETURNING *", [*changes.values(), item["id"]])
    updated = cur.fetchone()
    for k, v in changes.items():
        _audit(cur, item["id"], "update", k, item[k], v, reason)
    return updated


def dispose(inv_no: str, reason: str, on: date | None = None) -> dict:
    """Disposal (Abgang): the item stays in the table with status 'disposed'."""
    on = on or date.today()
    with _cursor() as cur:
        cur.execute(
            """UPDATE inventory_items
                  SET status = 'disposed', disposal_date = %s, disposal_reason = %s,
                      updated_at = NOW()
                WHERE inv_no = %s AND status = 'active' RETURNING *""",
            (on, reason, normalize(inv_no)))
        item = cur.fetchone()
        if not item:
            raise InventoryError(f"{inv_no} nicht gefunden oder bereits abgegangen")
        _audit(cur, item["id"], "dispose", "status", "active", "disposed", reason)
        return item


def delete(inv_no: str, reason: str) -> None:
    """Remove a wrong entry. Refused once the item is linked to the books."""
    with _cursor() as cur:
        cur.execute("SELECT * FROM inventory_items WHERE inv_no = %s FOR UPDATE",
                    (normalize(inv_no),))
        item = cur.fetchone()
        if not item:
            raise InventoryError(f"{inv_no} nicht gefunden")
        if item["voucher_id"] or item["depreciation_id"]:
            raise InventoryError(f"{item['inv_no']} ist mit Beleg/AfA verknüpft – "
                                 "bitte als Abgang buchen statt löschen")
        cur.execute("SELECT 1 FROM stocktake_lines WHERE item_id = %s LIMIT 1", (item["id"],))
        if cur.fetchone():
            raise InventoryError(f"{item['inv_no']} ist in einer Inventur erfasst – "
                                 "bitte als Abgang buchen statt löschen")
        cur.execute("DELETE FROM inventory_items WHERE id = %s", (item["id"],))
        _audit(cur, item["id"], "delete", "inv_no", item["inv_no"], None, reason)


def mark_printed(inv_no: str) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE inventory_items SET label_printed_at = NOW() WHERE inv_no = %s",
                    (normalize(inv_no),))


def history(item_id: int) -> list[dict]:
    with _cursor() as cur:
        cur.execute("""SELECT action, field, old_value, new_value, reason, changed_at
                         FROM audit_log WHERE entity = 'inventory_item' AND entity_id = %s
                        ORDER BY changed_at DESC, id DESC""", (item_id,))
        return cur.fetchall()


def voucher_info(voucher_id: int) -> dict | None:
    with _cursor() as cur:
        cur.execute("""SELECT id, voucher_number, voucher_date, partner_name, status
                         FROM vouchers WHERE id = %s""", (voucher_id,))
        return cur.fetchone()


def categories() -> list[str]:
    """Categories and locations in use, for the form's suggestion lists."""
    with _cursor() as cur:
        cur.execute("SELECT DISTINCT category FROM inventory_items "
                    "WHERE category IS NOT NULL ORDER BY 1")
        return [r["category"] for r in cur.fetchall()]


def locations(entered_since: datetime | None = None) -> list[str]:
    """Locations in use; entered_since adds those entered since then, even if
    no item is there any more (they would vanish when an item is moved)."""
    with _cursor() as cur:
        cur.execute("""SELECT location FROM inventory_items WHERE location IS NOT NULL
                       UNION
                       SELECT new_value FROM audit_log
                        WHERE entity = 'inventory_item' AND field = 'location'
                          AND new_value IS NOT NULL AND changed_at >= %s
                       ORDER BY 1""", (entered_since,))
        return [r["location"] for r in cur.fetchall()]
