#!/usr/bin/env python3
"""Inventory list (Inventarliste) with Code128 labels "INVnnnn".

Schema in sql/inventory.sql, printer settings in config/inventory.yaml.

Examples:
  python3 inventory.py add --name "Lötstation Weller WT1" --category Werkzeug \\
      --origin sole_prop --acq-date 2019-03-01 --acq-value 389 --print
  python3 inventory.py add --inv-no INV0012 --name "Oszilloskop"   # pre-printed label
  python3 inventory.py show INV0001
  python3 inventory.py list [--all] [--search Weller]
  python3 inventory.py label INV0001 [--copies 2] [--media D] [--preview out.png] [--zpl]
  python3 inventory.py series 20 [--preview out.png]                # blank labels in advance
  python3 inventory.py dispose INV0001 --reason "verschrottet" [--date 2026-12-31]
  python3 inventory.py delete INV0001 --reason "Fehlerfassung"
"""

import argparse
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from tabulate import tabulate

import labels
import store
from store import InventoryError

FIELD_LABELS = {
    "inv_no": "Inventarnr.", "name": "Bezeichnung", "category": "Kategorie",
    "manufacturer": "Hersteller", "model": "Modell", "serial_no": "Seriennr.",
    "location": "Standort", "origin": "Herkunft", "acquisition_date": "Anschaffung",
    "acquisition_value": "AK netto", "transfer_date": "Übertragung",
    "transfer_value": "Kaufpreis netto", "valuation_basis": "Preisermittlung",
    "seller_book_value": "Restbuchwert EU", "voucher_id": "Beleg-ID", "depreciation_id": "AfA-ID",
    "status": "Status", "disposal_date": "Abgang am", "disposal_reason": "Abgangsgrund",
    "last_seen": "Zuletzt gesehen", "label_printed_at": "Etikett gedruckt",
    "note": "Notiz", "created_at": "Angelegt", "updated_at": "Geändert",
}


def euro(value) -> str:
    """Decimal as German amount, e.g. 40.900,84."""
    if value is None:
        return ""
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def item_args(p):
    p.add_argument("--name")
    p.add_argument("--category")
    p.add_argument("--manufacturer")
    p.add_argument("--model")
    p.add_argument("--serial", dest="serial_no")
    p.add_argument("--location")
    p.add_argument("--origin", choices=list(store.ORIGINS))
    p.add_argument("--acq-date", dest="acquisition_date", type=date.fromisoformat)
    p.add_argument("--acq-value", dest="acquisition_value", type=Decimal)
    p.add_argument("--transfer-date", dest="transfer_date", type=date.fromisoformat)
    p.add_argument("--transfer-value", dest="transfer_value", type=Decimal,
                   help="Kaufpreis netto bei Verkauf an die UG")
    p.add_argument("--valuation", dest="valuation_basis",
                   help="wie der Kaufpreis ermittelt wurde (Vergleichspreise, Links)")
    p.add_argument("--book-value", dest="seller_book_value", type=Decimal,
                   help="Restbuchwert im Einzelunternehmen")
    p.add_argument("--voucher", dest="voucher_id", type=int)
    p.add_argument("--note")


def print_args(p):
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--media", choices=["T", "D"],
                   help="T = Thermotransfer, D = Direktthermo (Default aus config)")
    p.add_argument("--preview", type=Path, metavar="PNG",
                   help="Vorschau über api.labelary.com statt drucken")
    p.add_argument("--zpl", action="store_true", help="ZPL ausgeben statt drucken")


def output(zpl, args, inv_nos):
    """Print, preview or dump ZPL. Returns True if sent to the printer."""
    if args.zpl:
        sys.stdout.write(zpl)
        return False
    if args.preview:
        labels.preview(zpl, args.preview)
        print(f"Vorschau: {args.preview}")
        return False
    labels.send(zpl)
    print(f"Gedruckt: {', '.join(inv_nos)}")
    return True


def cmd_add(args):
    data = {k: v for k, v in vars(args).items() if k in store.FIELDS and v is not None}
    item = store.create(data, inv_no=args.inv_no)
    print(f"Angelegt: {item['inv_no']}  {item['name']}")
    if args.print:
        labels.send(labels.render(item["inv_no"], item["name"]))
        store.mark_printed(item["inv_no"])
        print(f"Gedruckt: {item['inv_no']}")


def cmd_update(args):
    data = {k: v for k, v in vars(args).items() if k in store.FIELDS and v is not None}
    item = store.update(args.inv_no, data, reason=args.reason)
    print(f"Gespeichert: {item['inv_no']}")


def cmd_show(args):
    item = store.get(args.inv_no)
    if not item:
        reserved = store.is_reserved(args.inv_no)
        raise InventoryError(f"{store.normalize(args.inv_no)} nicht erfasst"
                             + (" (Nummer vergeben, Etikett aus Serie)" if reserved else ""))
    item["origin"] = store.ORIGINS[item["origin"]]
    for k in ("acquisition_value", "transfer_value", "seller_book_value"):
        item[k] = euro(item[k]) or None
    rows = [(FIELD_LABELS.get(k, k), v) for k, v in item.items()
            if k != "id" and v not in (None, "")]
    print(tabulate(rows, tablefmt="plain", disable_numparse=True))


def cmd_list(args):
    items = store.list_items(include_disposed=args.all, search=args.search)
    rows = [(i["inv_no"], i["name"], i["category"] or "", i["location"] or "",
             store.ORIGINS[i["origin"]], euro(i["acquisition_value"]),
             euro(i["transfer_value"]), i["status"], i["last_seen"] or "")
            for i in items]
    print(tabulate(rows, headers=["Nr.", "Bezeichnung", "Kategorie", "Standort", "Herkunft",
                                  "AK netto", "Kaufpreis", "Status", "Gesehen"],
                   colalign=("left",) * 5 + ("right", "right", "left", "left"),
                   disable_numparse=True))
    print(f"\n{len(items)} Einträge")


def cmd_label(args):
    item = store.get(args.inv_no)
    if not item:
        # A number from a series without an item yet: reprint the blank label.
        inv_no = store.normalize(args.inv_no)
        if not store.is_reserved(inv_no):
            raise InventoryError(f"{inv_no} wurde noch nicht vergeben")
        output(labels.render(inv_no, media=args.media, copies=args.copies), args, [inv_no])
        return
    zpl = labels.render(item["inv_no"], item["name"], media=args.media, copies=args.copies)
    if output(zpl, args, [item["inv_no"]]):
        store.mark_printed(item["inv_no"])


def cmd_series(args):
    if args.zpl or args.preview:
        # Nothing is reserved for a dry run; show what the next label looks like.
        zpl = labels.render("INV0000", media=args.media)
        output(zpl, args, [])
        return
    inv_nos = store.reserve(args.count)
    zpl = "".join(labels.render(n, media=args.media) for n in inv_nos)
    output(zpl, args, [f"{inv_nos[0]} – {inv_nos[-1]}"])


def cmd_dispose(args):
    item = store.dispose(args.inv_no, args.reason, args.date)
    print(f"Abgang gebucht: {item['inv_no']} am {item['disposal_date']}")


def cmd_delete(args):
    store.delete(args.inv_no, args.reason)
    print(f"Gelöscht: {store.normalize(args.inv_no)}")


def main():
    ap = argparse.ArgumentParser(description="Inventarliste mit Etikettendruck")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="Gegenstand anlegen")
    item_args(p)
    p.add_argument("--inv-no", help="vorab gedruckte Nummer verwenden")
    p.add_argument("--print", action="store_true", help="Etikett sofort drucken")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("update", help="Felder ändern")
    p.add_argument("inv_no")
    item_args(p)
    p.add_argument("--reason")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("show", help="Gegenstand anzeigen")
    p.add_argument("inv_no")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("list", help="Bestand auflisten")
    p.add_argument("--all", action="store_true", help="auch Abgänge")
    p.add_argument("--search")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("label", help="Etikett (erneut) drucken")
    p.add_argument("inv_no")
    print_args(p)
    p.set_defaults(func=cmd_label)

    p = sub.add_parser("series", help="leere Etiketten mit neuen Nummern vorab drucken")
    p.add_argument("count", type=int)
    print_args(p)
    p.set_defaults(func=cmd_series)

    p = sub.add_parser("dispose", help="Abgang buchen")
    p.add_argument("inv_no")
    p.add_argument("--reason", required=True)
    p.add_argument("--date", type=date.fromisoformat)
    p.set_defaults(func=cmd_dispose)

    p = sub.add_parser("delete", help="Fehlerfassung löschen (nur ohne Beleg/AfA)")
    p.add_argument("inv_no")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_delete)

    args = ap.parse_args()
    try:
        args.func(args)
    except InventoryError as e:
        sys.exit(f"Fehler: {e}")


if __name__ == "__main__":
    main()
