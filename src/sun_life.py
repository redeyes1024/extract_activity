"""Paired Sun Life RRSP deposits and purchases from website activity."""

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

if __package__:
    from .configuration import check_sun
else:
    from configuration import check_sun


REPORT_COLUMNS = ["Status", "Source", "Date", "Member", "Employer", "Units", "Price",
                  "Duplicates skipped", "Details"]
ZERO = Decimal("0.00")
CLEAN_HEADER = ["Date", "Plan", "Activity/Description", "Units", "desc", "Price", "Amount"]
WEB_HEADER = "Date\tPlan\tActivity/Description\tAmount"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


@dataclass(frozen=True)
class Entry:
    day: str
    role: str
    value: Decimal
    units: Decimal
    price: Decimal

    def transactions(self, settings, source):
        """Keep the cash deposit and the purchase together on the plan posting date."""
        fund = settings["fund_name"]
        cash = settings["cash_account"]
        common = {
            "Date": self.day, "Role": self.role, "Source": source, "Value": self.value,
            "Description": f"Contribution ({self.role}){fund}",
        }
        detail = "Website contribution on the Sun Life posting date. Pay date unknown."
        deposit = {
            **common, "Action": "Deposit", "Price": "", "Amount": self.value,
            "Account": cash, "Transfer Account": settings[self.role.lower() + "_income_account"],
            "Notes": f"Sun Life RRSP. {detail} Source {source}",
            "Memo": f"{self.role} contribution to RRSP cash", "Transfer Memo": detail,
        }
        buy = {
            **common, "Action": "Buy", "Price": self.price, "Amount": self.units,
            "Account": settings["investment_account"], "Transfer Account": cash,
            "Notes": f"Sun Life RRSP. Sun Life purchase date and reported units. Source {source}",
            "Memo": f"{self.role} contribution — {fund}",
            "Transfer Memo": f"Buy {self.units} units at CAD {self.price}",
        }
        return deposit, buy


def web_records(lines):
    """A single date/plan line can introduce several four-line purchases."""
    day = None
    index = 0
    while index < len(lines):
        if "\t" in lines[index]:
            fields = lines[index].rstrip().split("\t")
            if len(fields) != 2 or fields[1] != "RRSP":
                raise ValueError(f"Line {index + 2}: expected a date and RRSP plan.")
            day = fields[0]
            index += 1
        if not day or index + 4 > len(lines):
            raise ValueError(f"Line {index + 2}: incomplete Sun Life activity.")
        role, fund, trade, value = lines[index:index + 4]
        units, separator, price = trade.partition(" units at ")
        yield index + 2, [day, "RRSP", role + fund, units, separator, price, value]
        index += 4


def positive(text, places):
    if not re.fullmatch(r"\$?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?", text):
        raise ValueError("Invalid amount, price or units.")
    value = Decimal(text.removeprefix("$").replace(",", ""))
    if value <= 0 or len(value.as_tuple().digits) > 16 or -value.as_tuple().exponent > places:
        raise ValueError("Unsupported amount, price or unit precision.")
    return value


def purchase(fields, fund, *, review_issues=None):
    if len(fields) != 7:
        raise ValueError("Expected seven Sun Life fields.")
    day, plan, label, units, separator, price, amount = (s.strip() for s in fields)
    match = re.fullmatch(r"Contribution \((Member|Employer)\)\s*(.+)", label)
    if not match or match[2] != fund or plan != "RRSP" or separator != "units at":
        raise ValueError("Check the RRSP plan, contribution type and fund name in Settings → Sun Life.")
    d, m, y = day.split()
    day = date(int(y), MONTHS.index(m) + 1, int(d)).isoformat()
    units, price, amount = positive(units, 5), positive(price, 4), positive(amount, 2)
    # The display rounds unit counts to five decimals, prices to four and CAD to cents.
    tolerance = Decimal(".005") + units * Decimal(".00005") + price * Decimal(".000005")
    if abs(units * price - amount) > tolerance:
        message = (f"{day} {match[1]}: {units} units × {price} differs from CAD {amount}. "
                   "Verify the original Sun Life activity.")
        # Only the statement comparison may total the reported figures as-is.
        # The transaction parser still rejects the entire file.
        if review_issues is None:
            raise ValueError(message)
        review_issues.append((day, message))
    return Entry(day, match[1], amount, units, price)


def read_activity(path, fund, *, review_issues=None):
    lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
    if not lines:
        raise ValueError("Empty Sun Life CSV.")
    if lines[0].rstrip() == WEB_HEADER:
        records = web_records(lines[1:])
    else:
        reader = csv.reader(lines, strict=True)
        if next(reader) != CLEAN_HEADER:
            raise ValueError("Expected Sun Life web activity or a normalized Sun Life CSV.")
        records = enumerate(reader, 2)
    entries = []
    for line, fields in records:
        try:
            entries.append(purchase(fields, fund, review_issues=review_issues))
        except ValueError as error:
            raise ValueError(f"Line {line}: {error}") from error
    if not entries:
        raise ValueError("No Sun Life activity found.")
    return entries


def add_activity(batch, settings, pending, include_unpaired, conflicts):
    """Decide coverage after merging files, before creating either side of a contribution."""
    roles, prices = defaultdict(set), defaultdict(set)
    for entry, _ in pending:
        roles[entry.day].add(entry.role)
        prices[entry.day].add(entry.price)

    for entry, check in sorted(pending, key=lambda item: item[0].day):
        source = check["Source"]
        single = len(roles[entry.day]) == 1
        if entry.day in conflicts:
            check.update(Status="Held", Details="Overlapping files disagree on this contributor's purchases. "
                         "Check all entries for this date and select a verified copy.")
            continue
        if len(prices[entry.day]) > 1:
            check.update(Status="Held", Details="Conflicting fund prices on this date. Verify the source files.")
            continue
        if single:
            check["Details"] = "Only one contributor on this date. Verify the copied activity."
            if not include_unpaired:
                check["Status"] = "Held"
                continue
            check["Status"] = "Check date"
        else:
            check["Status"] = "Deposit + Buy"
        batch.rows.extend(entry.transactions(settings, source))
        if not batch.prices or batch.prices[-1]["Date"] != entry.day:
            batch.prices.append({"Date": entry.day, "Amount": entry.price})


def populate(batch, settings, progress, from_date, *, include_unpaired=False):
    """Validate each file in full before committing its rows and overlap keys."""
    seen = {}
    pending = []
    versions = defaultdict(list)
    for index, path in enumerate(batch.files, 1):
        if progress:
            progress(index, len(batch.files), path)
        try:
            check_sun(settings)
            entries = read_activity(path, settings["fund_name"])
        except Exception as error:
            message = str(error).strip() or type(error).__name__
            batch.errors[path] = message
            batch.checks.append({"Status": "ERROR", "Source": path.name, "Details": message})
            continue
        counts = Counter()
        for entry in entries:
            counts[entry] += 1
            key = entry, counts[entry]
            check = {"Source": path.name, "Date": entry.day, entry.role: entry.value,
                     "Units": entry.units, "Price": entry.price}
            if from_date and entry.day < from_date:
                check.update(Status="Before range", Details=f"Excluded before {from_date}")
            elif key in seen:
                check.update(Status="Duplicate", Details=f"Matches {seen[key]}")
                check["Duplicates skipped"] = 1
            else:
                seen[key] = path.name
                pending.append((entry, check))
            batch.checks.append(check)
        # Accept fuller copies of a partial day, but hold incompatible versions.
        by_contributor = defaultdict(Counter)
        for entry, count in counts.items():
            by_contributor[entry.day, entry.role][entry] = count
        for key, version in by_contributor.items():
            versions[key].append(version)
    conflicts = set()
    for (day, _), copies in versions.items():
        fullest = max(copies, key=Counter.total)
        if any(not copy <= fullest for copy in copies):
            conflicts.add(day)
    add_activity(batch, settings, pending, include_unpaired, conflicts)
