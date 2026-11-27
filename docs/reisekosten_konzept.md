# Reisekosten – Konzept (Entwurf)

Stand: 2026-11-27. Noch nicht umgesetzt; erster Testfall ist die EMV-Reise
nach Offenbach (23.–25.11.2026).

---

## 1. Ziel

Eine Dienstreise wird **einmal** erfasst. Daraus entstehen:

1. die **interne Reisekostenabrechnung** für die Buchhaltung: nur die von
   der UG getragenen Kosten (Leihwagen, Miete des GF-Pkw, Tanken, Bahn,
   Hotel, Nebenkosten),
2. ein **Nachweis der Verpflegungspauschalen** für die private
   Steuererklärung – diese werden **nicht** über die UG erstattet, sondern
   privat geltend gemacht,
3. die **Weiterberechnung an den Kunden** nach AGB § 9.3 (Reisekosten nach
   Aufwand, Pkw 0,50 EUR/km) als Positionen auf der Rechnung zur PO.

Entscheidungen (2026-11-27):

- Fahrten im Projektkontext werden auf die Kunden-PO berechnet. Das ist kein
  Entgegenkommen, die Reisen waren angefragt; der Kunde hat die AGB. Hat er
  Probleme mit Positionen außerhalb der PO, meldet er sich.
- Fahrzeug: bis zum Firmenwagen (Tesla, kommt erst) der Privat-Pkw von TK,
  den die UG nach einem **Mietvertrag mit dem GF** mietet: 60 EUR je Tag,
  voll übernommen / voll übergeben (Tanken trägt die UG). Im Einzelfall ein
  Leihwagen, den die UG bezahlt (Salzkotten, 12.11.2026).
- Salzkotten (Leihwagen): Weiterberechnung nach Beleg.
- **Ab Ende Dezember 2026** ist der Privat-Pkw weg (Firmenwagen). Danach
  laufen über die UG nur noch Reisezeit (Zeitlog), Verpflegungsaufwand und
  Hotel; die Fahrzeugkosten stecken in den Firmenwagenkosten. Der Fall
  `gf_rental` ist damit eine Übergangslösung: die wenigen Reisen bis dahin
  von Hand abrechnen, im Modul nicht bauen. Die Verpflegungspauschalen
  wandern dann in die UG (Erstattung an TK, Eigenbeleg) statt in die private
  Steuererklärung.

Die **Reisezeit** ist nicht Teil dieses Moduls: Sie steht im Zeitlog
(`Travel time: …`) und wird über `timelog.py` / `invoice_po.py` mit 50 %
abgerechnet.

---

## 2. Ablage und Datenformat

Wie beim Invoicing: YAML in `python/invoicing/data/travel/` (git-ignored),
eine Datei je Reise, Nummernkreis `RK<Jahr><nnnn>`.

```yaml
trip:
  number:     "RK20260001"
  traveller:  "TK"                    # Operator-Code aus data/time/operators.yaml
  purpose:    "EMV-Test im Labor"
  destination: "Offenbach am Main"
  customer_po: "5000225603"           # leer = nicht weiterberechnen
  depart:     "2026-11-23 15:00"
  return:     "2026-11-25 20:30"

transport:
  - kind: car                         # car | rail | flight | taxi | other
    vehicle: gf_rental                # gf_rental | rental | company (siehe 3.1)
    days: 3                           # nur gf_rental: Miettage
    fuel:                             # Tankbelege (voll übergeben)
      - amount: 0.00
        vat_rate: 19
        receipt: ""
    rebill: km                        # km (AGB-Satz) | receipts
    km: 0                             # Hin + Rück + vor Ort
  # - kind: rail
  #   amount: 0.00
  #   receipt: "belege/2026-11/db_ticket.pdf"

accommodation:
  - nights: 2
    amount: 0.00                      # brutto laut Beleg
    vat_rate: 7
    breakfast_included: true          # führt zur Kürzung der Pauschalen
    receipt: "belege/2026-11/hotel_offenbach.pdf"

other:                                # Parken, Maut, ÖPNV, ...
  - text: "Parkhaus"
    amount: 0.00
    vat_rate: 19
    receipt: ""

meals_provided:                       # vom Kunden/Labor gestellte Mahlzeiten
  # - date: "2026-11-24"
  #   meal: lunch                     # breakfast | lunch | dinner

rebill:                               # Weiterberechnung an den Kunden
  car_rate: 0.50                      # EUR/km, AGB § 9.3
  include: [transport, accommodation, other]   # Verpflegung i. d. R. nicht
  invoice: ""                         # wird beim Abrechnen gesetzt (wie im Zeitlog)
```

**Vorschlag aus dem Zeitlog:** `travel.py new --from-timelog 2026-11-23..2026-11-25`
legt die Datei an und übernimmt Abfahrt/Rückkehr aus den `Travel time`-Einträgen
(erster Start, letztes Ende), Ziel aus dem Tasktext. Km und Belege trägt man
nach.

---

## 3. Interne Abrechnung

### 3.1 Berechnung

- **Fahrtkosten:**
  - `gf_rental` → Miettage × Tagessatz aus dem Mietvertrag (60 EUR) plus
    Tankbelege; die UG bucht die Miete (Abrechnung/Gutschrift an TK als
    Vermieter, siehe 3.2) und die Tankbelege,
  - `rental` → Beleg (Miete, Tanken) wird von der UG gebucht,
  - `company` → nichts (Kosten stecken in den Fahrzeugkosten),
  - Bahn/Flug/Taxi → Beleg.
- **Übernachtung:** Beleg, Frühstück herausrechnen, falls nicht separat
  ausgewiesen.
- **Verpflegungsmehraufwand:** nur im Nachweis der Pauschalen (privat), nach
  Abwesenheit je Kalendertag (An-/Abreisetag, Tage > 8 h, volle Tage),
  Kürzung für gestellte Mahlzeiten (Frühstück, Mittag, Abend).
- **Nebenkosten:** Beleg.

Die Sätze (Kilometersatz, Pauschalen, Kürzungen) gehören **nicht in den
Code**, sondern in `config/travel_rates.yaml`, je Jahr:

```yaml
2026:
  gf_car_rental_day: 60.00   # Mietvertrag UG ./. TK
  meals:
    partial_day: 14.00     # An-/Abreisetag, > 8 h
    full_day:    28.00
  deduction:               # Anteil der vollen Tagespauschale
    breakfast: 0.20
    lunch:     0.40
    dinner:    0.40
```

Die Werte oben sind der bekannte Stand und **vor dem Bau gegen die aktuelle
Rechtslage 2026 zu prüfen**.

### 3.2 Ausgabe

- PDF „Reisekostenabrechnung“ im Firmenlayout (`python/reporting/firmenlayout.py`,
  wie der Leistungsnachweis), Belegliste als Anhang.
- Die Belege (Hotel, Bahn, Leihwagen, Tanken) werden wie gewohnt als
  Eingangsbelege gebucht; die Reise verweist nur auf sie.
- Miete des GF-Pkw: Abrechnung je Reise (oder Monat) über die Miettage – als
  Rechnung von TK an die UG oder als Gutschrift/Eigenbeleg der UG über die
  Logik von `create_self_voucher.py`; Form mit dem Steuerberater klären.
- Jahresliste der Reisen mit Verpflegungspauschalen als Nachweis für die
  private Steuererklärung; dieselbe Liste summiert die Mieteinnahmen aus dem
  GF-Pkw (privat zu versteuern).
- Kontierung (SKR03, Reisekosten Arbeitnehmer bzw. Unternehmer, getrennt nach
  Fahrt/Verpflegung/Übernachtung) mit dem Steuerberater abstimmen und als
  Buchungsregel hinterlegen.

---

## 4. Weiterberechnung an den Kunden

- Sätze aus `rebill:` (Standard: AGB § 9.3), Belegkosten **netto**.
  `rebill: km` → km × 0,50 EUR, `rebill: receipts` → Belege (Leihwagen:
  Miete + Tanken). Salzkotten: Belege. GF-Pkw: km × 0,50 EUR
  (siehe 4.1).
- Erweiterung `invoice_po.py … --expenses RK20260001` hängt Positionen an,
  z. B. „Travel expenses RK20260001: car 520 km × 0.50 EUR“, „Hotel, 2 nights“.
  Die Reise bekommt die Rechnungsnummer (`rebill.invoice`), damit sie nicht
  doppelt abgerechnet wird.
- Belegkopien als Anlage zur Rechnungsmail (`mail_invoice.py`), wie der
  Leistungsnachweis.
- USt: Weiterberechnete Reisekosten teilen die Behandlung der Hauptleistung
  (bei Sunlight: Reverse Charge, Kategorie AE) – im Factur-X-XML mitprüfen.

### 4.1 Offene Punkte

1. **PO-Prüfung:** `invoice_po.py` prüft streng gegen die PO-Lines.
   Reisekosten-Positionen laufen an dieser Prüfung vorbei (kein PO-Budget,
   kein `--force` nötig), werden aber in der Zusammenfassung getrennt
   ausgewiesen. Entschieden: Weiterberechnung auf der Rechnung zur PO.
2. **GF-Pkw beim Kunden:** km × 0,50 EUR nach AGB oder Miete + Tanken?
   Entschieden (2026-11-27): km × 0,50 EUR – vertraglich gedeckt, einfach
   nachvollziehbar, deckt Verschleiß; der Mietvertrag mit dem GF bleibt
   intern. Leihwagen nach Beleg.
2a. **Mietvertrag mit dem GF:** schriftlich, fremdüblicher Preis und
   tatsächliche Durchführung (Abrechnung, Zahlung) sind Voraussetzung, damit
   die Miete nicht als verdeckte Gewinnausschüttung gilt; privat sind die
   Mieteinnahmen zu versteuern. Mit dem Steuerberater abstimmen.
3. **Firmenwagen (Tesla):** ab Zulassung `vehicle: company`; intern keine
   Km-Erstattung, beim Kunden trotzdem km × 0,50 EUR.
4. **Mehrere Reisende** (z. B. CN): eine Datei je Person und Reise, oder
   `traveller` als Liste?
5. **Auslandsreisen:** Länderpauschalen (BMF-Tabelle) – erst bei Bedarf.

---

## 5. Umsetzungsschritte

1. `config/travel_rates.yaml` + `travel.py` mit `new`, `list`, `calc`
   (Ausgabe auf der Konsole), Testfälle Offenbach (GF-Pkw, Hotel) und
   Salzkotten (Leihwagen).
2. PDF-Abrechnung über `firmenlayout.py`.
3. Verweis auf die gebuchten Eingangsbelege in der DB; Mietabrechnung
   GF-Pkw; Jahresliste der Verpflegungspauschalen und Mieteinnahmen.
4. `invoice_po.py --expenses` und Anlagen in `mail_invoice.py`.
5. Menüeintrag in `menu.py`.
