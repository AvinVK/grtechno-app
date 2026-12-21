"""The on-screen view of the monthly Excel reports (kohal, 2026-12-16: "for some of the subtabs, it only gives download excel option and doesnt
show the data/preview below ... show data for all subtabs in report").

It is made from the very sheets the Excel file is written from (app/reports.py), so what is on screen and what is downloaded cannot disagree.
Nothing is worked out here: each cell is only turned into the text to show. A table sheet is shown as one card a row - CARDS says which columns
make the card's title, its second line and its figure; every column is behind "More". A summary sheet (label and figure pairs) is shown as is."""

import re
from datetime import date, datetime
from decimal import Decimal

# (report, sheet) -> which columns make a row's card: "title" and "sub" are column numbers (a negative one counts from the end), "value" the
# figure on the right, "unit" maps a quantity column to the column holding its unit. "header" is where the table starts when rows sit above it.
CARDS = {
    ("leads", "New leads"): {"title": [2, 3], "sub": [1, 10, 7], "value": 11},
    ("leads", "Site surveys"): {"title": [2], "sub": [1, 3, 9]},
    ("leads", "Quotes sent"): {"title": [2], "sub": [1, 3, 6], "value": 5},
    ("leads", "Negotiations"): {"title": [2], "sub": [1, 4, 7], "value": 6},
    ("leads", "Won and lost"): {"title": [3], "sub": [1, 2, 4], "value": 6},
    ("leads", "Stage movements"): {"title": [2], "sub": [0, 4]},
    ("payroll", "Daily wages"): {"title": [0], "sub": [4, 5, 9], "value": 7},
    ("payroll", "Attendance (daily wages)"): {"title": [0], "sub": [-3, -2, -1]},
    ("payroll", "Salaried"): {"title": [0], "sub": [1, 4, 6], "value": 3},
    ("payroll", "Payments"): {"title": [1], "sub": [0, 2, 6], "value": 5},
    ("projects", "Summary"): {"title": [0, 1], "sub": [2, 3, 14], "value": 13, "header": "Project"},
    ("projects", "Materials used"): {"title": [3], "sub": [2, 0, 4, 5], "value": 8, "unit": {5: 6}},
    ("projects", "Attendance"): {"title": [2], "sub": [0, 4, 5], "value": 7},
    ("projects", "Attendance by day"): {"title": [3], "sub": [2, 0, 4, 7]},
    ("projects", "Expenses"): {"title": [3, 4], "sub": [2, 0, 5], "value": 6},
    ("projects", "Commission"): {"title": [3], "sub": [2, 0, 4], "value": 6},
    ("bills", "Summary"): {"title": [0, 1], "sub": [2, 3, 5, 7], "value": 4, "header": "Project"},
    ("bills", "Bills"): {"title": [2, 3], "sub": [0, 4, 20], "value": 16},
    ("bills", "Receipts"): {"title": [2], "sub": [0, 3, 10, 11], "value": 9},
    ("tools", "Summary"): {"title": [0], "sub": [1, 2, 3, 4], "value": 5, "header": "Tool"},
    ("tools", "Purchases"): {"title": [1], "sub": [0, 2, 5, 6], "value": 4},
    ("tools", "Stock additions"): {"title": [1], "sub": [0, 2, 5]},
    ("tools", "Movements"): {"title": [1], "sub": [0, 2, 3, 4, 5]},
    ("tools", "With mistris"): {"title": [0], "sub": [1, 3], "value": 2},
    ("expenses", "Expenses"): {"title": [2], "sub": [0, 1, 6, 7], "value": 4},
    ("fooding", "Employees"): {"title": [0], "sub": [1, 2, 3, 4], "value": 5},
    ("fooding", "Credits"): {"title": [1], "sub": [0, 3], "value": 2},
    ("fooding", "Expenses"): {"title": [1], "sub": [0, 2, 4], "value": 3},
    ("fooding", "Daily food"): {"title": [1], "sub": [0, 3], "value": 2},
    ("petrol", "Employees"): {"title": [0], "sub": [1, 2, 4, 7], "value": 3},
    ("petrol", "Rides"): {"title": [1], "sub": [0, 2, 5, 7], "value": 6},
    ("petrol", "Payments"): {"title": [1], "sub": [0, 3, 4], "value": 2},
}


def _grouped(number: float) -> str:
    """12345678.5 -> "1,23,45,678.50" (the Indian grouping the app uses), with no paise on a whole amount."""
    whole, paise = f"{abs(number):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    out = f"{head},{tail}" if head else tail
    if paise != "00":
        out += f".{paise}"
    return f"−{out}" if number < 0 and out != "0" else out


def _text(value, money="", plain=False) -> str:
    """One cell as shown. `money` is the currency sign for an amount column; `plain` is for numbers that are names (Lead #)."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return f"{value.day} {value:%b %Y, %H:%M}"
    if isinstance(value, date):
        return f"{value.day} {value:%b %Y}"
    if isinstance(value, (int, float, Decimal)):
        if plain:
            return str(value)
        shown = _grouped(float(value))
        if not money:
            return shown
        return f"−{money}{shown[1:]}" if shown.startswith("−") else f"{money}{shown}"
    return str(value)


def _short(header, cur) -> str:
    """A column's name without the "(₹)" - the sign is on the figure itself."""
    return str(header).replace(f" ({cur})", "").strip()


def _empty(row) -> bool:
    return all(v is None or v == "" for v in row)


def _table(name, rows, spec, cur):
    start = 0
    if spec.get("header"):                                    # the Projects summary: the table follows a few lines about the report
        start = next(i for i, r in enumerate(rows) if r and r[0] == spec["header"])
    header, body = rows[start], rows[start + 1:]
    width = len(header)
    money = [cur if f"({cur})" in str(h) or h == cur else "" for h in header]
    plain = [str(h).endswith("#") for h in header]
    labels = [_short(h, cur) for h in header]
    notes, data = [], []
    for row in body:
        if _empty(row):
            continue
        if len(row) == 1:                                     # a line of explanation under a table
            notes.append(_text(row[0]))
            continue
        data.append(row)
    total = data.pop() if data and data[-1][0] == "Total" else None

    at = lambda i: i if i >= 0 else width + i
    unit = spec.get("unit", {})

    def card(row):
        cells = [_text(v, money[i], plain[i]) for i, v in enumerate(row)]
        sub = []
        for i in map(at, spec.get("sub", [])):
            if not cells[i]:
                continue
            if i in unit:
                sub.append(f"{cells[i]} {cells[unit[i]]}".strip())
            elif isinstance(row[i], bool) or isinstance(row[i], (int, float, Decimal)):
                sub.append(f"{labels[i]} {cells[i]}")          # a bare number says nothing on its own
            else:
                sub.append(cells[i])
        value = spec.get("value")
        return {"title": " · ".join(cells[at(i)] for i in spec.get("title", [0]) if cells[at(i)]), "sub": " · ".join(sub),
                "value": cells[at(value)] if value is not None else "",
                "fields": [[labels[i], c] for i, c in enumerate(cells) if c]}

    return {"name": name, "kind": "table", "rows": [card(r) for r in data], "total": card(total) if total and data else None, "notes": notes}


def _summary(name, rows, cur):
    """Blocks of label-and-figure lines, split at the blank rows. The report's name, month and the day it was made are left out - the
    screen already says them."""
    blocks, group = [], []
    for row in list(rows) + [[None]]:
        if not _empty(row):
            group.append(list(row))
            continue
        if not group:
            continue
        title, money = "", []
        if all(v is None or v == "" for v in group[0][1:]):
            title = str(group.pop(0)[0])
        if group and len(group[0]) > 1 and all(isinstance(v, str) and v for v in group[0]):
            if group[0][0] in ("Item", "Stage", "Type", "Account", "Category"):          # the column names of a small table
                header = group.pop(0)
                money = [h == cur for h in header]
        lines = []
        for row in group:
            label = str(row[0])
            if label in ("Month", "Generated"):
                continue
            cells = [_text(v, cur if f"({cur})" in label or (i < len(money) and money[i]) else "") for i, v in enumerate(row) if i]
            if len(cells) == 2:                                                          # how many entries, and what they add up to
                sub, value = f"{cells[0]} {'entry' if cells[0] == '1' else 'entries'}", cells[1]
            else:
                sub, value = "", cells[0] if cells else ""
            lines.append({"label": _short(label, cur), "sub": sub, "value": value})
        if lines:
            blocks.append({"title": "" if title.endswith(" report") else title, "rows": lines})
        group = []
    return {"name": name, "kind": "summary", "blocks": blocks}


def view(report, sheets, cur):
    out = []
    for sheet in sheets:
        name, rows = sheet["name"], sheet["rows"]
        spec = CARDS.get((report, name))
        if spec is None and name == "Summary":
            out.append(_summary(name, rows, cur))
        else:
            out.append(_table(name, rows, spec or {"title": [0], "sub": [1, 2]}, cur))
    return out
