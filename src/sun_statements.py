"""Read-only Sun Life RRSP statement checks and single-security closing prices."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import pdfplumber

if __package__:
    from . import sun_life as sun
else:
    import sun_life as sun


PRICE_COLUMNS = ["Date", "Amount"]
REPORT_COLUMNS = [
    "Status", "Date", "Source", "Fund", "Units", "Price", "Closing CAD", "Opening CAD",
    "Member YTD", "Voluntary YTD", "Employer YTD", "Gain YTD", "Start", "Contributions",
    "Units added", "Activity",
    "Member target", "Employer target", "Member buys", "Employer buys", "Units bought",
    "Member buy diff", "Employer buy diff", "Unit diff", "Duplicates skipped", "Details",
]
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
CAD = rf"(-?\${NUMBER}\.\d{{2}})(?![\d.])"
DAY = r"([A-Za-z]+ \d{1,2},? \d{4})"
MONTHS = "January February March April May June July August September October November December".split()


def plan_date(text):
    month, day, year = text.replace(",", "").title().split()
    index = MONTHS.index(month) if month in MONTHS else sun.MONTHS.index(month)
    return date(int(year), index + 1, int(day))


def number(text):
    return Decimal(text.replace("$", "").replace(",", ""))


@dataclass(frozen=True)
class Statement:
    account: str = field(repr=False)
    day: date
    opening: Decimal
    closing: Decimal
    member: Decimal
    voluntary: Decimal
    employer: Decimal
    gain: Decimal
    units: Decimal
    price: Decimal


def parse_statement(summary, holdings, fund):
    """Read the YTD plan summary and the dated holding, never the performance table."""
    if "Registered Retirement Savings Plan" not in summary:
        raise ValueError("Expected a Sun Life RRSP statement.")
    ids = {s.replace(" ", "") for s in re.findall(r"Account number: *([0-9 ]+)", summary + "\n" + holdings, re.I)}
    if len(ids) != 1 or not all(ids):
        raise ValueError("Missing or conflicting Sun Life plan identifiers.")
    balances = re.findall(rf"Value of my plan on {DAY}[ .]+{CAD}", summary, re.I)
    if len(balances) != 2:
        raise ValueError("Expected dated opening and closing plan values.")
    (first, opening), (last, closing) = balances
    start, day = plan_date(first), plan_date(last)
    if start != date(day.year, 1, 1) or day <= start:
        raise ValueError("Expected a year-to-date statement starting January 1.")
    opening, closing = number(opening), number(closing)

    def money(label, optional=False):
        found = re.findall(rf"^{label}[ .]+{CAD}", summary, re.M | re.I)
        if optional and not re.search(rf"^{label}", summary, re.M | re.I):
            return sun.ZERO
        if len(found) != 1:
            raise ValueError(f"Missing or repeated amount for {label}.")
        return number(found[0])

    member = money("My contributions")
    employer = money("My employer's contributions")
    voluntary = money("Voluntary:", optional=True)
    gain = money("My investment gains and losses")
    if min(opening, closing, voluntary, employer, member - voluntary) < 0:
        raise ValueError("Review negative balances or contribution reversals manually.")
    if member != voluntary + money("Voluntary Matched:") or employer != money("Contributed:"):
        raise ValueError("The contribution breakdown does not match the plan totals.")
    if opening + member + employer + gain != closing:
        raise ValueError("Opening value, contributions and investment gains do not reconcile.")
    dates = re.findall(rf"NUMBER OF UNITS +{DAY} +{DAY}", holdings)
    if len(dates) != 1 or any(plan_date(s) != day for s in dates[0]):
        raise ValueError("Holding date and plan closing date differ or are missing.")
    lines = re.findall(rf"^(.+?) +({NUMBER}\.\d{{5}}) +\$({NUMBER}\.\d{{4}}) +{CAD}$", holdings, re.M)
    if len(lines) != 1 or lines[0][0] != fund:
        raise ValueError("Expected only the fund named in Settings → Sun Life in the holdings table.")
    units, price, value = map(number, lines[0][1:])
    totals = re.findall(rf"^Total investments +{CAD}$", holdings, re.M)
    if len(totals) != 1 or number(totals[0]) != closing or value != closing:
        raise ValueError("Fund value, total investments and closing balance must agree.")
    tolerance = Decimal(".005") + units * Decimal(".00005") + price * Decimal(".000005")
    if price <= 0 or abs(units * price - value) > tolerance:
        raise ValueError("Closing units × price differs from the reported holding value.")
    return Statement(ids.pop(), day, opening, closing, member, voluntary, employer, gain, units, price)


def read_pdf(path, fund):
    with pdfplumber.open(path) as doc:
        if len(doc.pages) < 2:
            raise ValueError("Expected a Sun Life RRSP plan statement with a summary and holdings.")
        return parse_statement(doc.pages[0].extract_text(), doc.pages[1].extract_text(), fund)


def compare_buys(row, activity, issues, notes):
    def included(day):
        return row["Start"] <= day <= row["Date"]

    buys = [b for b in activity if included(b.day)]
    if not buys:
        row["Activity"] = "No CSV rows" if activity else "No activity CSV"
        if row["Contributions"] and any(b.day[:4] == row["Date"][:4] for b in activity):
            notes.append("No selected purchases cover this interval. Check the activity date range.")
        return
    for role in ("Member", "Employer"):
        total = sum((b.value for b in buys if b.role == role), sun.ZERO)
        row[role + " buys"] = total
        row[role + " buy diff"] = total - row[role + " target"]
    row["Units bought"] = sum(b.units for b in buys)
    if "Units added" in row:
        row["Unit diff"] = row["Units bought"] - row["Units added"]
    else:
        notes.append("Include the preceding December statement to check unit changes.")
    problems = [message for day, message in issues if included(day)]
    notes.extend(problems)
    if problems or any(row.get(key) for key in ("Unit diff", "Member buy diff", "Employer buy diff")):
        row["Activity"] = "Check activity"
        notes.append("Check interval coverage and individual purchases.")
    elif "Unit diff" not in row:
        row["Activity"] = "Cash only"
    else:
        row["Activity"] = "Match"


def compare(statement, previous, source, activity, issues):
    s = statement
    start = date(s.day.year, 1, 1)
    member, employer = s.member, s.employer
    opening_units = None
    if previous and previous.day.year == s.day.year:
        if previous.opening != s.opening:
            raise ValueError("Different January opening values for the same plan year.")
        if (s.voluntary < previous.voluntary or s.employer < previous.employer or
                s.member - s.voluntary < previous.member - previous.voluntary):
            raise ValueError("Year-to-date contributions decreased. Review plan adjustments.")
        member -= previous.member
        employer -= previous.employer
        start = previous.day + timedelta(days=1)
        opening_units = previous.units
    elif previous and previous.day == start - timedelta(days=1):
        if previous.closing != s.opening:
            raise ValueError("January opening value differs from the prior December close.")
        opening_units = previous.units
    elif s.opening == 0:
        opening_units = Decimal(0)
    row = {"Date": s.day.isoformat(), "Source": source, "Start": start.isoformat(),
           "Opening CAD": s.opening, "Closing CAD": s.closing, "Units": s.units, "Price": s.price,
           "Gain YTD": s.gain, "Member YTD": s.member, "Employer YTD": s.employer,
           "Voluntary YTD": s.voluntary, "Member target": member, "Employer target": employer,
           "Contributions": member + employer}
    if opening_units is not None:
        row["Units added"] = s.units - opening_units
    notes = []
    if row.get("Units added", 0) < 0:
        notes.append("Units decreased. Check for withdrawals or switches outside the contribution history.")
    compare_buys(row, activity, issues, notes)
    row.update(Status="Review" if notes else "Validated", Details=" ".join(notes))
    return row


def populate(batch, fund, progress):
    """Reference files are comparison evidence only. Never produce import transactions."""
    dates, activity = defaultdict(list), {}
    issues = []
    checks = batch.checks

    def error(path, message):
        batch.errors[path] = message
        checks.append({"Status": "ERROR", "Source": path.name, "Details": message})

    for index, path in enumerate(batch.files, 1):
        if progress:
            progress(index, len(batch.files), path)
        try:
            if not fund:
                raise ValueError("Set the fund name in Settings → Sun Life.")
            if path.suffix.lower() == ".csv":
                problems = []
                entries = sun.read_activity(path, fund, review_issues=problems)
                issues.extend((day, f"{path.name}: {message}") for day, message in problems)
                counts = Counter()
                skipped = 0
                for entry in entries:
                    counts[entry] += 1
                    key = entry, counts[entry]
                    if key in activity:
                        skipped += 1
                    else:
                        activity[key] = entry
                if skipped:
                    checks.append({"Status": "Overlap", "Source": path.name,
                                   "Duplicates skipped": skipped, "Details": "Repeated purchases ignored."})
            elif path.suffix.lower() == ".pdf":
                result = read_pdf(path, fund)
                dates[result.day].append((path, result))
            else:
                raise ValueError("Select Sun Life plan PDFs and optional website activity CSVs.")
        except Exception as exc:
            error(path, str(exc).strip() or type(exc).__name__)

    if not dates:
        for path in batch.files:
            if path not in batch.errors:
                error(path, "Add a valid Sun Life plan statement PDF to compare these records.")
        return
    if len({s.account for group in dates.values() for _, s in group}) != 1:
        for group in dates.values():
            for path, _ in group:
                error(path, "Different Sun Life plans. Review one account at a time.")
        return
    previous = None
    covered = {}
    for day, group in sorted(dates.items()):
        if len({s for _, s in group}) > 1:
            for path, _ in group:
                error(path, f"Conflicting statements for {day}. Select one verified copy.")
            continue
        path, statement = group[0]
        try:
            row = compare(statement, previous, path.name, activity.values(), issues)
        except ValueError as exc:
            for source, _ in group:
                error(source, str(exc))
            continue
        previous = statement
        covered[day.year] = day.isoformat()
        row["Fund"] = fund
        checks.append(row)
        batch.prices.append({"Date": row["Date"], "Amount": row["Price"]})
        for other, _ in group[1:]:
            checks.append({"Status": "Duplicate", "Source": other.name, "Date": row["Date"],
                           "Duplicates skipped": 1, "Details": f"Same plan figures as {path.name}."})
    outside = [e.day for e in activity.values() if e.day > covered.get(int(e.day[:4]), "")]
    if outside:
        checks.append({"Status": "Outside range", "Details":
                       f"{len(outside)} purchases outside statement coverage ({min(outside)} to {max(outside)})."})
    for day, problem in issues:
        if day > covered.get(int(day[:4]), ""):
            checks.append({"Status": "Outside range", "Date": day, "Details": problem})
    # Only the read-only performance view consumes these deduplicated cash dates.
    return list(activity.values())
