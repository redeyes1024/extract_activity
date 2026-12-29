"""Read-only, statement-based investment returns. All amounts are CAD."""

import math
import re
from itertools import accumulate
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import cached_property

import pdfplumber


ZERO = Decimal("0.00")
DAY = timedelta(days=1)
GRANTS = ("Federal", "Quebec", "Other grants")
INFLOWS = ("Personal", "Employer", *GRANTS, "Transfers in", "Other inflows")
HORIZONS = ("1 year", "3 years", "5 years", "Since start")
REPORT_COLUMNS = [
    "Portfolio", "Period", "Start", "Date", "Opening", "Closing", "XIRR %", "With grants %",
    "Growth", "Personal", "Employer", "Grants", "Federal", "Quebec", "Other grants",
    "Transfers in", "Other inflows", "Withdrawals", "Reinvested", "Category", "Activity",
    "Amount", "Cash flow", "Status", "Details", "Source", "Duplicates skipped",
    "Other growth", "Reinvested share %", "Other growth share %", "Growth composition",
]


def xirr(flows):
    """Annual effective rate for dated investor cash flows, using actual days / 365."""
    amounts = Counter()
    for day, value in flows:
        amounts[day] += value
    pairs = sorted((d, v) for d, v in amounts.items() if v)
    if len(pairs) < 2 or pairs[0][1] >= 0 or pairs[-1][1] <= 0:
        raise ValueError("Need a dated investment and a later positive value.")
    # A single sign change gives a unique root. With interleaved withdrawals,
    # summation by parts also proves uniqueness if every interim cumulative
    # investment is nonnegative (check backwards for a loss).
    total = sum(v for _, v in pairs)
    if any(a > 0 > b for (_, a), (_, b) in zip(pairs, pairs[1:])):
        if total >= 0:
            safe = all(v <= 0 for v in accumulate(x for _, x in pairs[:-1]))
        else:
            safe = all(v >= 0 for v in accumulate(x for _, x in pairs[:0:-1]))
        if not safe:
            raise ValueError("Cash flow changes direction. A unique return could not be verified.")
    if total == 0:
        return ZERO
    # Money stays Decimal through aggregation. Solve in log(1 + rate), scaling
    # exponents so long histories and rates close to -100% cannot overflow.
    values = [(float(v), (d - pairs[0][0]).days / 365) for d, v in pairs]
    years = values[-1][1]

    def discounted(rate):
        base = years if rate < 0 else 0
        return math.fsum(v * math.exp((base - t) * rate) for v, t in values)

    low, high = -32, 32
    if discounted(low) < 0 or discounted(high) > 0:
        raise ValueError("Return is outside the supported range. Check dates and values.")
    for _ in range(70):
        mid = (low + high) / 2
        if discounted(mid) > 0:
            low = mid
        else:
            high = mid
    return Decimal(str(math.expm1((low + high) / 2)))


@dataclass(frozen=True, order=True)
class Event:
    day: date
    category: str
    amount: Decimal
    label: str

    @property
    def cash(self):
        if self.category == "Reinvested":
            return ZERO
        return self.amount if self.category == "Withdrawals" else -self.amount


@dataclass(frozen=True)
class YearTotals:
    opening: Decimal
    deposits: Decimal
    withdrawals: Decimal


@dataclass(frozen=True)
class Period:
    start: date  # Close of the day before the transactions in this interval
    end: date
    opening: Decimal
    closing: Decimal
    events: tuple
    source: str = field(compare=False)
    note: str = ""
    # Sun Life statements contain cumulative amounts even without posting dates.
    plan_totals: tuple | None = None
    missing_dates: bool = False
    ytd: YearTotals | None = None
    # Per fund (code, units, CAD book cost). Empty means insufficient evidence.
    opening_funds: tuple = ()
    closing_funds: tuple = ()

    @cached_property
    def totals(self):
        amounts = Counter()
        for e in self.events:
            amounts[e.category] += e.amount
        if self.plan_totals is not None:
            amounts["Personal"], amounts["Employer"] = self.plan_totals
        return amounts

    @property
    def deposits(self):
        return sum((self.totals[k] for k in INFLOWS), ZERO)

    @property
    def net_added(self):
        return self.deposits - self.totals["Withdrawals"]

    def verifies_gap_after(self, prev):
        """Compare gross flows separately. Equal net deposits alone are insufficient."""
        before, after = prev.ytd, self.ytd
        return (prev.end < self.start and prev.end.year == self.end.year
                and before is not None and after is not None and before.opening == after.opening
                and after.deposits - before.deposits == self.deposits
                and after.withdrawals - before.withdrawals == self.totals["Withdrawals"])

    def supports_income_estimate(self, prev):
        """Only bridge one missing calendar quarter, with matching per-fund balances."""
        return (self.verifies_gap_after(prev) and bool(self.opening_funds)
                and self.opening_funds == prev.closing_funds
                and (prev.end.month, self.start.month) in ((3, 6), (6, 9))
                and (prev.end + DAY).day == (self.start + DAY).day == 1)


def percent(flows):
    return (xirr(flows) * 100).quantize(Decimal(".000001"), rounding=ROUND_HALF_UP)


def measure(periods, label, start):
    """Refuse to bridge a missing valuation or unverified cash-flow interval."""
    end = periods[-1].end
    result = {"Period": label, "Start": str(start), "Date": str(end),
              "Closing": periods[-1].closing, "Status": "Unavailable"}
    selected = [p for p in periods if p.end > start]
    if not selected or selected[0].start != start:
        return dict(result, Details=f"Need coverage from the {start} close.")
    notes = []
    can_split = True
    estimated = False
    for prev, cur in zip(selected, selected[1:]):
        if prev.end != cur.start:
            if not cur.verifies_gap_after(prev):
                return dict(result, Details=f"Missing statements after {prev.end} through {cur.start}.")
            gap = f"Missing {prev.end + DAY} to {cur.start}. RBC confirms no deposits or withdrawals."
            if cur.supports_income_estimate(prev):
                estimated = True
                notes.append(gap + " Fund units and book costs support an estimate of zero reinvestments in the gap.")
            else:
                can_split = False
                notes.append(gap + " Reinvestments cover supplied statements only.")
        elif prev.closing != cur.opening:
            return dict(result, Details=f"Balances disagree at {prev.end}.")
    opening = selected[0].opening
    result["Opening"] = opening
    for key in (*INFLOWS, "Withdrawals", "Reinvested"):
        if key != "Reinvested" or selected[0].plan_totals is None:
            result[key] = sum((p.totals[key] for p in selected), ZERO)
    result["Grants"] = sum(result[k] for k in GRANTS)
    result["Growth"] = result["Closing"] - opening - sum(p.net_added for p in selected)
    if can_split and "Reinvested" in result:
        result["Growth composition"] = "Estimated" if estimated else "From statements"
        growth, income = result["Growth"], result["Reinvested"]
        result["Other growth"] = growth - income
        if growth > 0 and 0 <= income <= growth:
            share = (income * 100 / growth).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            result["Reinvested share %"] = share
            result["Other growth share %"] = 100 - share
    notes.extend(dict.fromkeys(p.note for p in selected if p.note))
    if any(p.missing_dates for p in selected):
        notes.insert(0, "Need website dates matching member and employer amounts for the full period.")
    else:
        endpoints = [(start, -opening), (end, result["Closing"])]
        events = [e for p in selected for e in p.events if e.cash]
        try:
            result["XIRR %"] = percent(endpoints + [(e.day, e.cash) for e in events])
            result["Status"] = "Review" if notes else "OK"
        except ValueError as exc:
            notes.append(str(exc))
        if result["Grants"] and "XIRR %" in result:
            try:
                result["With grants %"] = percent(
                    endpoints + [(e.day, e.cash) for e in events if e.category not in GRANTS])
            except ValueError:
                notes.append("Grant benefit rate needs a separate personal investment.")
    result["Details"] = " ".join(notes)
    return result


def years_before(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # February 29
        return date(day.year - years, 2, 28)


@dataclass
class Portfolio:
    name: str
    periods: list[Period]

    @cached_property
    def returns(self):
        out = {}
        for i, period in enumerate(self.periods):
            starts = [years_before(period.end, n) for n in (1, 3, 5)] + [self.periods[0].start]
            out[period.end] = [measure(self.periods[:i+1], label, start)
                               for label, start in zip(HORIZONS, starts)]
        return out

    def rows(self):
        for p in self.periods:
            common = {"Portfolio": self.name, "Source": p.source}
            for result in self.returns[p.end]:
                yield {**common, **result}
            yield {**common, **measure([p], "Statement", p.start)}
            for e in p.events:
                yield {**common, "Period": "Activity", "Date": str(e.day), "Category": e.category,
                       "Activity": e.label, "Amount": e.amount, "Cash flow": e.cash}


def problem(batch, path, reason):
    batch.errors[path] = str(reason)
    batch.checks.append({"Status": "ERROR", "Source": path.name, "Details": str(reason)})


def register(batch, portfolio):
    batch.portfolios.append(portfolio)
    batch.checks.extend(portfolio.rows())


DATE = r"([A-Za-z]+) (\d{1,2}), (\d{4})"
MONTHS = "January February March April May June July August September October November December".split()


def statement_date(month, day, year):
    return date(int(year), MONTHS.index(month.title()) + 1, int(day))


def rbc_year_totals(words, period):
    """Read the account summary, using right-aligned columns to preserve blank zero cells."""
    # RBC prints this period, year to date and since inception side by side.
    # Plain extracted text loses the position of empty cells.
    def single(label):
        matches = [w for w in words if re.sub("[^a-z0-9]", "", w["text"].lower()) == label]
        return matches[0] if len(matches) == 1 else None

    current, ytd = single("thisperiod"), single("yeartodate")
    if not current or not ytd or abs(current["top"] - ytd["top"]) > 3 or ytd["x1"] - current["x1"] < 40:
        return None
    rows = ["beginningaccountvalue", "amountin", "amountout", "changeinthevalueofyouraccount",
            f"valueofyouraccounton{MONTHS[period.end.month-1].lower()}{period.end.day}{period.end.year}"]
    columns = ([], [])
    top = current["top"]
    for label in rows:
        anchor = single(label)
        if not anchor or not 4 < anchor["top"] - top < 30:
            return None
        top = anchor["top"]
        cells = [None, None]
        for w in words:
            if abs(w["top"] - top) > 3 or w is anchor or w["x1"] > ytd["x1"] + 40:
                continue
            # Ignore the lifetime column. Reject ambiguous or malformed data
            # rather than guessing which period a value belongs to.
            index = next((i for i, h in enumerate((current, ytd)) if abs(w["x1"] - h["x1"]) <= 6), None)
            if (index is None or cells[index] is not None
                    or not re.fullmatch(r"\$?-?(?:\d+|\d{1,3}(?:,\d{3})+)\.\d\d", w["text"])):
                return None
            cells[index] = Decimal(w["text"].replace(",", "").lstrip("$"))
        if None in cells and label not in ("amountin", "amountout"):
            return None
        for column, value in zip(columns, cells):
            column.append(value or ZERO)
    if columns[0] != [period.opening, period.deposits, -period.totals["Withdrawals"],
                      period.closing - period.opening - period.net_added, period.closing]:
        return None
    opening, deposits, out, growth, closing = columns[1]
    if (closing != period.closing or opening + deposits + out + growth != closing
            or deposits < period.deposits or -out < period.totals["Withdrawals"]):
        return None
    return YearTotals(opening, deposits, -out)


def rbc_event(row):
    text = row["Description"]
    label = re.sub(r"[\s-]", "", text).lower()
    if label == "investmentswitch":
        return None
    if label in ("incomereinvested", "dividendreinvested", "reinvested", "interestreinvested"):
        category = "Reinvested"
    elif re.fullmatch(r"contribution(?:employee|\d+)?", label):
        category = "Personal"
    elif label == "contributionemployer":
        category = "Employer"
    elif label == "transferin":
        category = "Transfers in"
    elif label == "internalcontribution":
        category = "Other inflows"
    elif label == "withdrawal":
        category = "Withdrawals"
    elif re.fullmatch(r"grant\d*", label):
        category = "Federal" if label != "grant" else "Other grants"
    elif re.fullmatch(r"pgqc\d*", label):
        category = "Quebec"
    else:
        raise ValueError(f"Cannot classify {text} for investment performance.")
    if (row["Value"] < 0) != (category == "Withdrawals"):
        raise ValueError(f"Check the sign of {text}.")
    return Event(date.fromisoformat(row["Date"]), category, abs(row["Value"]), text)


def rbc_fund_balances(pages, positions, reinvest_only):
    """Optional evidence for the growth split. Never create missing transactions."""
    # The activity table shows units and market value, but only investment
    # details give the ending book cost. Require one unambiguous fund table.
    if any(not p.code or not p.closing for p in positions):
        return (), ()
    text = "\n".join(pages)
    sections = re.findall(r"Your investment details with Royal Mutual Funds Inc\.(.*?)"
                          r"Your investment activity with Royal Mutual Funds Inc\.", text, re.S | re.I)
    if len(sections) != 1 or "BookCost" not in sections[0]:
        return (), ()
    money = r"(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}"
    units = r"(?:\d+|\d{1,3}(?:,\d{3})+)\.\d+"
    matches = re.findall(rf"\((RBF\d+)\)\s*\n{units} +({units}) +{units} +({money}) +({money})$",
                         sections[0], re.M)
    totals = re.findall(rf"^Total +\$({money}) +\$({money})$", sections[0], re.M)
    if len(matches) != len(positions) or len(totals) != 1:
        return (), ()

    def values(cells):
        return tuple(Decimal(v.replace(",", "")) for v in cells)

    funds = {code: values(cells) for code, *cells in matches}
    if (len(funds) != len(positions) or set(funds) != {p.code for p in positions}
            or values(totals[0]) != (sum(f[1] for f in funds.values()), sum(f[2] for f in funds.values()))):
        return (), ()
    opening, closing = [], []
    for p in positions:
        quantity, market, cost = funds[p.code]
        if quantity != p.closing or market != p.closing_value or cost <= 0:
            return (), ()
        closing.append((p.code, quantity, cost))
        # Undo only explicitly reported reinvestments in the later quarter.
        # Purchases, switches, sales and cost adjustments need other evidence.
        if reinvest_only and not p.capital_returns:
            opening.append((p.code, p.opening, cost - sum(r["Value"] for r in p.records)))
    return (tuple(sorted(opening)) if len(opening) == len(closing) else ()), tuple(sorted(closing))


def rbc_period(pages, source, parse_pages, reconcile):
    positions = parse_pages(pages, source)
    summary = "\n".join(pages[:2])
    dates = re.search(DATE + " to " + DATE, summary, re.I)
    if not dates:
        raise ValueError("Cannot read the RBC statement date range.")
    start = statement_date(*dates.groups()[:3]) - DAY
    end = statement_date(*dates.groups()[3:])
    if end <= start:
        raise ValueError("Invalid statement date range.")
    opening = closing = ZERO
    switches = Counter()
    events = []
    seen = {}
    for p in positions:
        _, check = reconcile(p, seen)
        if check["Status"] != "OK" or check["Duplicates skipped"]:
            raise ValueError(f"Verify {p.code or 'savings'} activity and balances before calculating returns.")
        if p.closing_date != str(end):
            raise ValueError("A holding date differs from the statement end date.")
        opening += p.opening_value
        closing += p.closing_value
        for r in p.records:
            if not str(start) < r["Date"] <= str(end):
                raise ValueError("Activity outside the statement period.")
            event = rbc_event(r)
            if event:
                events.append(event)
            else:
                switches[r["Date"]] += r["Value"]
    if any(switches.values()):
        raise ValueError("Switches must balance within the portfolio on the same date.")

    # The first summary combines funds and savings. RBC leaves zero cells
    # empty, so later YTD / lifetime columns can slide into the first slot.
    def check_amount(label, expected):
        m = re.search(r"^" + label + r"(?: +\$?(-?[\d,]+\.\d\d))?(?= |$)", summary, re.M | re.I)
        if not m or (expected and (not m[1] or Decimal(m[1].replace(",", "")) != expected)):
            raise ValueError(f"RBC summary does not agree with the activity tables ({label}).")
        if label.startswith("Valueof") and (not m[1] or Decimal(m[1].replace(",", "")) != expected):
            raise ValueError(f"RBC summary does not agree with the activity tables ({label}).")

    note = ""
    if any(e.category == "Other inflows" for e in events):
        note = "Internal contributions count as RBC inflows. Their funding source is unconfirmed."
    reinvest_only = not switches and all(e.category == "Reinvested" for e in events)
    initial, final = rbc_fund_balances(pages, positions, reinvest_only)
    period = Period(start, end, opening, closing, tuple(sorted(events)), source, note,
                    opening_funds=initial, closing_funds=final)
    check_amount("Beginningaccountvalue", opening)
    check_amount("Amountin", period.deposits)
    check_amount("Amountout", -period.totals["Withdrawals"])
    check_amount("Changeinthevalueofyouraccount", closing - opening - period.net_added)
    check_amount(f"Valueofyouraccounton{MONTHS[end.month-1]}{end.day},{end.year}", closing)
    return positions[0].account_number, positions[0].account.rsplit(":", 1)[0], period


def rbc_portfolios(batch, progress, parse_pages, reconcile):
    groups = defaultdict(list)
    for index, path in enumerate(batch.files, 1):
        if progress:
            progress(index, len(batch.files), path)
        try:
            if path.suffix.lower() != ".pdf":
                raise ValueError("RBC performance needs investment statement PDFs with market values.")
            with pdfplumber.open(path) as doc:
                pages = [page.extract_text() or "" for page in doc.pages]
                account, name, period = rbc_period(pages, path.name, parse_pages, reconcile)
                for page, content in zip(doc.pages[:2], pages[:2]):
                    if "Beginningaccountvalue" in content and re.search(r"Year\W*to\W*date", content, re.I):
                        period = replace(period, ytd=rbc_year_totals(page.extract_words(), period))
                        break
            groups[name].append((period, account, path))
        except Exception as exc:
            problem(batch, path, str(exc) or "Cannot read investment statement.")
    for name, group in sorted(groups.items()):
        periods = []
        if len({account for _, account, _ in group}) > 1:
            for _, _, path in group:
                problem(batch, path, "Different RBC accounts share this mapping. Review them separately.")
            continue
        for period, _, path in sorted(group, key=lambda item: item[0].start):
            if periods and period == periods[-1]:
                batch.checks.append({"Status": "Duplicate", "Source": path.name, "Portfolio": name,
                                     "Duplicates skipped": 1, "Details": "Identical statement period skipped."})
                continue
            if periods and period.start < periods[-1].end:
                problem(batch, path, f"Conflicting or overlapping statements ending {period.end}. "
                        "Remove the overlap. This portfolio is excluded.")
                break
            periods.append(period)
        else:
            register(batch, Portfolio(name, periods))


def sun_portfolio(batch, entries):
    """Use the statement comparison's unique purchases, including same-day repetitions."""
    batch.prices.clear()
    checks, batch.checks = batch.checks, []
    periods = []
    for row in checks:
        if "Closing CAD" not in row:
            batch.checks.append({k: v for k, v in row.items() if k in REPORT_COLUMNS})
            continue
        start = date.fromisoformat(row["Start"]) - DAY
        end = date.fromisoformat(row["Date"])
        opening = periods[-1].closing if periods and periods[-1].end == start else row["Opening CAD"]
        targets = row["Member target"], row["Employer target"]
        matched = (row.get("Member buy diff") == 0 and row.get("Employer buy diff") == 0)
        missing = bool(sum(targets)) and not matched
        events = []
        if matched:
            for e in entries:
                if row["Start"] <= e.day <= row["Date"]:
                    events.append(Event(date.fromisoformat(e.day),
                                        "Personal" if e.role == "Member" else "Employer",
                                        e.value, e.role + " contribution"))
        note = ""
        if row["Activity"] == "Check activity" and matched:
            note = "Cash matches. Review the unit or price discrepancy in Statement reconciliation."
        elif row["Activity"] == "Cash only":
            note = "Cash matches. Include the prior December PDF to check units."
        elif row["Activity"] == "Check activity" and not matched:
            missing = True
            note = "Website cash differs from statement contribution totals."
        if row.get("Units added", 0) < 0:
            missing = True
            note = "A unit decrease requires review before calculating returns."
        periods.append(Period(start, end, opening, row["Closing CAD"], tuple(sorted(events)),
                              row["Source"], note, targets, missing))
    if periods and not batch.errors:
        register(batch, Portfolio("Sun Life · Group RRSP", periods))
