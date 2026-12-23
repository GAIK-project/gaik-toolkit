"""Make the 15 invented invoices and their correct answers from the same data.

    python make_invoices.py      # writes invoices/*.pdf and answers.json

Every company, person and number is invented. Totals are calculated here, so a PDF and its
answers cannot disagree. Needs pymupdf.
"""

# ruff: noqa: E501
from __future__ import annotations

import json
import random
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
OUT = HERE / "invoices"
FOOTER = "Invented invoice for testing. All companies and numbers are made up."


def dec(value) -> Decimal:
    return Decimal(str(value))


def money(value) -> Decimal:
    return dec(value).quantize(Decimal("0.01"), ROUND_HALF_UP)


def number(value, thousands: str, decimal: str, places: int = 2) -> str:
    text = f"{dec(value):,.{places}f}"
    return text.replace(",", "T").replace(".", decimal).replace("T", thousands)


def english(value, places=2):
    return number(value, ",", ".", places)


def finnish(value, places=2):
    return number(value, " ", ",", places)


def german(value, places=2):
    return number(value, ".", ",", places)


def short(value, decimal=".") -> str:
    return f"{dec(value).normalize():f}".replace(".", decimal)


def item(description, quantity, unit, unit_price, vat, discount=0, **printed) -> dict:
    """One line: the correct answers, and under "printed" what only the page shows."""
    total = money(dec(quantity) * dec(unit_price) * (100 - dec(discount)) / 100)
    return {
        "description": description,
        "quantity": dec(quantity),
        "unit": unit,
        "unit_price": dec(unit_price),
        "vat_rate": dec(vat),
        "line_total": total,
        "printed": {"discount": discount, **printed},
    }


def totals(items: list[dict], discount=0) -> dict:
    """Net, VAT per rate and total; a discount on the whole invoice lowers every rate's base."""
    by_rate: dict[Decimal, Decimal] = {}
    for line in items:
        by_rate[line["vat_rate"]] = by_rate.get(line["vat_rate"], dec(0)) + line["line_total"]
    lines_net = sum(by_rate.values())
    bases = {rate: money(base * (100 - dec(discount)) / 100) for rate, base in by_rate.items()}
    vat = {rate: money(base * rate / 100) for rate, base in bases.items()}
    net, tax = sum(bases.values()), sum(vat.values())
    return {"lines": lines_net, "bases": bases, "vat": vat, "net": net, "tax": tax,
            "total": net + tax}  # fmt: skip


class Page:
    """Text placed by hand on A4 pages: tables, headers and totals like on real invoices."""

    def __init__(self) -> None:
        self.doc = pymupdf.open()
        self.new_page()

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=595, height=842)
        self.page.insert_text((40, 822), FOOTER, fontsize=6.5, fontname="helv", color=(0.5,) * 3)
        self.y = 50

    def text(self, x, y, text, size=9, bold=False, right=False) -> None:
        font = "hebo" if bold else "helv"
        if right:
            x -= pymupdf.get_text_length(text, fontname=font, fontsize=size)
        self.page.insert_text((x, y), text, fontsize=size, fontname=font)

    def block(self, x, y, lines, size=9, step=13) -> float:
        for i, line in enumerate(lines):
            self.text(x, y + i * step, line.lstrip("*"), size, bold=line.startswith("*"))
        return y + len(lines) * step

    def pairs(self, x, y, pairs, gap=105, step=13) -> float:
        for i, (label, value) in enumerate(pairs):
            self.text(x, y + i * step, label)
            self.text(x + gap, y + i * step, value, bold=False)
        return y + len(pairs) * step

    def rule(self, y) -> None:
        self.page.draw_line((40, y), (555, y), width=0.6)

    def table(self, columns, rows, split_at=None, carried=None) -> None:
        """columns: (header, x, right aligned). A row is a list of cells or ("bold", text)."""

        def head():
            self.rule(self.y - 11)
            for name, x, right in columns:
                for i, part in enumerate(name.split("\n")):
                    self.text(x, self.y + i * 10, part, 8, True, right)
            self.y += 10 * max(name.count("\n") for name, _, _ in columns) + 5
            self.rule(self.y)
            self.y += 13

        head()
        for n, row in enumerate(rows):
            if split_at and n and n % split_at == 0:
                forward, brought, amount = carried(n)
                self.text(columns[1][1], self.y, forward, 8.5, True)
                self.text(columns[-1][1], self.y, amount, 8.5, True, True)
                self.new_page()
                self.y = 60
                head()
                self.text(columns[1][1], self.y, brought, 8.5, True)
                self.text(columns[-1][1], self.y, amount, 8.5, True, True)
                self.y += 14
            if isinstance(row, tuple):
                self.text(40, self.y, row[1], 9, True)
                if len(row) > 2:
                    self.text(columns[-1][1], self.y, row[2], 9, True, True)
                self.y += 16
                continue
            height = 1
            for (_, x, right), cell in zip(columns, row, strict=True):
                parts = str(cell).split("\n")
                height = max(height, len(parts))
                for i, part in enumerate(parts):
                    self.text(x, self.y + i * 11, part, 8.5, False, right)
            self.y += 11 * height + 4
        self.rule(self.y - 8)
        self.y += 10

    def sums(self, rows, x=370, step=14) -> None:
        for label, value, *bold in rows:
            self.text(x, self.y, label, 9, bool(bold))
            self.text(555, self.y, value, 9, bool(bold), True)
            self.y += step
        self.y += 10


INVOICES: dict[str, tuple[str, dict, list[dict], Page]] = {}


def add(name, what, items, sums, page, *, sign=1, scanned=False, **header) -> None:
    answers = {
        **{k: header.get(k) for k in ("invoice_number", "invoice_date", "due_date", "supplier",
                                      "customer", "purchase_order", "currency")},
        "net_total": sign * sums["net"],
        "vat_total": sign * sums["tax"],
        "total": sign * sums["total"],
    }  # fmt: skip
    lines = []
    for line in items:
        row = {k: v for k, v in line.items() if k != "printed"}
        row["quantity"], row["line_total"] = sign * row["quantity"], sign * row["line_total"]
        lines.append(row)
    INVOICES[name] = (what, answers, lines, page, scanned)


def simple_english() -> None:
    items = [
        item("Oak shelf board 80 cm", 6, "pcs", "24.50", 20),
        item("Wall bracket, black", 12, "pcs", "3.75", 20),
        item("Delivery", 1, "pcs", "18.00", 20),
    ]
    s, p = totals(items), Page()
    p.block(
        40, 60, ["*Samplewood Supplies Ltd", "4 Mockingbird Yard, Testford", "VAT no. GB000000000"]
    )
    p.text(400, 60, "INVOICE", 18, True)
    p.pairs(370, 90, [("Invoice number", "SW-20418"), ("Invoice date", "14 October 2026"),
                      ("Due date", "13 November 2026"), ("Your order", "PO-7731")], 95)  # fmt: skip
    p.block(40, 130, ["Bill to", "*Placeholder Interiors Ltd", "19 Example Street, Testford"])
    p.y = 200
    p.table(
        [("Description", 40, False), ("Qty", 300, True), ("Unit", 325, False),
         ("Unit price", 430, True), ("VAT", 480, True), ("Amount", 555, True)],
        [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]), "20%",
          english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Net total GBP", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total GBP", english(s["total"]), 1)])  # fmt: skip
    add("01-simple-english", "Simple invoice in English", items, s, p,
        invoice_number="SW-20418", invoice_date="2026-10-14", due_date="2026-11-13",
        supplier="Samplewood Supplies Ltd", customer="Placeholder Interiors Ltd",
        purchase_order="PO-7731", currency="GBP")  # fmt: skip


def simple_finnish() -> None:
    items = [
        item("Pumpun vuosihuolto", "3.5", "h", "78.00", "25.5"),
        item("Tiivistesarja DN50", 4, "kpl", "18.90", "25.5"),
        item("Voiteluöljy", "12.5", "l", "9.64", "25.5"),
        item("Matkakulut", 86, "km", "0.55", "25.5"),
    ]
    s, p = totals(items), Page()
    p.text(40, 60, "LASKU", 18, True)
    p.block(
        40, 85, ["*Kuvitteellinen Huolto Oy", "Mallitie 3, 00000 Esimerkkilä", "Y-tunnus 0000000-0"]
    )
    p.pairs(330, 60, [("Laskun numero", "2026-1187"), ("Laskun päiväys", "3.11.2026"),
                      ("Toimituspäivä", "28.10.2026"), ("Eräpäivä", "17.11.2026"),
                      ("Viitenumero", "11870 00003"), ("Asiakasnumero", "40215"),
                      ("Tilausnumeronne", "T-5520")])  # fmt: skip
    p.block(40, 160, ["Laskutusosoite", "*Keksitty Paperi Oyj", "PL 12, 00000 Esimerkkilä"])
    p.y = 230
    p.table(
        [("Tuote", 40, False), ("Määrä", 290, True), ("Yks.", 305, False),
         ("À-hinta EUR", 410, True), ("Alv %", 465, True), ("Yhteensä EUR", 555, True)],
        [[i["description"], short(i["quantity"], ","), i["unit"], finnish(i["unit_price"]),
          "25,5", finnish(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Veroton yhteensä", finnish(s["net"])), ("Alv 25,5 %", finnish(s["tax"])),
            ("Maksettava EUR", finnish(s["total"]), 1)])  # fmt: skip
    add("02-simple-finnish", "Finnish invoice with decimal commas and several dates", items, s, p,
        invoice_number="2026-1187", invoice_date="2026-11-03", due_date="2026-11-17",
        supplier="Kuvitteellinen Huolto Oy", customer="Keksitty Paperi Oyj",
        purchase_order="T-5520", currency="EUR")  # fmt: skip


def german_thousands() -> None:
    items = [
        item("Edelstahlblech 2 mm", 25, "Stk", "1048.40", 19),
        item("Zuschnitt nach Zeichnung", 14, "Std", "92.00", 19),
        item("Verpackung und Fracht", 1, "psch", "385.00", 19),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Musterwerk Beispiel GmbH", "Probeweg 8, 00000 Musterstadt"])
    p.text(40, 175, "Rechnung RE-26/0934", 15, True)
    p.block(40, 110, ["*Fantasie Maschinenbau AG", "Einkauf, Postfach 77", "00000 Testhausen"])
    p.pairs(340, 60, [("Rechnungsdatum", "21.09.2026"), ("Lieferdatum", "16.09.2026"),
                      ("Kundennummer", "103377"), ("Ihre Bestellung", "4500098812"),
                      ("Unser Auftrag", "AB-61209"), ("Zahlbar bis", "21.10.2026")])  # fmt: skip
    p.y = 215
    p.table(
        [("Pos.", 40, False), ("Artikel-Nr.", 70, False), ("Bezeichnung", 140, False),
         ("Menge", 330, True), ("Einh.", 345, False), ("Einzelpreis", 450, True),
         ("Gesamtpreis", 555, True)],
        [[str(n * 10), code, i["description"], short(i["quantity"]), i["unit"],
          german(i["unit_price"]), german(i["line_total"])]
         for n, (i, code) in enumerate(zip(items, ("ES-2002", "DL-0114", "FR-0001"), strict=True), 1)],
    )  # fmt: skip
    p.sums([("Nettobetrag", german(s["net"]) + " EUR"), ("zzgl. 19 % MwSt.", german(s["tax"]) + " EUR"),
            ("Rechnungsbetrag", german(s["total"]) + " EUR", 1)])  # fmt: skip
    p.text(40, p.y, "Bei Zahlung bis 01.10.2026 gewähren wir 2 % Skonto.")
    add("03-german-thousands", "German invoice with points as thousands separators", items, s, p,
        invoice_number="RE-26/0934", invoice_date="2026-09-21", due_date="2026-10-21",
        supplier="Musterwerk Beispiel GmbH", customer="Fantasie Maschinenbau AG",
        purchase_order="4500098812", currency="EUR")  # fmt: skip


def us_dates() -> None:
    items = [
        item("Conference badge, printed", 250, "ea", "1.85", "8.25"),
        item("Lanyard, blue", 250, "ea", "0.94", "8.25"),
        item("Setup fee", 1, "ea", "75.00", "8.25"),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Demo Print Works Inc.", "200 Sample Ave, Testville"])
    p.text(430, 60, "INVOICE", 16, True)
    p.pairs(370, 90, [("Invoice #", "10-55821"), ("Date", "09/04/2026"), ("Due", "10/04/2026"),
                      ("P.O. #", "EVT-2209"), ("Ship date", "09/02/2026")], 90)  # fmt: skip
    p.block(40, 110, ["Sold to", "*Imaginary Events LLC", "8 Mock Plaza, Testville"])
    p.y = 190
    p.table(
        [("Qty", 65, True), ("Unit", 80, False), ("Description", 120, False),
         ("Price", 460, True), ("Extended", 555, True)],
        [[short(i["quantity"]), i["unit"], i["description"], "$" + english(i["unit_price"]),
          "$" + english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Subtotal", "$" + english(s["net"])), ("Sales tax 8.25%", "$" + english(s["tax"])),
            ("Total USD", "$" + english(s["total"]), 1)])  # fmt: skip
    add("04-us-dates", "US invoice with the month first in dates and one tax rate for all lines",
        items, s, p, invoice_number="10-55821", invoice_date="2026-09-04", due_date="2026-10-04",
        supplier="Demo Print Works Inc.", customer="Imaginary Events LLC",
        purchase_order="EVT-2209", currency="USD")  # fmt: skip


def long_table() -> None:
    rng = random.Random(7)
    parts = ("Hex bolt", "Hex nut", "Flat washer", "Spring washer", "Threaded rod", "Set screw")
    sizes = ("M5", "M6", "M8", "M10", "M12", "M16", "M20")
    items = [
        item(
            f"{part} {size}", rng.randrange(10, 900, 5), "pcs", dec(rng.randrange(4, 480)) / 100, 20
        )
        for part in parts
        for size in sizes
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Mock Fasteners Ltd", "Unit 9, Dummy Park, Testford"])
    p.pairs(350, 60, [("Invoice no.", "MF884102"), ("Invoice date", "30/09/2026"),
                      ("Payment due", "30/10/2026"), ("Customer PO", "88-1420")])  # fmt: skip
    p.block(40, 100, ["Invoice to", "*Pretend Assembly Ltd", "1 Trial Road, Testford"])
    p.y = 170

    def carried(n):
        return (
            "Carried forward",
            "Brought forward",
            english(sum(i["line_total"] for i in items[:n])),
        )

    p.table(
        [("Line", 40, False), ("Description", 75, False), ("Qty", 330, True), ("Unit", 345, False),
         ("Price", 450, True), ("Net GBP", 555, True)],
        [[str(n), i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]),
          english(i["line_total"])] for n, i in enumerate(items, 1)],
        split_at=28, carried=carried,
    )  # fmt: skip
    p.sums([("Net total", english(s["net"])), ("VAT at 20%", english(s["tax"])),
            ("Invoice total GBP", english(s["total"]), 1)])  # fmt: skip
    add("05-long-table", "42 lines over two pages with a carried-forward row", items, s, p,
        invoice_number="MF884102", invoice_date="2026-09-30", due_date="2026-10-30",
        supplier="Mock Fasteners Ltd", customer="Pretend Assembly Ltd",
        purchase_order="88-1420", currency="GBP")  # fmt: skip


def credit_note() -> None:
    items = [
        item("Office chair, grey", 2, "pcs", "189.00", 20),
        item("Desk lamp", 1, "pcs", "42.50", 20),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Fictional Furnishings Ltd", "77 Sample Lane, Testford"])
    p.text(390, 60, "CREDIT NOTE", 16, True)
    p.pairs(350, 90, [("Credit note no.", "CN-3021"), ("Date", "5 November 2026"),
                      ("Credits invoice", "INV-29877 of 12 October 2026"), ("Your order", "PO-1408")], 85)  # fmt: skip
    p.block(40, 110, ["Customer", "*Notional Offices Ltd", "2 Example Square, Testford"])
    p.y = 190
    p.table(
        [("Returned goods", 40, False), ("Qty", 300, True), ("Unit", 325, False),
         ("Unit price", 430, True), ("VAT", 480, True), ("Amount", 555, True)],
        [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]), "20%",
          english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Net", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total credited GBP", english(s["total"]), 1)])  # fmt: skip
    p.text(40, p.y, "The amount will be set off against your next payment.")
    add("06-credit-note", "Credit note whose amounts are printed without a minus sign",
        items, s, p, sign=-1, invoice_number="CN-3021", invoice_date="2026-11-05",
        supplier="Fictional Furnishings Ltd", customer="Notional Offices Ltd",
        purchase_order="PO-1408", currency="GBP")  # fmt: skip


def missing_values() -> None:
    items = [
        item("Translation Finnish to English", 1840, "words", "0.14", "25.5"),
        item("Proofreading", 2, "h", "65.00", "25.5"),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Studio Made-Up Words Oy", "Example Quay 5, 00000 Esimerkkilä"])
    p.pairs(340, 60, [("Invoice", "77"), ("Date", "19.10.2026"), ("Terms", "14 days net"),
                      ("Our reference", "Job 2026-310"), ("Your contact", "Purchasing")])  # fmt: skip
    p.block(40, 110, ["To", "*Invented Exports Oy", "Trial Street 14, 00000 Esimerkkilä"])
    p.y = 190
    p.table(
        [("Work", 40, False), ("Quantity", 330, True), ("Unit", 345, False), ("Price", 450, True),
         ("EUR", 555, True)],
        [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]),
          english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Total without VAT", english(s["net"])), ("VAT 25.5%", english(s["tax"])),
            ("To pay EUR", english(s["total"]), 1)])  # fmt: skip
    add("07-missing-values", "No due date (only payment terms) and no order number of the customer",
        items, s, p, invoice_number="77", invoice_date="2026-10-19",
        supplier="Studio Made-Up Words Oy", customer="Invented Exports Oy", currency="EUR")  # fmt: skip


def mixed_vat() -> None:
    items = [
        item("Kahvi, tumma paahto 500 g", 24, "pkt", "6.20", "13.5"),
        item("Kertakäyttömuki 2,5 dl", 1000, "kpl", "0.08", "25.5"),
        item("Kahvinkeittimen huolto", "1.5", "h", "72.00", "25.5"),
        item("Leivonnaiset, lajitelma", 3, "ltk", "28.40", "13.5"),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Keksityn Kahvin Tukku Oy", "Kokeilukatu 21, 00000 Esimerkkilä"])
    p.text(330, 60, "LASKU 660124", 14, True)
    p.pairs(330, 85, [("Päivämäärä", "7.10.2026"), ("Eräpäivä", "21.10.2026"),
                      ("Tilauksenne", "KEITTIÖ-10"), ("Viite", "6601 24008")])  # fmt: skip
    p.block(40, 110, ["Asiakas", "*Olematon Toimisto Oy", "Näytetie 6, 00000 Esimerkkilä"])
    p.y = 190
    p.table(
        [("Tuote", 40, False), ("Määrä", 240, True), ("Yks.", 250, False),
         ("Hinta\nveroton", 330, True), ("Alv %", 370, True), ("Yhteensä\nveroton", 435, True),
         ("Alv EUR", 490, True), ("Yhteensä\nsis. alv", 555, True)],
        [[i["description"], short(i["quantity"], ","), i["unit"], finnish(i["unit_price"]),
          short(i["vat_rate"], ","), finnish(i["line_total"]),
          finnish(money(i["line_total"] * i["vat_rate"] / 100)),
          finnish(i["line_total"] + money(i["line_total"] * i["vat_rate"] / 100))] for i in items],
    )  # fmt: skip
    rows = []
    for rate in sorted(s["bases"]):
        rows.append(
            (f"Alv {short(rate, ',')} % / {finnish(s['bases'][rate])}", finnish(s["vat"][rate]))
        )
    p.sums([*rows, ("Veroton", finnish(s["net"])), ("Alv yhteensä", finnish(s["tax"])),
            ("Yhteensä EUR", finnish(s["total"]), 1)])  # fmt: skip
    add("08-mixed-vat", "Two VAT rates, with prices shown both without and with VAT",
        items, s, p, invoice_number="660124", invoice_date="2026-10-07", due_date="2026-10-21",
        supplier="Keksityn Kahvin Tukku Oy", customer="Olematon Toimisto Oy",
        purchase_order="KEITTIÖ-10", currency="EUR")  # fmt: skip


def discounts() -> None:
    items = [
        item("Laser toner, black", 10, "pcs", "84.00", 20, 15),
        item("Copy paper A4, box", 40, "box", "21.50", 20, 10),
        item("Label roll 100 x 50 mm", 24, "roll", "6.95", 20),
    ]
    s, p = totals(items, discount=3), Page()
    p.block(40, 60, ["*Placeholder Office Supply Ltd", "3 Dummy Way, Testford"])
    p.pairs(350, 60, [("Invoice", "OS-118834"), ("Invoice date", "2026-10-26"),
                      ("Due date", "2026-11-25"), ("Purchase order", "PR/2026/441")])  # fmt: skip
    p.block(40, 100, ["Invoice address", "*Hypothetical Legal LLP", "50 Mock Court, Testford"])
    p.y = 175
    p.table(
        [("Description", 40, False), ("Qty", 250, True), ("Unit", 262, False),
         ("List price", 350, True), ("Disc.", 390, True), ("Your price", 465, True),
         ("Net amount", 555, True)],
        [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]),
          f"{i['printed']['discount']}%" if i["printed"]["discount"] else "-",
          english(i["unit_price"] * (100 - i["printed"]["discount"]) / 100, 3),
          english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Sum of lines", english(s["lines"])),
            ("Contract discount 3%", "-" + english(s["lines"] - s["net"])),
            ("Net total", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total GBP", english(s["total"]), 1)])  # fmt: skip
    add("09-discounts", "Discounts on single lines and on the whole invoice", items, s, p,
        invoice_number="OS-118834", invoice_date="2026-10-26", due_date="2026-11-25",
        supplier="Placeholder Office Supply Ltd", customer="Hypothetical Legal LLP",
        purchase_order="PR/2026/441", currency="GBP")  # fmt: skip


def partly_delivered() -> None:
    items = [
        item("Filter cartridge 10 micron", 30, "pcs", "14.20", 20, ordered=50, left=20),
        item("Filter housing, steel", 4, "pcs", "212.00", 20, ordered=4, left=0),
        item("O-ring kit", 15, "set", "7.35", 20, ordered=25, left=10),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Testbed Filtration Ltd", "12 Specimen Road, Testford"])
    p.pairs(340, 60, [("Invoice number", "TF-70091"), ("Tax date", "22 October 2026"),
                      ("Order date", "1 October 2026"), ("Due", "21 November 2026"),
                      ("Your PO", "MNT-3107"), ("Our order", "SO-558210")])  # fmt: skip
    p.block(40, 110, ["Customer", "*Imagined Waterworks Ltd", "Pump House, Testford"])
    p.y = 190
    p.table(
        [("Item", 40, False), ("Ordered", 270, True), ("Delivered", 330, True),
         ("To follow", 385, True), ("Unit", 400, False), ("Price", 475, True), ("Net", 555, True)],
        [[i["description"], str(i["printed"]["ordered"]), short(i["quantity"]),
          str(i["printed"]["left"]), i["unit"], english(i["unit_price"]), english(i["line_total"])]
         for i in items],
    )  # fmt: skip
    p.sums([("Goods total", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Invoice total GBP", english(s["total"]), 1)])  # fmt: skip
    add("10-partly-delivered", "Ordered, delivered and remaining quantities side by side",
        items, s, p, invoice_number="TF-70091", invoice_date="2026-10-22", due_date="2026-11-21",
        supplier="Testbed Filtration Ltd", customer="Imagined Waterworks Ltd",
        purchase_order="MNT-3107", currency="GBP")  # fmt: skip


def price_per_hundred() -> None:
    items = [
        item("Cable tie 200 mm", 4000, "pcs", "0.031", 20, per=100),
        item("Installation cable 3 x 1.5", 350, "m", "0.864", 20, per=100),
        item("Junction box IP65", 25, "pcs", "4.60", 20, per=1),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Mockup Electrical Wholesale Ltd", "8 Prototype Street, Testford"])
    p.pairs(340, 60, [("Invoice no.", "ME/26/20711"), ("Date", "12.10.2026"),
                      ("Payable by", "11.11.2026"), ("Order ref.", "SITE-14-0092")])  # fmt: skip
    p.block(40, 100, ["Account", "*Unreal Electrics Ltd", "31 Example Hill, Testford"])
    p.y = 175
    p.table(
        [("Code", 40, False), ("Description", 95, False), ("Quantity", 320, True),
         ("Unit", 332, False), ("Price", 420, True), ("Per", 460, True), ("Net", 555, True)],
        [[code, i["description"], short(i["quantity"]), i["unit"],
          english(i["unit_price"] * i["printed"]["per"]), str(i["printed"]["per"]),
          english(i["line_total"])]
         for i, code in zip(items, ("CT200", "CB315", "JB65"), strict=True)],
    )  # fmt: skip
    p.sums([("Net total", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total GBP", english(s["total"]), 1)])  # fmt: skip
    add("11-price-per-hundred", "Prices given for 100 units", items, s, p,
        invoice_number="ME/26/20711", invoice_date="2026-10-12", due_date="2026-11-11",
        supplier="Mockup Electrical Wholesale Ltd", customer="Unreal Electrics Ltd",
        purchase_order="SITE-14-0092", currency="GBP")  # fmt: skip


def groups() -> None:
    goods = [
        item("Heat pump unit 8 kW", 1, "pcs", "3950.00", 20),
        item("Mounting frame", 1, "pcs", "145.00", 20),
    ]
    work = [
        item("Installation, technician", 9, "h", "58.00", 20),
        item("Installation, assistant", 6, "h", "39.00", 20),
        item("Waste removal", 1, "job", "85.00", 20),
    ]
    items = goods + work
    s, p = totals(items), Page()

    def rows(group):
        return [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]),
                 english(i["line_total"])] for i in group]  # fmt: skip

    p.block(40, 60, ["*Example Climate Services Ltd", "6 Trial Close, Testford"])
    p.pairs(340, 60, [("Invoice", "26-0418"), ("Invoice date", "2 November 2026"),
                      ("Work finished", "29 October 2026"), ("Due date", "16 November 2026"),
                      ("Your order", "BLD-77")])  # fmt: skip
    p.block(40, 110, ["Client", "*Nonexistent Housing Association", "Block C, Testford"])
    p.y = 190
    p.table(
        [("Description", 40, False), ("Qty", 320, True), ("Unit", 335, False),
         ("Rate", 445, True), ("Net GBP", 555, True)],
        [("bold", "A. Equipment"), *rows(goods),
         ("bold", "Subtotal equipment", english(sum(i["line_total"] for i in goods))),
         ("bold", "B. Work"), *rows(work),
         ("bold", "Subtotal work", english(sum(i["line_total"] for i in work)))],
    )  # fmt: skip
    p.sums([("Net total", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total GBP", english(s["total"]), 1)])  # fmt: skip
    add("12-groups", "Lines in two groups with headings and subtotals", items, s, p,
        invoice_number="26-0418", invoice_date="2026-11-02", due_date="2026-11-16",
        supplier="Example Climate Services Ltd", customer="Nonexistent Housing Association",
        purchase_order="BLD-77", currency="GBP")  # fmt: skip


def prepayment() -> None:
    items = [
        item("Exhibition stand, design", 1, "job", "2400.00", 20),
        item("Exhibition stand, build", 1, "job", "7850.00", 20),
        item("Storage", 3, "month", "120.00", 20),
    ]
    s, p = totals(items), Page()
    paid = dec("5000.00")
    p.block(40, 60, ["*Phantom Stands Ltd", "Hall 4, Mock Estate, Testford"])
    p.pairs(340, 60, [("Invoice", "PS-2291"), ("Issued", "9 October 2026"),
                      ("Pay by", "8 November 2026"), ("Your ref. / PO", "MKT-0615")])  # fmt: skip
    p.block(40, 110, ["Deliver to", "*Dummy Logistics Centre", "Gate 2, Testport"])
    p.block(300, 130, ["Invoice to", "*Supposed Robotics Ltd", "Finance, 10 Sample Row, Testford"])
    p.y = 205
    p.table(
        [("Description", 40, False), ("Qty", 320, True), ("Unit", 335, False),
         ("Price", 445, True), ("Net GBP", 555, True)],
        [[i["description"], short(i["quantity"]), i["unit"], english(i["unit_price"]),
          english(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Net", english(s["net"])), ("VAT 20%", english(s["tax"])),
            ("Total including VAT", english(s["total"])),
            ("Paid in advance 3 August 2026", "-" + english(paid)),
            ("Balance to pay GBP", english(s["total"] - paid), 1)])  # fmt: skip
    add("13-prepayment", "Advance payment deducted, and a separate delivery address",
        items, s, p, invoice_number="PS-2291", invoice_date="2026-10-09", due_date="2026-11-08",
        supplier="Phantom Stands Ltd", customer="Supposed Robotics Ltd",
        purchase_order="MKT-0615", currency="GBP")  # fmt: skip


def scan_swedish() -> None:
    items = [
        item("Snöröjning, parkering", 7, "tim", "890.00", 25),
        item("Sandning", 4, "tillfälle", "650.00", 25),
        item("Grus 0-8 mm", "2.4", "ton", "415.00", 25),
    ]
    s, p = totals(items), Page()
    p.block(40, 60, ["*Påhittad Fastighetsservice AB", "Provgatan 11, 000 00 Exempelstad"])
    p.text(390, 60, "FAKTURA", 16, True)
    p.pairs(350, 90, [("Fakturanummer", "50633"), ("Fakturadatum", "2026-11-30"),
                      ("Förfallodatum", "2026-12-30"), ("Er order", "FST-218"),
                      ("OCR-nummer", "5063300017")])  # fmt: skip
    p.block(40, 110, ["Kund", "*Fiktiva Bostäder AB", "Låtsasvägen 2, 000 00 Exempelstad"])
    p.y = 195
    p.table(
        [("Benämning", 40, False), ("Antal", 290, True), ("Enhet", 305, False),
         ("À-pris", 430, True), ("Moms", 475, True), ("Belopp SEK", 555, True)],
        [[i["description"], short(i["quantity"], ","), i["unit"], finnish(i["unit_price"]), "25 %",
          finnish(i["line_total"])] for i in items],
    )  # fmt: skip
    p.sums([("Netto", finnish(s["net"])), ("Moms 25 %", finnish(s["tax"])),
            ("Att betala SEK", finnish(s["total"]), 1)])  # fmt: skip
    add("14-scan-swedish", "Scanned invoice in Swedish, slightly crooked", items, s, p,
        scanned=True, invoice_number="50633", invoice_date="2026-11-30", due_date="2026-12-30",
        supplier="Påhittad Fastighetsservice AB", customer="Fiktiva Bostäder AB",
        purchase_order="FST-218", currency="SEK")  # fmt: skip


def scan_long_descriptions() -> None:
    items = [
        item("Stainless pipe clamp 40-60 mm with rubber lining, set of 4", 16, "set", "11.80", 20),
        item("Ball valve 1/2 in, brass, max 25 bar, 90 degree lever", 9, "pcs", "17.45", 20),
        item("Service visit 26 October, 2 technicians", "5.5", "h", "61.00", 20),
    ]
    wrapped = ["Stainless pipe clamp 40-60 mm with\nrubber lining, set of 4",
               "Ball valve 1/2 in, brass, max 25 bar,\n90 degree lever",
               "Service visit 26 October,\n2 technicians"]  # fmt: skip
    s, p = totals(items), Page()
    p.block(40, 60, ["*Specimen Plumbing Ltd", "15 Dummy Drive, Testford"])
    p.pairs(340, 60, [("Invoice no.", "SP-08815"), ("Invoice date", "28 October 2026"),
                      ("Due date", "27 November 2026"), ("Your order", "R-1180")])  # fmt: skip
    p.block(40, 100, ["Customer", "*Make-Believe Hotels Ltd", "The Mock Hotel, Testford"])
    p.y = 175
    p.table(
        [("Description", 40, False), ("Qty", 300, True), ("Unit", 315, False),
         ("Price", 420, True), ("VAT", 465, True), ("Net", 555, True)],
        [[w, short(i["quantity"]), i["unit"], english(i["unit_price"]), "20%",
          english(i["line_total"])] for i, w in zip(items, wrapped, strict=True)],
    )  # fmt: skip
    p.sums([("Net", english(s["net"])), ("VAT", english(s["tax"])),
            ("Total GBP", english(s["total"]), 1)])  # fmt: skip
    add("15-scan-long-descriptions", "Scanned invoice with descriptions over two lines",
        items, s, p, scanned=True, invoice_number="SP-08815", invoice_date="2026-10-28",
        due_date="2026-11-27", supplier="Specimen Plumbing Ltd",
        customer="Make-Believe Hotels Ltd", purchase_order="R-1180", currency="GBP")  # fmt: skip


def as_scan(doc: pymupdf.Document) -> pymupdf.Document:
    """The page as a crooked grey picture without a text layer."""
    pixels = doc[0].get_pixmap(dpi=130, colorspace=pymupdf.csGRAY)
    picture = pixels.tobytes("jpeg", jpg_quality=45)
    flat = pymupdf.open()
    flat.new_page(width=595, height=842).insert_image((0, 0, 595, 842), stream=picture)
    scan = pymupdf.open()
    page = scan.new_page(width=595, height=842)
    matrix = pymupdf.Matrix(130 / 72, 130 / 72).prerotate(1.6)
    crooked = flat[0].get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY)
    page.insert_image(page.rect, stream=crooked.tobytes("jpeg", jpg_quality=45))
    return scan


def main() -> None:
    for make in (simple_english, simple_finnish, german_thousands, us_dates, long_table,
                 credit_note, missing_values, mixed_vat, discounts, partly_delivered,
                 price_per_hundred, groups, prepayment, scan_swedish, scan_long_descriptions):  # fmt: skip
        make()
    OUT.mkdir(exist_ok=True)
    answers = []
    for name, (what, header, lines, page, scanned) in INVOICES.items():
        doc = as_scan(page.doc) if scanned else page.doc
        doc.set_metadata({})
        doc.save(OUT / f"{name}.pdf", garbage=4, deflate=True, no_new_id=True)
        answers.append({"file": f"{name}.pdf", "what": what, "scanned": scanned,
                        "answers": {**header, "line_items": lines}})  # fmt: skip
    text = json.dumps(answers, indent=1, ensure_ascii=False, default=float)
    (HERE / "answers.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{len(answers)} invoices, {sum(len(a['answers']['line_items']) for a in answers)} lines")


if __name__ == "__main__":
    main()
