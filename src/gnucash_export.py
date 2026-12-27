"""GnuCash CSV projections shared by every transaction source."""

from collections import defaultdict
from decimal import Decimal


# The first eight positions match the existing PDF import preset. The four
# remaining positions were previously unmapped, so the preset can be upgraded.
COLUMNS = [
    "Date", "Description", "Action", "Value", "Price", "Amount", "Account",
    "Transfer Account", "Notes", "Memo", "Transfer Memo", "Transaction Commodity",
]

# Put the ID first so a file opened with the old Date-first preset fails visibly.
SPLIT_COLUMNS = [
    "Transaction ID", "Date", "Description", "Action", "Value", "Price", "Amount",
    "Account", "Notes", "Memo", "Transaction Commodity",
]


def import_row(record):
    """Project each preview onto the same one-line GnuCash transaction format."""
    # PDF previews keep the original key and leave units blank on cash-only
    # entries. In GnuCash the Amount of a CAD account is its signed CAD value.
    if "Interest Account" in record:
        raise ValueError("Mortgage allocations require multi-split export.")
    transfer = record.get("Transfer Account") or record["Trancfer Account"]
    amount = record.get("Amount")
    if amount in ("", None):
        if record.get("Price") or record.get("Fund code"):
            raise ValueError("Missing security quantity.")
        amount = record["Value"]
    return {
        "Date": record["Date"], "Description": record["Description"],
        "Action": record["Action"], "Value": record["Value"], "Price": record.get("Price"),
        "Amount": amount, "Account": record["Account"], "Transfer Account": transfer,
        "Notes": record["Notes"], "Memo": record["Memo"], "Transfer Memo": record["Transfer Memo"],
        "Transaction Commodity": "CAD",
    }


def _leg(account, value, memo, *, amount=None, price=None, action=""):
    return {"Account": account, "Value": value, "Amount": value if amount is None else amount,
            "Price": price, "Action": action, "Memo": memo}


def _primary(row):
    return _leg(row["Account"], row["Value"], row["Memo"], amount=row["Amount"],
                price=row["Price"], action=row["Action"])


def _payout(distributions, purchases):
    """Link all parts of one ETF payout to the holding for Advanced Portfolio."""
    first = distributions[0]
    security = first["Security Account"]
    gross = sum(row["Value"] for row in distributions)
    remaining = gross - sum(row["Value"] for row in purchases)
    if remaining < 0:
        raise ValueError(f"{first['Date']} {first['Symbol']} reinvestment exceeds the distribution.")
    legs = []
    # Keep each trade and its price, even when several fills have the same value.
    for buy in purchases:
        leg = _primary(buy)
        leg["Memo"] = f"{buy['Memo']} — {buy['Transfer Memo']}"
        legs.append(leg)
    if remaining:
        memo = first["Memo"] if not purchases else f"{first['Symbol']} distribution less reinvestment"
        legs.append(_leg(first["Account"], remaining, memo, action="Distribution"))
    for row in distributions:
        legs.append(_leg(row["Transfer Account"], -row["Value"], row["Transfer Memo"]))
    if not purchases:
        # A zero-quantity, zero-value split assigns income without moving units or basis.
        legs.append(_leg(security, Decimal(0), first["Memo"], amount=Decimal(0), action="Distribution"))
    notes = [row["Notes"] for row in distributions]
    notes.extend(f"{row['Description']}. {row['Notes']}" for row in purchases)
    return first, " ".join(notes), legs


def _transactions(records):
    # Only Direct Investing rows carry a Security Account. In particular, PDF fund
    # reinvestments already point to income and must remain two-split purchases.
    payouts = defaultdict(list)
    reinvestments = defaultdict(list)
    for row in records:
        if "Security Account" not in row or row["Action"] == "Buy":
            continue
        reinvesting = row["Action"] == "Reinvest"
        cash = row["Transfer Account"] if reinvesting else row["Account"]
        key = row["Date"], cash, row["Security Account"], row["Symbol"]
        (reinvestments if reinvesting else payouts)[key].append(row)
    if reinvestments.keys() - payouts.keys():
        raise ValueError("Reinvestment without a matching distribution in this portfolio.")
    for row in records:
        if "Interest Account" in row:
            legs = [_primary(row)]
            if row["Interest"]:
                legs.append(_leg(row["Interest Account"], row["Interest"], "Mortgage interest"))
            legs.append(_leg(row["Transfer Account"], -(row["Value"] + row["Interest"]),
                             row["Transfer Memo"]))
            yield row, row["Notes"], legs
        elif "Security Account" in row and row["Action"] != "Buy":
            if row["Action"] == "Reinvest":
                continue
            key = row["Date"], row["Account"], row["Security Account"], row["Symbol"]
            if key not in reinvestments:
                yield _payout([row], [])
            elif key in payouts:
                yield _payout(payouts.pop(key), reinvestments[key])
        else:
            trade = import_row(row)
            yield trade, trade["Notes"], [
                _primary(trade),
                _leg(trade["Transfer Account"], -trade["Value"], trade["Transfer Memo"]),
            ]


def split_rows(records):
    """Each consecutive group is a complete, balanced CAD transaction."""
    rows = []
    for i, (trade, notes, legs) in enumerate(_transactions(records), 1):
        if sum(leg["Value"] for leg in legs) != 0:
            raise ValueError(f"Unbalanced transaction on {trade['Date']}.")
        common = {"Transaction ID": f"T{i:06d}", "Date": trade["Date"],
                  "Description": trade["Description"], "Notes": notes, "Transaction Commodity": "CAD"}
        rows.extend({**common, **leg} for leg in legs)
    return rows
