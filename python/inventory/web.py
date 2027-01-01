#!/usr/bin/env python3
"""Web interface for the inventory list.

The Zebra hand scanner works as a keyboard (USB or Bluetooth): it types the
code and Enter. static/scan.js catches a scan wherever the focus is.

  Scannen  - read a code: known item -> its page; number from a printed series
             -> new item under that number.
  Inventur - stocktake: scan an item, confirm location and condition; items
             not confirmed are recorded as missing at the end.
  Neu      - create an item, print its label.
  Liste    - search, filter, CSV export.
  Serie    - reserve numbers and print blank labels in advance.

Runs on localhost only, or with --lan for a tablet in the local network. Then
a password is required: INVENTORY_PASSWORD or a random one shown at the start.
  venv/bin/python python/inventory/web.py [--port 5005] [--lan]
"""

import argparse
import csv
import hmac
import io
import os
import secrets
import socket
import time
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2
import psycopg2.errors
from flask import (Flask, Response, flash, redirect, render_template, request,
                   session, url_for)

import labels
import stocktake
import store
from store import InventoryError

app = Flask(__name__)
app.secret_key = os.urandom(24)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PASSWORD"] = None  # set with --lan

MONEY_FIELDS = ("acquisition_value", "transfer_value", "seller_book_value")
DATE_FIELDS = ("acquisition_date", "transfer_date")
INT_FIELDS = ("voucher_id", "depreciation_id")
STATUS = {"active": "aktiv", "disposed": "Abgang"}


# --- formatting and parsing -------------------------------------------------

@app.template_filter("euro")
def euro(value) -> str:
    if not isinstance(value, (Decimal, int, float)):
        return ""
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


@app.template_filter("de_date")
def de_date(value) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


@app.template_filter("de_time")
def de_time(value) -> str:
    return value.strftime("%d.%m.%Y %H:%M") if value else ""


def parse_money(text: str) -> Decimal | None:
    """'1.234,56', '1234,56' and '1234.56' all give 1234.56."""
    text = text.strip().replace(" ", "").replace("€", "")
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") == 1 and len(text.split(".")[1]) <= 2:
        pass
    else:
        text = text.replace(".", "")
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise InventoryError(f"Kein gültiger Betrag: {text!r}")


def form_data(form) -> dict:
    """Item fields from a submitted form, converted to their DB types."""
    data = {}
    for k in store.FIELDS:
        if k not in form:
            continue
        value = form[k].strip()
        if not value:
            data[k] = ""
        elif k in MONEY_FIELDS:
            data[k] = parse_money(value)
        elif k in DATE_FIELDS:
            data[k] = date.fromisoformat(value)
        elif k in INT_FIELDS:
            if not value.isdigit():
                raise InventoryError(f"{k}: Zahl erwartet")
            data[k] = int(value)
        else:
            data[k] = value
    return data


def print_label(item_or_no, name: str = "") -> bool:
    """Send a label; report printer problems as a message instead of a crash."""
    inv_no = item_or_no if isinstance(item_or_no, str) else item_or_no["inv_no"]
    if not isinstance(item_or_no, str):
        name = item_or_no["name"]
    try:
        labels.send(labels.render(inv_no, name))
    except OSError as e:
        flash(f"Drucker nicht erreichbar ({e}) – Etikett {inv_no} nicht gedruckt", "error")
        return False
    flash(f"Etikett {inv_no} gedruckt", "ok")
    return True


def form_context(**kw):
    return dict(origins=store.ORIGINS, categories=store.categories(),
                locations=store.locations(), **kw)


@app.errorhandler(InventoryError)
def inventory_error(e):
    flash(str(e), "error")
    return redirect(request.referrer or url_for("scan"))


@app.errorhandler(psycopg2.Error)
def db_error(e):
    if isinstance(e, psycopg2.errors.ForeignKeyViolation):
        flash("Beleg-ID oder AfA-ID gibt es nicht – nichts gespeichert", "error")
        return redirect(request.referrer or url_for("scan"))
    msg = (e.diag.message_primary if getattr(e, "diag", None) else None) or str(e)
    flash(f"Datenbankfehler: {msg}", "error")
    return redirect(request.referrer or url_for("scan"))


# --- login (only with --lan) ------------------------------------------------

@app.before_request
def require_login():
    if (app.config["PASSWORD"] and not session.get("logged_in")
            and request.endpoint not in ("login", "static")):
        return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST" and app.config["PASSWORD"]:
        given = request.form.get("password", "").strip()
        if hmac.compare_digest(given.encode(), app.config["PASSWORD"].encode()):
            session["logged_in"] = True
            return redirect(url_for("stocktake_page"))
        time.sleep(1)  # slows down guessing
        flash("Falsches Passwort", "error")
    return render_template("login.html")


# --- pages ------------------------------------------------------------------

@app.route("/")
def scan():
    return render_template("scan.html")


@app.post("/scan")
def scan_code():
    in_stocktake = bool(request.form.get("stocktake"))
    code = request.form.get("code", "").strip()
    if not code:
        return redirect(url_for("stocktake_page" if in_stocktake else "scan"))
    inv_no = store.normalize(code)
    item = store.get(inv_no)
    if item:
        if in_stocktake:
            return redirect(url_for("stocktake_page", inv_no=inv_no))
        return redirect(url_for("item", inv_no=inv_no))
    if store.is_reserved(inv_no):
        flash(f"{inv_no} ist vergeben, aber noch nicht erfasst – jetzt anlegen", "info")
        return redirect(url_for("new", inv_no=inv_no))
    raise InventoryError(f"{inv_no} ist unbekannt und wurde nie vergeben")


@app.route("/stocktake")
def stocktake_page():
    st = stocktake.current()
    if not st:
        return render_template("stocktake_start.html", finished=stocktake.finished(),
                               key_date=date(date.today().year - 1, 12, 31))
    done = stocktake.lines(st["id"])
    it = line = None
    if request.args.get("inv_no"):
        try:
            it = store.get(request.args["inv_no"])
        except InventoryError:
            pass
        if not it:
            flash("Position nicht gefunden", "error")
        elif it["status"] != "active":
            flash(f"{it['inv_no']} ist als Abgang gebucht", "error")
            it = None
    if it:
        line = next((l for l in done if l["item_id"] == it["id"]), None)
    return render_template(
        "stocktake.html", st=st, item=it, line=line, done=done,
        open=stocktake.open_items(st["id"]), conditions=stocktake.CONDITIONS,
        locations=store.locations(st["started_at"]),
        location=(it["location"] or session.get("location", "")) if it else "")


@app.post("/stocktake/start")
def stocktake_start():
    try:
        key_date = date.fromisoformat(request.form.get("key_date", ""))
    except ValueError:
        raise InventoryError("Stichtag fehlt")
    stocktake.start(request.form.get("name", ""), key_date)
    return redirect(url_for("stocktake_page"))


@app.post("/stocktake/confirm")
def stocktake_confirm():
    f = request.form
    it = stocktake.confirm(int(f["stocktake_id"]), f["inv_no"], f.get("location", ""),
                           f.get("condition", ""), f.get("serial_no"), f.get("note"))
    session["location"] = it["location"]  # default for the next item
    flash(f"{it['inv_no']} {it['name']} bestätigt: {it['location']}", "ok")
    return redirect(url_for("stocktake_page"))


@app.post("/stocktake/finish")
def stocktake_finish():
    stocktake_id = int(request.form["stocktake_id"])
    missing = stocktake.finish(stocktake_id)
    flash(f"Inventur abgeschlossen, {missing} Positionen nicht gefunden", "ok")
    return redirect(url_for("stocktake_result", stocktake_id=stocktake_id))


@app.route("/stocktake/<int:stocktake_id>")
def stocktake_result(stocktake_id):
    st = stocktake.get(stocktake_id)
    if not st or not st["finished_at"]:
        return redirect(url_for("stocktake_page"))
    lines = sorted(stocktake.lines(stocktake_id), key=lambda l: l["inv_no"])
    return render_template("stocktake_result.html", st=st, conditions=stocktake.CONDITIONS,
                           found=[l for l in lines if l["found"]],
                           missing=[l for l in lines if not l["found"]])


@app.route("/item/<inv_no>")
def item(inv_no):
    it = store.get(inv_no)
    if not it:
        raise InventoryError(f"{inv_no} nicht gefunden")
    voucher = store.voucher_info(it["voucher_id"]) if it["voucher_id"] else None
    return render_template("item.html", **form_context(
        item=it, voucher=voucher, history=store.history(it["id"]),
        status=STATUS, today=date.today(), autofocus_scan=True))


@app.post("/item/<inv_no>/edit")
def item_edit(inv_no):
    data = form_data(request.form)
    it = store.update(inv_no, data, reason=request.form.get("reason") or None)
    flash(f"{it['inv_no']} gespeichert", "ok")
    return redirect(url_for("item", inv_no=it["inv_no"]))


@app.post("/item/<inv_no>/print")
def item_print(inv_no):
    it = store.get(inv_no)
    if not it:
        raise InventoryError(f"{inv_no} nicht gefunden")
    if print_label(it):
        store.mark_printed(inv_no)
    return redirect(url_for("item", inv_no=it["inv_no"]))


@app.post("/item/<inv_no>/dispose")
def item_dispose(inv_no):
    reason = request.form.get("disposal_reason", "").strip()
    if not reason:
        raise InventoryError("Abgangsgrund fehlt")
    on = date.fromisoformat(request.form["disposal_date"]) if request.form.get("disposal_date") else None
    it = store.dispose(inv_no, reason, on)
    flash(f"Abgang {it['inv_no']} am {de_date(it['disposal_date'])} gebucht", "ok")
    return redirect(url_for("item", inv_no=it["inv_no"]))


@app.post("/item/<inv_no>/delete")
def item_delete(inv_no):
    reason = request.form.get("reason", "").strip()
    if not reason:
        raise InventoryError("Grund für das Löschen fehlt")
    store.delete(inv_no, reason)
    flash(f"{store.normalize(inv_no)} gelöscht – die Nummer bleibt vergeben "
          "und kann neu belegt werden", "ok")
    return redirect(url_for("scan"))


@app.post("/label/<inv_no>")
def blank_label(inv_no):
    """Reprint the blank label of a number that is reserved but not yet used."""
    inv_no = store.normalize(inv_no)
    if store.get(inv_no):
        return item_print(inv_no)
    if not store.is_reserved(inv_no):
        raise InventoryError(f"{inv_no} wurde noch nicht vergeben")
    print_label(inv_no)
    return redirect(url_for("new", inv_no=inv_no))


@app.route("/new", methods=["GET", "POST"])
def new():
    if request.method == "POST":
        data = form_data(request.form)
        inv_no = request.form.get("inv_no") or None
        it = store.create(data, inv_no=inv_no)
        flash(f"{it['inv_no']} angelegt", "ok")
        if request.form.get("print") and print_label(it):
            store.mark_printed(it["inv_no"])
        return redirect(url_for("item", inv_no=it["inv_no"]))
    inv_no = request.args.get("inv_no")
    if inv_no:
        inv_no = store.normalize(inv_no)
    return render_template("new.html", **form_context(
        item={"origin": "purchase"}, inv_no=inv_no))


def filtered_items():
    args = request.args
    unseen = date.fromisoformat(args["unseen"]) if args.get("unseen") else None
    return store.list_items(include_disposed=bool(args.get("all")),
                            search=args.get("q") or None, unseen_since=unseen)


@app.route("/list")
def item_list():
    items = filtered_items()
    total = sum((i["acquisition_value"] or 0) for i in items if i["origin"] == "purchase")
    total_transfer = sum((i["transfer_value"] or 0) for i in items if i["origin"] != "purchase")
    return render_template("list.html", items=items, origins=store.ORIGINS,
                           status=STATUS, total=total, total_transfer=total_transfer,
                           args=request.args)


@app.route("/list.csv")
def item_list_csv():
    cols = ["inv_no", *store.FIELDS, "status", "disposal_date", "disposal_reason", "last_seen"]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(cols)
    for i in filtered_items():
        row = []
        for c in cols:
            v = i[c]
            if c in MONEY_FIELDS and v is not None:
                v = euro(v)
            row.append("" if v is None else v)
        w.writerow(row)
    name = f"inventar_{date.today():%Y%m%d}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


@app.route("/series", methods=["GET", "POST"])
def series():
    if request.method == "POST":
        count = int(request.form.get("count") or 0)
        if not 1 <= count <= 100:
            raise InventoryError("Anzahl zwischen 1 und 100")
        inv_nos = store.reserve(count)
        try:
            labels.send("".join(labels.render(n) for n in inv_nos))
            flash(f"{count} Etiketten gedruckt: {inv_nos[0]} – {inv_nos[-1]}", "ok")
        except OSError as e:
            flash(f"Drucker nicht erreichbar ({e}). Die Nummern {inv_nos[0]} – {inv_nos[-1]} "
                  "sind trotzdem vergeben; einzeln nachdrucken über „Neu“ mit der Nummer "
                  "oder per Scan", "error")
        return redirect(url_for("series"))
    return render_template("series.html")


def lan_address() -> str:
    """Address of this machine in the local network (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return socket.gethostname()


def main():
    ap = argparse.ArgumentParser(description="Inventar-Weboberfläche")
    ap.add_argument("--port", type=int, default=5005)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--lan", action="store_true",
                    help="im lokalen Netz erreichbar, mit Passwort")
    args = ap.parse_args()
    host = "127.0.0.1"
    if args.lan:
        if args.debug:
            ap.error("--debug und --lan schließen sich aus")
        host = "0.0.0.0"
        app.config["PASSWORD"] = (os.environ.get("INVENTORY_PASSWORD", "").strip()
                                  or secrets.token_hex(4))
        print(f"Tablet:   http://{lan_address()}:{args.port}/\n"
              f"Passwort: {app.config['PASSWORD']}", flush=True)
    app.run(host=host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
