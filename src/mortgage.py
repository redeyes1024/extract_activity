"""Reclassify existing CAD chequing withdrawals without posting to the bank again."""

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pdfplumber


CENT = Decimal(".01")
ZERO = Decimal("0.00")
DAY = r"([A-Za-z]+ \d{1,2}, \d{4})"
MONEY = r"(-?\$(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?!\d)"
PERCENT = r"(\d+(?:\.\d+)?)%"
MONTHS = "January February March April May June July August September October November December".split()
RBC_HEADER = ["Account Type", "Account Number", "Transaction Date", "Cheque Number",
              "Description 1", "Description 2", "CAD$", "USD$"]
REPORT_COLUMNS = ["Status", "Date", "Source", "Opening", "Payment", "Extra", "Principal",
                  "Interest", "Balance", "Rate", "Next due", "Maturity", "Difference",
                  "Duplicates skipped", "Details"]


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def read_date(text):
    m, d, y = text.replace(",", "").split()
    return date(int(y), MONTHS.index(m) + 1, int(d))


def money(text):
    return Decimal(text.replace("$", "").replace(",", ""))


def required(pattern, text, label):
    match = re.search(pattern, text, re.I)
    if not match:
        raise ValueError(f"Missing or invalid {label} in the RBC mortgage PDF.")
    return match[1]


@dataclass(frozen=True)
class Statement:
    loan: str = field(repr=False)
    day: date
    balance: Decimal
    rate: Decimal
    regular: Decimal
    maturity: date
    due: date | None = None
    opening: Decimal | None = None
    principal: Decimal = ZERO
    interest: Decimal = ZERO
    extra: Decimal = ZERO
    adjustment: Decimal = ZERO
    prior_rate: Decimal | None = None

    @property
    def annual(self):
        return self.opening is not None

    @property
    def period_rate(self):
        # An estimate for a 14-day period, using Canadian semiannual compounding.
        return (1 + self.rate / 200) ** (Decimal(28) / 365) - 1

    def summary(self, filename):
        result = {"Status": "Annual" if self.annual else "Disclosure", "Source": filename,
                  "Date": self.day.isoformat(), "Balance": self.balance, "Rate": self.rate,
                  "Payment": self.regular, "Maturity": self.maturity.isoformat(),
                  "Next due": self.due.isoformat() if self.due else ""}
        if self.annual:
            result.update(Opening=self.opening, Principal=self.principal, Interest=self.interest,
                          Extra=self.extra, Details=f"Annual principal includes extras. Other adjustments {self.adjustment}.")
        return result


def parse_statement(first, second=""):
    text = " ".join(first.split())
    detail = " ".join(second.split())
    if "Royal Bank of Canada" not in text:
        raise ValueError("Expected an RBC mortgage statement or disclosure.")
    loan = required(r"Mortgage Number:\s*(\d{6,12}-\d{3})\b", text, "mortgage number")
    day = read_date(required("Statement Date: " + DAY, text, "statement date"))
    if "Annual Mortgage Statement" in text:
        if (day != date(day.year, 12, 31) or "Mortgage Type Fixed Rate" not in detail
                or "Payment Frequency Bi-weekly Accelerated" not in detail
                or f"December 31, {day.year}" not in detail):
            raise ValueError("Expected a fixed-rate accelerated biweekly year-end statement.")
        opening = money(required(r"Prior \([^)]+\) " + MONEY, text, "opening principal"))
        closing = money(required(r"Current \([^)]+\) " + MONEY, text, "closing principal"))
        totals = re.search(r"Principal paid: Interest paid: " + MONEY + " " + MONEY, text)
        if not totals:
            raise ValueError("Missing principal and interest paid.")
        principal, interest = map(money, totals.groups())
        regular_principal = -money(required("Principal Payments " + MONEY, text, "principal payments"))
        double = -money(required(r"Double-up®? Payments " + MONEY, text, "double-up payments"))
        prepaid = -money(required("Prepayments " + MONEY, text, "prepayments"))
        skipped = money(required(r"Skip-a-Payment®? " + MONEY, text, "skipped payments"))
        adjustment = money(required("Other Adjustments " + MONEY, text, "adjustment")) if "Other Adjustments" in text else ZERO
        if (min(principal, interest, regular_principal, double, prepaid) < 0 or skipped
                or regular_principal + double + prepaid != principal
                or opening - principal + adjustment != closing
                or money(required("Interest Paid this " + MONEY, detail, "interest paid")) != interest):
            raise ValueError("Annual mortgage amounts do not reconcile or a payment was skipped.")
        rate = Decimal(required("Rate as of " + PERCENT, detail, "year-end rate"))
        prior = Decimal(required(r"Rate\d* as of " + PERCENT, detail, "opening rate"))
        regular = money(required("Principal and " + MONEY, detail, "regular payment"))
        maturity = read_date(required("Renewal Date is .{0,90}?" + DAY, text, "renewal date"))
        result = Statement(loan, day, closing, rate, regular, maturity, opening=opening,
                           principal=principal, interest=interest, extra=double + prepaid,
                           adjustment=adjustment, prior_rate=prior)
    elif "Changes to Your Mortgage Terms" in text and "Disclosure Statement" in text:
        if "Mortgage Type Fixed" not in text or "Payment Accelerated Bi-Weekly" not in text:
            raise ValueError("Only fixed-rate accelerated biweekly disclosures are supported.")
        balance = money(required("Principal Balance " + MONEY, text, "principal balance"))
        rate = Decimal(required("Payment Details .{0,100}?" + PERCENT, text, "fixed rate"))
        regular = money(required("Principal and " + MONEY, text, "principal and interest"))
        if money(required("Total Instalment " + MONEY, text, "instalment")) != regular:
            raise ValueError("Payment includes additional charges. Check insurance or taxes.")
        maturity = read_date(required("Maturity Date " + DAY, text, "maturity date"))
        due = read_date(required("mortgage payment is due: .{0,110}?" + DAY, text, "next payment date"))
        if not 0 < (due - day).days <= 17:
            raise ValueError("Unexpected next payment date.")
        result = Statement(loan, day, balance, rate, regular, maturity, due=due)
    else:
        raise ValueError("Unsupported RBC mortgage document.")
    if not (0 < result.rate < 100 and result.balance > 0 and result.regular > 0 and day < maturity):
        raise ValueError("Check mortgage balance, payment, rate and renewal date.")
    return result


def read_pdf(path):
    try:
        with pdfplumber.open(path) as pdf:
            pages = [p.extract_text(x_tolerance=1) for p in pdf.pages[:2]]
    except Exception as exc:
        raise ValueError("Cannot read mortgage PDF. Check that it opens and contains text.") from exc
    if not pages:
        raise ValueError("Empty mortgage PDF.")
    return parse_statement(*pages)


def read_payments(path):
    """Accept RBC chequing downloads or a separate, positive Date,Payment list."""
    payments = defaultdict(list)
    account = None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None)
        if header not in (RBC_HEADER, ["Date", "Payment"]):
            raise ValueError("Expected an RBC chequing CSV or Date,Payment with positive CAD payments.")
        for n, row in enumerate(reader, 2):
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"Line {n} — unexpected number of columns.")
            if header == RBC_HEADER:
                kind, number, day, _, description, detail, value, usd = map(str.strip, row)
                if kind != "Chequing" or not number or account not in (None, number):
                    raise ValueError(f"Line {n} — expected a single RBC chequing account.")
                account = number
                if description.upper() != "MORTGAGE PAYMENT":
                    if "MORTGAGE" in (description + " " + detail).upper():
                        raise ValueError(f"Line {n} — unrecognized mortgage transaction.")
                    continue
                if usd or detail or not value.startswith("-"):
                    raise ValueError(f"Line {n} — expected an ordinary CAD mortgage debit.")
                value = value[1:]
            else:
                day, value = map(str.strip, row)
            if not re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", value) or Decimal(value) <= 0:
                raise ValueError(f"Line {n} — invalid mortgage payment.")
            try:
                when = (datetime.strptime(day, "%m/%d/%Y").date() if "/" in day
                        else date.fromisoformat(day))
            except ValueError as exc:
                raise ValueError(f"Line {n} — invalid payment date.") from exc
            payments[when].append(cents(Decimal(value)))
    return account, {day: sorted(amounts) for day, amounts in payments.items()}


def _validate_period(statement, payments, days, previous):
    if not days:
        raise ValueError("No payments for this mortgage period.")
    if abs((days[-1] - days[0]).days - 14 * (len(days) - 1)) > 3:
        raise ValueError("Payments do not follow the accelerated biweekly schedule.")
    if previous and previous.due and abs((days[0] - previous.due).days) > 3:
        raise ValueError(f"Expected a payment near {previous.due}. Add the missing chequing CSV.")
    if previous and previous.annual and (days[0] - previous.day).days > 17:
        raise ValueError(f"Missing payment history after {previous.day}.")
    for day, following in zip(days, days[1:]):
        if not 10 <= (following - day).days <= 18:
            raise ValueError(f"Check the biweekly payment gap between {day} and {following}.")
    for day in days:
        amounts = payments[day]
        if (amounts.count(statement.regular) != 1 or len(amounts) > 2
                or any(x > statement.regular for x in amounts)):
            raise ValueError(f"{day} — expected one regular payment of {statement.regular} "
                             "and at most one smaller extra payment. Check changes or duplicates.")
        if day >= statement.maturity:
            raise ValueError(f"{day} — mortgage renewal requires updated terms.")


def _allocate(terms, payments, days, opening, end, source, backwards=False):
    """Estimate each regular split and account explicitly for the closing difference."""
    rate = terms.period_rate
    if backwards:
        opening = end.balance
        for day in reversed(days):
            opening = cents((opening + sum(payments[day])) / (1 + rate))
    balance = opening
    result = []
    for day in days:
        interest = cents(balance * rate)
        principal = terms.regular - interest
        extra = sum(payments[day]) - terms.regular
        if principal <= 0 or principal + extra >= balance:
            raise ValueError(f"{day} — review final payment or negative amortization separately.")
        balance -= principal + extra
        result.append({"Date": day.isoformat(), "Status": "Estimate", "Source": source,
                       "Opening": balance + principal + extra, "Payment": terms.regular,
                       "Extra": extra, "Interest": interest, "Principal": principal,
                       "Balance": balance, "Rate": terms.rate, "Difference": ZERO,
                       "Details": "Estimated 14-day allocation."})
    if end:
        # A cent-scale variance is expected when the lender rounds differently.
        # Never absorb a missed withdrawal, a reset, fees or a material discrepancy.
        delta = end.balance - balance
        if abs(delta) > min(Decimal("1.00"), Decimal(".05") * len(days)):
            raise ValueError(f"{end.day} — calculated principal {balance} differs from "
                             f"RBC {end.balance} by {abs(delta)}. Check missing payments or terms.")
        last = result[-1]
        last["Balance"] = end.balance
        last["Interest"] += delta
        last["Principal"] -= delta
        last["Difference"] = delta
        if min(last["Interest"], last["Principal"]) < 0:
            raise ValueError("Closing difference would produce a negative split.")
        last["Status"] = "Matched"
        last["Details"] = f"Balance matched {end.day}. Interest rounding adjustment {delta:+.2f}."
        if backwards:
            for row in result:
                row["Details"] += " Opening estimated backwards from year-end."
    return result


def allocate(statements, payments, start):
    """Use earlier inputs as calculation context only. Never invent a withdrawal."""
    selected = sorted(d for d in payments if d >= start)
    if not selected:
        raise ValueError("No mortgage withdrawals on or after the selected date.")
    first, last = selected[0], selected[-1]
    # An intervening disclosure must not hide a missing first withdrawal.
    anchor = max((s for s in statements if s.day < start), key=lambda s: s.day, default=None)
    if anchor and anchor.due and start <= anchor.due < first - timedelta(days=3):
        raise ValueError(f"Expected a payment near {anchor.due}. Check the first chequing CSV.")
    if (first - start).days > 17:
        raise ValueError(f"First payment {first} is too far after {start}. Check missing history.")
    previous = max((s for s in statements if s.day < first), key=lambda s: s.day, default=None)
    ends = sorted((s for s in statements if first <= s.day <= last + timedelta(days=14 if s.annual else 3)),
                  key=lambda s: s.day)
    results = []
    # A partial first year can be reconstructed from a fixed-rate December
    # balance. Do this only when no intervening disclosure can serve as a start.
    if (ends and ends[0].annual and ends[0].day.year == start.year
            and start > date(start.year, 1, 1)
            and (not previous or (first - previous.day).days > 17)):
        end = ends.pop(0)
        days = [d for d in selected if d <= end.day]
        if (end.prior_rate != end.rate or end.extra or end.adjustment
                or (end.day - days[-1]).days >= 14
                or any(len(payments[d]) != 1 for d in days)
                or len(days) * end.regular > end.principal + end.interest):
            raise ValueError("Need a complete, unchanged biweekly period through year-end to estimate the opening.")
        _validate_period(end, payments, days, None)
        results.extend(_allocate(end, payments, days, None, end, str(end.day), backwards=True))
        previous = end
    if not previous:
        raise ValueError("Add the prior RBC balance or a fixed-rate year-end statement covering the first payments.")
    for end in [*ends, None]:
        through = end.day if end else last
        days = sorted(d for d in payments if previous.day < d <= through)
        if not days:
            if end:
                if end.balance != previous.balance:
                    raise ValueError(f"{end.day} — the balance changed without a matching withdrawal.")
                previous = end
            continue
        _validate_period(previous, payments, days, previous)
        if end:
            if (end.rate != previous.rate or end.regular != previous.regular or end.adjustment
                    or end.maturity != previous.maturity or (end.annual and end.prior_rate != end.rate)):
                raise ValueError(f"{end.day} — mortgage terms changed. Review the transition separately.")
            if (end.day - days[-1]).days > (13 if end.annual else 3):
                raise ValueError(f"Check missing payments between {days[-1]} and {end.day}.")
            if previous.annual and end.annual:
                total = sum(sum(payments[d]) for d in days)
                if (previous.balance != end.opening or total != end.principal + end.interest
                        or total - len(days) * end.regular != end.extra):
                    raise ValueError(f"{end.day} — withdrawals do not match annual principal and interest.")
        rows = _allocate(previous, payments, days, previous.balance, end, str(previous.day))
        for row in rows:
            if not end:
                row["Status"] = "Provisional"
                row["Details"] = "No subsequent RBC balance in this batch."
            if row["Date"] >= start.isoformat():
                results.append(row)
        if end:
            previous = end
    return results


def forecast(statement):
    """Illustrative regular payments only. No forecast row is a transaction."""
    if not statement.due:
        return
    day, balance, rate = statement.due, statement.balance, statement.period_rate
    while day < statement.maturity and balance > 0:
        interest = cents(balance * rate)
        principal = min(balance, statement.regular - interest)
        if principal <= 0:
            break
        yield {"Date": str(day), "Status": "Forecast", "Opening": balance, "Rate": statement.rate,
               "Payment": interest + principal, "Interest": interest, "Principal": principal,
               "Balance": balance - principal, "Details": "Regular payments only. Never imported."}
        balance -= principal
        day += timedelta(days=14)


def transactions(allocations, accounts):
    for row in allocations:
        for extra in (False, True):
            principal = row["Extra"] if extra else row["Principal"]
            if not principal:
                continue
            interest = ZERO if extra else row["Interest"]
            yield {
                "Date": row["Date"], "Action": "Principal" if extra else "Payment",
                "Description": "RBC Mortgage — extra principal" if extra else "RBC Mortgage — payment allocation",
                "Account": accounts["liability"], "Transfer Account": accounts["clearing"],
                "Interest Account": accounts["interest"], "Interest": interest,
                "Amount": principal, "Value": principal, "Price": None,
                "Memo": "Additional principal" if extra else "Principal repaid",
                "Transfer Memo": "Reclassify existing mortgage withdrawal",
                "Notes": f"Existing payment {principal + interest:.2f} CAD. {row['Details']}",
            }


def populate(batch, accounts, start, provisional, progress):
    docs, payments = {}, {}
    loan = bank = None
    csv_files = []
    if not batch.files:
        raise ValueError("Add at least one RBC mortgage PDF.")
    for index, path in enumerate(batch.files, 1):
        if progress:
            progress(index, len(batch.files), path)
        try:
            count = 0
            if path.suffix.lower() == ".pdf":
                doc = read_pdf(path)
                if loan and loan != doc.loan:
                    raise ValueError("Select documents for just one mortgage.")
                if doc.day in docs and docs[doc.day] != doc:
                    raise ValueError(f"Conflicting mortgage balances or terms on {doc.day}.")
                loan = doc.loan
                if doc.day in docs:
                    count = 1
                else:
                    docs[doc.day] = doc
                    batch.checks.append(doc.summary(path.name))
            elif path.suffix.lower() == ".csv":
                account, found = read_payments(path)
                if account and bank and account != bank:
                    raise ValueError("Select only one RBC chequing account.")
                for day, amounts in found.items():
                    if day in payments:
                        if payments[day] != amounts:
                            raise ValueError(f"Overlapping CSVs disagree on payments for {day}.")
                        count += len(amounts)
                bank = account or bank
                payments.update(found)
                csv_files.append(path)
            else:
                raise ValueError("Select RBC mortgage PDFs and chequing CSVs.")
            if count:
                batch.checks.append({"Status": "Duplicate", "Source": path.name, "Duplicates skipped": count})
        except (ValueError, OSError, csv.Error) as exc:
            batch.errors[path] = str(exc)
            batch.checks.append({"Status": "ERROR", "Source": path.name, "Details": str(exc)})
    if batch.errors:
        return
    ordered = sorted(docs.values(), key=lambda s: s.day)
    try:
        if not ordered:
            raise ValueError("Add at least one RBC mortgage PDF.")
        for doc in ordered:
            prior = docs.get(date(doc.day.year - 1, 12, 31))
            if doc.annual and prior and prior.balance != doc.opening:
                raise ValueError(f"{doc.day} — opening principal differs from the prior year-end.")
        if csv_files:
            if not start or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
                raise ValueError("Enter the first date to allocate as YYYY-MM-DD.")
            try:
                start_day = date.fromisoformat(start)
            except ValueError as exc:
                raise ValueError("Enter a valid calendar date as YYYY-MM-DD.") from exc
            rows = allocate(ordered, payments, start_day)
            batch.checks.extend(rows)
            included = [r for r in rows if provisional or r["Status"] != "Provisional"]
            batch.rows.extend(transactions(included, accounts))
            held = len(rows) - len(included)
            if included:
                principal = sum(r["Principal"] + r["Extra"] for r in included)
                interest = sum(r["Interest"] for r in included)
                batch.mortgage_summary = (
                    f"{included[0]['Date']} to {included[-1]['Date']}   ·   Opening ${included[0]['Opening']:,.2f}"
                    f"   ·   Principal ${principal:,.2f}   ·   Interest ${interest:,.2f}"
                    f"   ·   Remaining ${included[-1]['Balance']:,.2f}")
            if held:
                noun = "date" if held == 1 else "dates"
                batch.mortgage_summary += f"  {held} payment {noun} held for a later RBC balance."
            elif any(r["Status"] == "Provisional" for r in included):
                batch.mortgage_summary += "  Includes provisional payments."
        else:
            latest = ordered[-1]
            batch.mortgage_summary = (f"RBC principal ${latest.balance:,.2f} on {latest.day}. "
                                      "Add chequing CSVs to allocate recorded payments.")
        # A forecast based on an older disclosure would overlap real withdrawals.
        if not payments or max(payments) <= ordered[-1].day:
            batch.checks.extend(forecast(ordered[-1]))
    except ValueError as exc:
        path = csv_files[0] if csv_files else batch.files[-1]
        batch.errors[path] = str(exc)
        batch.checks.append({"Status": "ERROR", "Details": str(exc)})
