"""Read RBC Direct Investing activity exports. No book access or import history."""

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

HEADER = ["Date", "Activity", "Symbol", "Symbol Description", "Quantity", "Price",
          "Settlement Date", "Account", "Value", "Currency", "Description"]
REPORT_COLUMNS = ["Status", "Account", "Measure", "Change", "Date", "Settlement Date",
                  "Symbol", "Value", "Source CSV", "Details"]
MONTHS = ("January February March April May June July August September October "
          "November December").split()


def parse_date(text):
    match = re.fullmatch(r"([A-Za-z]+) (\d{1,2}), (\d{4})", text)
    if not match or match[1] not in MONTHS:
        raise ValueError(f"Invalid RBC date {text!r}.")
    return date(int(match[3]), MONTHS.index(match[1]) + 1, int(match[2])).isoformat()


def number(text, field, places):
    if not re.fullmatch(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", text):
        raise ValueError(f"Invalid {field} {text!r}.")
    value = Decimal(text.replace(",", ""))
    if len(value.as_tuple().digits) > 18 or value != value.quantize(Decimal(1).scaleb(-places)):
        raise ValueError(f"Unsupported {field} precision.")
    return value


def read_row(line):
    try:
        return next(csv.reader([line], strict=True))
    except csv.Error:
        # RBC leaves a quote unescaped before the issuer disclosure on buys.
        # Only repair that final description. Parse every financial field strictly.
        prefix, marker, disclosure = line.partition(' "ISSUER CONNECTED TO RBC')
        if not marker or not re.fullmatch(r'[^",]*"{1,2}', disclosure):
            raise
        fields = next(csv.reader([prefix + '"'], strict=True))
        if len(fields) != len(HEADER) or fields[1] != "Buy":
            raise
        fields[-1] += marker + disclosure.rstrip('"') + '"'
        return fields


@dataclass(frozen=True)
class Activity:
    number: str
    date: str
    settlement: str
    action: str
    symbol: str
    cash: Decimal
    units: Decimal = Decimal(0)
    price: Decimal | None = None
    # Keep statement annotations out of the financial identity used for overlaps.
    name: str = field(default="", compare=False)
    detail: str = field(default="", compare=False)
    distribution_rate: str = field(default="", compare=False)

    def history(self, source):
        """Retain the trade context on the transaction and on both register entries."""
        memo = f"{self.symbol} — {self.name}" if self.name else self.symbol
        activity = "Dividends (REI)" if self.action == "Reinvest" else self.action
        notes = [f"Settlement date {self.settlement}.", f"RBC {activity}."]
        if self.distribution_rate:
            notes.append(f"Reported distribution rate CAD {self.distribution_rate} per unit.")
        if self.detail:
            notes.append(self.detail if self.detail.endswith((".", '."')) else self.detail + ".")
        notes.append(f"Source {source.replace(self.number, '[account]')}")
        if self.units:
            transfer_memo = f"{self.action} {self.units} {self.symbol} at CAD {self.price}"
        else:
            transfer_memo = f"{self.symbol} distribution"
        return {"Notes": " ".join(notes), "Memo": memo, "Transfer Memo": transfer_memo}


def parse_activity(fields, account, etfs):
    if len(fields) != len(HEADER):
        raise ValueError(f"Expected {len(HEADER)} columns, found {len(fields)}.")
    day, kind, symbol, name, quantity, price, settlement, number_id, value, currency, description = (
        cell.strip() for cell in fields
    )
    if number_id != account:
        raise ValueError("Row account differs from the export header.")
    if currency != "CAD":
        raise ValueError(f"Unsupported currency {currency!r}. Only CAD is supported.")
    day, settlement = parse_date(day), parse_date(settlement)
    cash = number(value, "cash value", 2)
    if kind == "Deposits & Contributions":
        if (description != "CON - CONTRIBUTION" or cash <= 0 or symbol or quantity or price):
            raise ValueError("Unrecognized funding activity. Review the transfer manually.")
        return Activity(account, day, settlement, "Contribution", "", cash)
    if kind not in ("Buy", "Distribution", "Dividends"):
        raise ValueError(f"Unsupported activity {kind!r}. Review this file manually.")
    if symbol not in etfs:
        raise ValueError(f"Unknown symbol {symbol!r}. Register it in Settings → CAD ETFs if applicable.")
    # RBC repeats the fund name in the narrative. Keep it once in the memo.
    narrative = description.removeprefix("REI - ") if kind == "Dividends" else description
    detail = " ".join(narrative.removeprefix(name).split())
    if kind == "Distribution":
        if cash <= 0 or quantity or description.startswith("REI"):
            raise ValueError("Expected a positive cash distribution without new units.")
        # RBC rounds its per-unit distribution rate. Only Value is the cash received.
        return Activity(account, day, settlement, "Distribution", symbol, cash,
                        name=name, detail=detail, distribution_rate=price)

    action = "Buy"
    if kind == "Dividends":
        quote = re.search(r"\bREINV@C\$([0-9]+(?:\.[0-9]+)?)(?=\s|$)", description)
        if not description.startswith("REI - ") or not quote:
            raise ValueError("Unrecognized dividend. Expected an RBC REI reinvestment.")
        if price and number(price, "price", 8) != Decimal(quote[1]):
            raise ValueError("Conflicting reinvestment prices. Check the REI description.")
        action = "Reinvest"
        price = quote[1]
    units = number(quantity, "quantity", 4)
    rate = number(price, "price", 8)
    if units <= 0 or rate <= 0 or cash >= 0:
        raise ValueError(f"{action} needs positive units and price, and a negative cash value.")
    cost = units * rate
    if cost.adjusted() > 18 or cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != -cash:
        raise ValueError(f"{symbol} cost differs from units × price. Check fees or rounding.")
    return Activity(account, day, settlement, action, symbol, cash, units, rate, name, detail)


def read_activity(path, parents, etfs):
    """Validate all rows before publishing any part of this account export."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    account = count = None
    started = False
    records = []
    for index, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            fields = read_row(line)
            if not started:
                if fields == HEADER:
                    if not account or count is None:
                        raise ValueError("Missing RBC account or activity count.")
                    if account not in parents:
                        raise ValueError(f"Map account ending {account[-4:]} in Settings → Direct Investing.")
                    started = True
                elif len(fields) == 1:
                    name = re.fullmatch(r"Account: ([0-9]{6,12}) - .+", fields[0])
                    total = re.fullmatch(r"(\d+) Activit(?:y|ies)", fields[0])
                    if name:
                        if account:
                            raise ValueError("Expected one brokerage account per file.")
                        account = name[1]
                    if total:
                        if count is not None:
                            raise ValueError("Duplicate RBC activity count.")
                        count = int(total[1])
                else:
                    raise ValueError("Unexpected columns. Select an RBC Direct Investing activity CSV.")
            elif fields == ["Disclaimers"]:
                break
            else:
                records.append(parse_activity(fields, account, etfs))
        except (ValueError, csv.Error) as error:
            raise ValueError(f"Line {index} — {error}") from error
    if not started:
        raise ValueError("RBC Direct Investing activity table missing.")
    if len(records) != count:
        raise ValueError(f"RBC reports {count} activities but the table contains {len(records)}.")
    # Reinvestments can precede their distributions in RBC's reverse chronological file.
    income = Counter()
    reinvested = Counter()
    for row in records:
        key = row.date, row.symbol
        if row.action == "Distribution":
            income[key] += row.cash
        if row.action == "Reinvest":
            reinvested[key] -= row.cash
    for key, amount in reinvested.items():
        if income[key] < amount:
            raise ValueError(f"{key[0]} {key[1]} reinvestment needs a matching cash distribution.")
    return records


def populate(batch, mappings, suffix, progress):
    parents, incomes, etfs = mappings
    seen = Counter()
    payouts = {}
    changes = defaultdict(Decimal)
    for index, path in enumerate(batch.files, 1):
        if progress:
            progress(index, len(batch.files), path)
        try:
            records = read_activity(path, parents, etfs)
            # Combining a partial copy of a payout with a corrected one can
            # duplicate either the income or the purchase, even if both balance.
            file_payouts = defaultdict(Counter)
            for row in records:
                if row.action in ("Distribution", "Reinvest"):
                    file_payouts[row.number, row.date, row.symbol][row] += 1
            for key, items in file_payouts.items():
                if key in payouts and payouts[key] != items:
                    raise ValueError(f"{key[1]} {key[2]} distribution or reinvestment differs "
                                     "between exports. Select only the verified copy.")
            payouts.update(file_payouts)
        except (OSError, ValueError) as error:
            batch.errors[path] = str(error)
            batch.checks.append({"Source CSV": path.name, "Status": "ERROR", "Details": str(error)})
            continue
        occurrences = Counter()
        for row in records:
            parent = parents[row.number]
            cash = f"{parent}:{suffix}"
            occurrences[row] += 1
            duplicate = occurrences[row] <= seen[row]
            if not duplicate:
                changes[cash] += row.cash
            if duplicate or row.action == "Contribution":
                batch.excluded.append({
                    "Status": "Duplicate" if duplicate else "Contribution",
                    "Date": row.date, "Settlement Date": row.settlement, "Account": cash,
                    "Value": row.cash, "Symbol": row.symbol, "Source CSV": path.name,
                    "Details": "Also in another selected export." if duplicate else
                               "Check the transfer from chequing. No deposit will be imported.",
                })
                continue
            security = f"{parent}:{etfs[row.symbol]}"
            if row.units:
                changes[security] += row.units
            batch.rows.append({
                "Date": row.date, "Settlement Date": row.settlement,
                "Description": f"RBC DI {row.symbol} {row.action} ({parent.rsplit(':', 1)[-1]})",
                # Cash-only distributions also need their mapped holding for Advanced Portfolio.
                "Security Account": security,
                "Account": security if row.units else cash,
                "Transfer Account": cash if row.units else incomes[row.number],
                "Amount": row.units or row.cash, "Value": abs(row.cash),
                "Action": row.action, "Price": row.price, "Symbol": row.symbol,
                **row.history(path.name),
            })
        # Preserve separate identical fills within one export. Only compare across files.
        seen |= occurrences
    batch.rows.sort(key=lambda r: (r["Date"], r["Action"] == "Reinvest", r["Account"]))
    for account, change in sorted(changes.items()):
        is_cash = account.endswith(":" + suffix)
        batch.checks.append({"Account": account, "Measure": "CAD" if is_cash else "Units",
                             "Change": change, "Status": "Activity",
                             "Details": "Includes contributions from chequing." if is_cash else
                                        "Units purchased and reinvested."})
