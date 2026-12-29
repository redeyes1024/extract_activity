"""Convert RBC investments, mortgage payments or Sun Life activity to a GnuCash CSV."""

import argparse
import csv
import re
import sys
from collections import Counter
from configparser import Error as ConfigError
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfplumber

if __package__:
    from . import direct_investing as direct
    from .gnucash_export import COLUMNS, SPLIT_COLUMNS, import_row, split_rows
    from . import performance as perf
    from . import mortgage as loan
    from . import sun_life as sun
    from . import sun_statements
    from .configuration import check_mortgage, direct_mappings, direct_rows, mortgage_values, sun_values
    from .configuration import DEFAULT_INTEREST, GRANTS, Settings, grant_accounts, load_config, normalized
else:
    import direct_investing as direct
    from gnucash_export import COLUMNS, SPLIT_COLUMNS, import_row, split_rows
    import performance as perf
    import mortgage as loan
    import sun_life as sun
    import sun_statements
    from configuration import check_mortgage, direct_mappings, direct_rows, mortgage_values, sun_values
    from configuration import DEFAULT_INTEREST, GRANTS, Settings, grant_accounts, load_config, normalized


def project_paths():
    """Find the project root and settings independently of the working directory."""
    if getattr(sys, "frozen", False):
        folder = Path(sys.executable).resolve().parent
        # A standalone copy can still use a config.ini next to the executable.
        if (folder / "config.ini").is_file():
            return folder, folder / "config.ini"
        root = folder.parent if folder.name == "dist" else folder
    else:
        root = Path(__file__).resolve().parents[1]
    return root, root / "config" / "config.ini"


PROJECT_ROOT, CONFIG_PATH = project_paths()


def apply_config(config):
    global DIRECT_ROWS, SUN_SETTINGS, MORTGAGE_SETTINGS
    global ACCOUNT_MAP, ACTION_MAP, REINVEST_TRANSFER_ACCOUNT, CASH_SUFFIX, RESP_GRANT
    global FUND_GRANTS, GRANT_ACCOUNTS, CONFIG_ERROR, INTEREST_TRANSFER_ACCOUNT
    # Resolve the whole configuration before replacing the active mappings.
    (ACCOUNT_MAP, ACTION_MAP, REINVEST_TRANSFER_ACCOUNT, CASH_SUFFIX, RESP_GRANT,
     FUND_GRANTS, GRANT_ACCOUNTS, INTEREST_TRANSFER_ACCOUNT) = (
        dict(config.items("accounts")), dict(config.items("actions")),
        config.get("transfer_accounts", "reinvest"), config.get("transfer_accounts", "cash_suffix"),
        config.get(GRANTS, "RESP"), config.getboolean(GRANTS, "fund_grants", fallback=True),
        {normalized(label): account for label, account in grant_accounts(config).items() if account},
        config.get("transfer_accounts", "interest", fallback=DEFAULT_INTEREST),
    )
    DIRECT_ROWS = direct_rows(config)
    SUN_SETTINGS = sun_values(config)
    MORTGAGE_SETTINGS = mortgage_values(config)
    CONFIG_ERROR = ""


def edit_settings():
    return Settings(CONFIG_PATH, apply_config)


try:
    apply_config(load_config(CONFIG_PATH))
except (OSError, ConfigError, ValueError) as error:
    CONFIG_ERROR = f"Check {CONFIG_PATH}: {error}"
    ACCOUNT_MAP = {}


REPORT_COLUMNS = [
    "Source PDF", "Closing date", "Account", "Measure", "Opening", "Change",
    "Calculated closing", "Statement closing", "Difference", "Transactions",
    "Duplicates skipped", "Status", "Details",
]

DATE_RE = re.compile(r"^([a-zA-Z]{3})\s*(\d{1,2})\s*(\d{4})\s+(.+)$")
NUMBER_RE = re.compile(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?")
FUND_RE = re.compile(r"(.+?)\s*\(\s*(RBF\s*\d+)\s*\)(?:\s*\(continued\))?", re.I)
BALANCE_RE = re.compile(r"(opening|closing)\s*balance\s+(.+)", re.I)
GRANT_RE = re.compile(r"(grant|pgqc)(?:\s*-\s*\d+)?", re.I)
NUMBERED_CONTRIBUTION_RE = re.compile(r"contribution\s*-\s*\d+", re.I)
TRANSFER_IN_RE = re.compile(r"(transfer\s*in)\s+(.+)", re.I)
AMOUNT_IN_RE = re.compile(r"amount\s*in\s+(\S+)(?:\s+.*)?", re.I)
MUTUAL_TITLE = "yourinvestmentactivitywithroyalmutualfundsinc."
SAVINGS_TITLE = "yoursavingsdepositactivity"


def match_action(description: str) -> str:
    """Keep beneficiary IDs in the description while matching the activity."""
    if description.endswith("-"):
        # A detached grant number may otherwise be mistaken for a missing value.
        return ""
    grant = GRANT_RE.fullmatch(description)
    label = normalized(grant[1] if grant else description)
    for key, action in ACTION_MAP.items():
        if normalized(key) == label:
            return action
    if NUMBERED_CONTRIBUTION_RE.fullmatch(description):
        return match_action("Contribution")
    return ""


def grant_income(description):
    return GRANT_ACCOUNTS.get(normalized(description), RESP_GRANT)


def extract_date_and_rest(line):
    match = DATE_RE.fullmatch(line.strip())
    if not match:
        return None, None
    month, day, year, rest = match.groups()
    date = datetime.strptime(f"{month} {day} {year}", "%b %d %Y").date()
    return date.isoformat(), rest


def numbers(tokens, count):
    if len(tokens) != count or not all(NUMBER_RE.fullmatch(t) for t in tokens):
        raise ValueError(f"Expected {count} numeric columns, check the statement layout")
    return [Decimal(t.replace(",", "")) for t in tokens]


def extract_account_number(lines):
    for index, line in enumerate(lines):
        header = re.search(r"your\s*account\s*number", line, re.I)
        if header:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            match = re.search(r"\b(\d{6,12})\b", line[header.end():] + " " + following)
            if match:
                return match[1]
    return None


def check_trade(value, price, units):
    if price <= 0 or not units or (value < 0) != (units < 0):
        raise ValueError("Invalid price, unit count or transaction sign")
    # RBC prints dollars to cents, units to 0.001 and prices to 0.0001.
    tolerance = Decimal("0.005") + price * Decimal("0.0005") + abs(units) * Decimal("0.00005")
    if abs(price * units - value) > tolerance:
        raise ValueError("Transaction value does not match price times units")


def parse_transaction(date, rest, position):
    """Parse exactly the columns for the active table. Preserve numeric grant IDs."""
    count = 5 if position.code else 2
    description, *tokens = rest.rsplit(maxsplit=count)
    # An in-kind transfer may show only price, units, units held and market value.
    transfer_in = TRANSFER_IN_RE.fullmatch(rest) if position.code else None
    derive_value = transfer_in is not None and len(transfer_in[2].split()) == 4
    if derive_value:
        description, tokens = transfer_in[1], transfer_in[2].split()
    action = match_action(description)
    if not action:
        raise ValueError(f"Unknown activity or invalid columns: {description!r}")
    if derive_value:
        price, units, post, total = numbers(tokens, 4)
        if units <= 0 or (price * post).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != total:
            raise ValueError("Cannot verify the Transfer In price and resulting fund value")
        amount = (price * units).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        values = [amount, price, units, post, total]
    else:
        values = numbers(tokens, count)
    value, total = values[0], values[-1]
    if not value or (action in ("Buy", "Reinvest") and value < 0):
        raise ValueError(f"Invalid value for {description}")
    # An investment switch can be either leg of a transfer.
    if normalized(description) == "withdrawal" and value > 0:
        raise ValueError("Expected a negative withdrawal")

    price = units = post = ""
    if position.code:
        price, units, post = values[1:4]
        check_trade(value, price, units)
        if post < 0 or total < 0:
            raise ValueError("Negative fund balance")
    transfer = REINVEST_TRANSFER_ACCOUNT if action == "Reinvest" else position.cash
    if not position.code and action == "Reinvest" and normalized(description) == "interestreinvested":
        transfer = INTEREST_TRANSFER_ACCOUNT
    accounts = [position.account, transfer]
    if FUND_GRANTS and position.code and GRANT_RE.fullmatch(description):
        accounts.append(grant_income(description))
    if len(set(accounts)) != len(accounts) or any(
        not part.strip() for account in accounts for part in account.split(":")
    ):
        raise ValueError("Empty or conflicting GnuCash accounts, check config.ini")
    if derive_value:
        position.derived_transfers.append((date, value))
    return {
        "Date": date,
        "Description": description,
        "Action": action,
        "Value": value,
        "Price": price,
        "Amount": units,
        "Account": position.account,
        "Trancfer Account": transfer,
        "Units you own (post)": post,
        "Total value ($)": total,
        "Fund code": position.code,
        "Fund name": position.name,
        "Derived value": derive_value,
    }


def export_rows(record, position):
    """Keep the original PDF description and give each side its own register memo."""
    activity = record["Description"]
    description = f"{activity} src = {position.source}"
    statement = f"Statement ending {position.closing_date}." if position.closing_date else ""
    code = record["Fund code"]
    total = record["Total value ($)"]
    if code:
        memo = f"{code} — {record['Fund name']}"
        transfer_memo = f"{activity} — {record['Amount']} {code} units at CAD {record['Price']}"
        notes = f"Holding after trade {record['Units you own (post)']} units, market value CAD {total}."
        if record.get("Derived value"):
            notes += " Transfer value calculated from units and price."
    else:
        memo = record["Fund name"]
        transfer_memo = f"{activity} — {memo}"
        notes = f"Deposit balance after activity CAD {total}."
    yield {
        **record, "Description": description, "Notes": f"{notes} {statement}".strip(),
        "Memo": memo, "Transfer Memo": transfer_memo,
    }
    if FUND_GRANTS and record["Fund code"] and GRANT_RE.fullmatch(record["Description"]):
        # The funding entry and its purchase must be kept or skipped together.
        yield {
            "Date": record["Date"],
            "Description": description,
            "Action": record["Action"],
            "Value": record["Value"],
            "Account": record["Trancfer Account"],
            "Trancfer Account": grant_income(record["Description"]),
            "Notes": f"Grant deposited to cash for the {code} purchase. {statement}".strip(),
            "Memo": f"{activity} — funding for {code}",
            "Transfer Memo": f"{activity} — RESP cash deposit",
        }


@dataclass
class Position:
    """One fund or savings deposit table in one statement."""

    source: str
    account_number: str
    code: str
    name: str
    opening: Decimal | None = None
    closing: Decimal | None = None
    closing_date: str = ""
    opening_value: Decimal | None = None
    closing_value: Decimal | None = None
    records: list[dict] = field(default_factory=list)
    derived_transfers: list[tuple[str, Decimal]] = field(default_factory=list)
    capital_returns: list[tuple[str, Decimal]] = field(default_factory=list)

    @property
    def account(self):
        return f"{ACCOUNT_MAP[self.account_number]}:{self.code or 'SavingsDeposit'}"

    @property
    def cash(self):
        return f"{ACCOUNT_MAP[self.account_number]}:{CASH_SUFFIX}"

    def add_line(self, line):
        date, rest = extract_date_and_rest(line)
        text = rest or line
        balance = BALANCE_RE.fullmatch(text)
        if balance:
            tokens = balance[2].split()
            # Newly opened funds sometimes have a price and zero units but no total.
            if self.code and balance[1].lower() == "opening" and len(tokens) == 2:
                price, units = numbers(tokens, 2)
                if price <= 0 or units != 0:
                    raise ValueError("Only a zero-unit opening balance may omit its total")
                tokens.append("0.00")
            values = numbers(tokens, 3 if self.code else 1)
            amount = values[1] if self.code else values[0]
            if balance[1].lower() == "opening":
                if self.opening is not None or self.records or self.closing is not None:
                    raise ValueError("Unexpected second or out-of-order opening balance")
                self.opening = amount
                self.opening_value = values[-1]
            else:
                if self.closing is not None:
                    raise ValueError("Repeated closing balance")
                if date and any(row["Date"] > date for row in self.records):
                    raise ValueError("Transaction dated after statement closing date")
                self.closing = amount
                self.closing_value = values[-1]
                self.closing_date = date or ""
            return
        if not date:
            # Headers, distribution notes and other non-transaction lines.
            description = line.rsplit(maxsplit=5 if self.code else 2)[0]
            if re.match(r"^(?:[A-Za-z]{3}\s*\d|\d+[-/])", line) or match_action(description):
                raise ValueError("Missing or malformed transaction date")
            return
        capital = re.match(r"^return\s*of\s*capital\b", rest, re.I)
        if capital:
            # Prior-year disclosures affect cost, not units or cash.
            amount, = numbers(rest[capital.end():].split(), 1)
            if not self.code or amount <= 0:
                raise ValueError("Unexpected return of capital")
            self.capital_returns.append((date, amount))
            return
        if re.match(r"^income\s*record\s*date\s*holdings\b", rest, re.I):
            return
        if self.closing is not None:
            raise ValueError("Transaction after a closing balance, check the fund header")
        self.records.append(parse_transaction(date, rest, self))


def parse_pages(pages, source):
    """Read the activity tables, retaining an unfinished table across page breaks."""
    positions = []
    amount_in = None
    section = None
    current = None
    for page_number, text in enumerate(pages, 1):
        lines = text.splitlines()
        page_account = extract_account_number(lines)
        if page_number == 1:
            # The first amount is for this period, before any year-to-date figures.
            for line in lines:
                summary = AMOUNT_IN_RE.fullmatch(line.strip())
                if summary and NUMBER_RE.fullmatch(summary[1]):
                    amount_in = numbers([summary[1]], 1)[0]
                    break
            account = page_account
            if not account:
                raise ValueError("No account number on the first page")
            if not ACCOUNT_MAP.get(account):
                raise ValueError("Account is missing from [accounts] in config.ini")
        elif page_account and page_account != account:
            raise ValueError(f"Different account number on page {page_number}")
        if current is not None and current.closing is not None:
            current = section = None

        for line_number, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line:
                continue
            key = normalized(line)
            if re.fullmatch(r"page\d+of\d+", key):
                break
            if MUTUAL_TITLE in key:
                if section != "mutual" or (current and current.closing is not None):
                    current = None
                section = "mutual"
                continue
            if SAVINGS_TITLE in key:
                if section != "savings" or current.closing is not None:
                    current = Position(source, account, "", "RBC Savings Deposit")
                    positions.append(current)
                section = "savings"
                continue
            try:
                if not section:
                    # A changed or missing title must not hide a second table.
                    dated = DATE_RE.fullmatch(line)
                    if dated and (BALANCE_RE.fullmatch(dated[4]) or any(
                        match_action(dated[4].rsplit(maxsplit=count)[0]) for count in (2, 5)
                    )):
                        raise ValueError("Activity outside a recognized table")
                    continue
                fund = FUND_RE.fullmatch(line)
                if fund:
                    if section != "mutual":
                        raise ValueError("Fund header inside savings activity")
                    code = normalized(fund[2]).upper()
                    if not current or current.code != code or current.closing is not None:
                        current = Position(source, account, code, fund[1].strip())
                        positions.append(current)
                    continue
                if section == "mutual" and re.search(r"\(\s*[a-z]+\d|\(\s*RBF|^RBC\s", line, re.I):
                    raise ValueError(f"Unrecognized fund header: {line}")
                if current is None:
                    if DATE_RE.fullmatch(line) or BALANCE_RE.fullmatch(line):
                        raise ValueError("Missing fund header before activity")
                    continue
                current.add_line(line)
            except ValueError as exc:
                raise ValueError(f"Page {page_number}, line {line_number}: {exc}") from exc

    if not positions:
        raise ValueError("No recognized activity tables")
    if any(position.derived_transfers for position in positions):
        # A price-times-units estimate alone cannot establish the amount transferred.
        incoming = sum(row["Value"] for position in positions for row in position.records
                       if row["Value"] > 0 and row["Action"] != "Reinvest"
                       and normalized(row["Description"]) != "investmentswitch")
        if amount_in is None or incoming != amount_in:
            raise ValueError("Cannot confirm the Transfer In value against the statement's Amount in")
    return positions


def read_statement(path):
    with pdfplumber.open(path) as pdf:
        return parse_pages((page.extract_text() or "" for page in pdf.pages), path.name)


def transaction_key(position, record):
    # A different resulting balance distinguishes equal same-day purchases.
    return (
        position.account_number, position.code, record["Date"], normalized(record["Description"]),
        record["Value"], record["Price"], record["Amount"],
        record["Units you own (post)"] if position.code else record["Total value ($)"],
    )


def reconcile(position, seen):
    """Check the full table independently, then emit only new trade occurrences."""
    change = Decimal(0)
    issues = []
    duplicates = Counter()
    occurrences = Counter()
    rows = []
    previous = None
    for record in position.records:
        key = transaction_key(position, record)
        if key == previous:
            # An immediately repeated line with the same post-balance is a copy.
            duplicates[position.source] += 1
            continue
        previous = key
        change += record["Amount"] if position.code else record["Value"]
        post = record["Units you own (post)"] if position.code else record["Total value ($)"]
        if position.opening is not None and position.opening + change != post:
            issues.append(f"{record['Date']} expected {position.opening + change}, found {post}")

        # Keep repeated events in a table if intervening activity restored the
        # original balance. Compare occurrences only across separate tables.
        occurrences[key] += 1
        event = (key, occurrences[key])
        if event in seen:
            duplicates[seen[event]] += 1
        else:
            seen[event] = position.source
            rows.extend(export_rows(record, position))

    calculated = position.opening + change if position.opening is not None else None
    difference = None
    if calculated is None or position.closing is None:
        status = "INCOMPLETE"
        issues.append("Missing opening or closing balance")
    else:
        difference = calculated - position.closing
        if difference:
            issues.append("Calculated closing balance differs from statement")
        status = "MISMATCH" if issues else "OK"
    for filename, count in duplicates.items():
        issues.append(f"{count} duplicate(s) of transactions in {filename}")
    for date, value in position.derived_transfers:
        issues.append(f"{date} Transfer In ${value} calculated from units and price, verified against Amount in")
    for date, value in position.capital_returns:
        issues.append(f"{date} Return of capital ${value:.2f} — review book cost separately, excluded from CSV")

    return rows, {
        "Source PDF": position.source, "Closing date": position.closing_date,
        "Account": position.account, "Measure": "Units" if position.code else "Dollars",
        "Opening": position.opening, "Change": change, "Calculated closing": calculated,
        "Statement closing": position.closing, "Difference": difference,
        "Transactions": sum(occurrences.values()), "Duplicates skipped": duplicates.total(),
        "Status": status, "Details": " | ".join(issues),
    }


def write_csv(path, columns, records):
    """Replace a previous file only after all rows have been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                              delete=False)
    temp = Path(file.name)
    try:
        with file:
            writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@dataclass
class Batch:
    """A preview, held in memory until the user chooses a destination."""

    files: list[Path]
    rows: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    errors: dict[Path, str] = field(default_factory=dict)
    capital_returns: list[dict] = field(default_factory=list)
    brokerage: bool = False
    excluded: list[dict] = field(default_factory=list)
    sun_life: str = ""
    performance: str = ""
    portfolios: list = field(default_factory=list)
    mortgage: bool = False
    mortgage_summary: str = ""
    prices: list[dict] = field(default_factory=list)

    def sun_summary(self):
        totals = Counter()
        for row in self.rows:
            if row["Action"] == "Deposit":
                continue
            totals[row["Role"]] += row["Value"]
        periods = f"{self.rows[0]['Date']} to {self.rows[-1]['Date']} · " if self.rows else ""
        single = sorted({check["Date"] for check in self.checks if check["Status"] == "Check date"})
        warning = ""
        if single:
            dates = ", ".join(single[:3]) + ("…" if len(single) > 3 else "")
            warning = f"\nOnly one contributor on {dates}. Verify the activity before importing."
        held = sorted({check["Date"] for check in self.checks if check["Status"] == "Held"})
        if held:
            dates = ", ".join(held[:3]) + ("…" if len(held) > 3 else "")
            warning += f"\nHeld out of export: {dates}. See Activity for details."
        units = sum(r["Amount"] for r in self.rows if r["Action"] == "Buy")
        periods += f"{units:,.5f} units · "
        return (f"{periods}Member ${totals['Member']:,.2f} · Employer ${totals['Employer']:,.2f}"
                f" · Total ${sum(totals.values()):,.2f}{warning}")

    @property
    def contributions(self):
        return [row for row in self.excluded if row["Status"] == "Contribution"]

    @property
    def duplicates(self):
        if self.brokerage:
            return len(self.excluded) - len(self.contributions)
        return sum(check.get("Duplicates skipped", 0) for check in self.checks)

    def splits(self):
        return split_rows(self.rows)

    def save(self, path, *, report=False, prices=False, allow_partial=False, multi_split=False,
             portfolio=None, as_of=None):
        path = Path(path)
        if multi_split and (report or prices or self.sun_life == "statements"):
            raise ValueError("Multi-split applies only to transaction exports.")
        if any(path.resolve() == f.resolve() for f in self.files):
            raise ValueError("Choose a destination separate from your input files.")
        if self.performance and report and not prices and path.suffix.lower() in (".pdf", ".html"):
            if __package__:
                from .performance_report import save_visual
            else:
                from performance_report import save_visual
            return save_visual(self, path, portfolio, as_of)
        if path.suffix.lower() != ".csv":
            raise ValueError("Choose a CSV file separate from your input files.")
        if self.performance:
            if not report or prices or multi_split:
                raise ValueError("Performance is a review report only.")
            write_csv(path, perf.REPORT_COLUMNS, self.checks)
        elif self.mortgage:
            if prices:
                raise ValueError("Mortgage reports do not export prices.")
            if report:
                write_csv(path, loan.REPORT_COLUMNS, self.checks)
            elif self.errors or not self.rows:
                raise ValueError("No validated mortgage allocations to export.")
            else:
                write_csv(path, SPLIT_COLUMNS, self.splits())
        elif self.sun_life == "statements":
            if report == prices:
                raise ValueError("Choose a statement report or a price CSV. Statements never export trades.")
            if report:
                write_csv(path, sun_statements.REPORT_COLUMNS, self.checks)
            elif self.errors or not self.prices:
                raise ValueError("Resolve statement errors before saving prices.")
            else:
                write_csv(path, sun_statements.PRICE_COLUMNS, self.prices)
        elif prices:
            if self.sun_life != "website" or report or self.errors or not self.prices:
                raise ValueError("Select valid Sun Life website activity or statements to save prices.")
            write_csv(path, sun_statements.PRICE_COLUMNS, self.prices)
        elif not report:
            if self.errors and not allow_partial:
                raise ValueError("Some statements failed validation. Review the errors first.")
            if not self.rows:
                raise ValueError("No transactions to export.")
            if multi_split:
                write_csv(path, SPLIT_COLUMNS, self.splits())
            else:
                write_csv(path, COLUMNS, map(import_row, self.rows))
        elif self.sun_life:
            write_csv(path, sun.REPORT_COLUMNS, self.checks)
        elif self.brokerage:
            write_csv(path, direct.REPORT_COLUMNS, self.checks + self.excluded)
        else:
            write_csv(path, REPORT_COLUMNS, self.checks)


def process_files(paths, progress=None, *, website=False, statements=False, from_date=None,
                  include_unpaired=False, mortgage=False, provisional=False, performance=""):
    """Use the appropriate source-specific validation and report for each batch."""
    files = sorted({Path(path).absolute() for path in paths},
                   key=lambda path: (path.name, str(path)))
    batch = Batch(files)
    if performance:
        if (performance not in ("rbc", "sun") or website or statements or mortgage or include_unpaired
                or provisional or from_date is not None):
            raise ValueError("Select only RBC or Sun Life performance, without import options.")
        if CONFIG_ERROR:
            raise ValueError(CONFIG_ERROR)
        batch.performance = performance
        if performance == "rbc":
            perf.rbc_portfolios(batch, progress, parse_pages, reconcile)
        else:
            entries = sun_statements.populate(batch, SUN_SETTINGS["fund_name"], progress)
            perf.sun_portfolio(batch, entries)
        return batch
    if mortgage:
        if website or statements or include_unpaired:
            raise ValueError("Process mortgage and Sun Life files separately.")
        if CONFIG_ERROR:
            raise ValueError(CONFIG_ERROR)
        check_mortgage(MORTGAGE_SETTINGS)
        batch.mortgage = True
        loan.populate(batch, MORTGAGE_SETTINGS, from_date, provisional, progress)
        return batch
    if provisional:
        raise ValueError("Provisional payments apply only to mortgages.")
    if website and statements:
        raise ValueError("Choose either Sun Life website activity or statement reconciliation.")
    if (from_date or include_unpaired) and not website:
        raise ValueError("The date filter and single-contributor option apply only to Sun Life website activity.")
    if statements:
        if CONFIG_ERROR:
            raise ValueError(CONFIG_ERROR)
        batch.sun_life = "statements"
        sun_statements.populate(batch, SUN_SETTINGS["fund_name"], progress)
        return batch
    if website:
        batch.sun_life = "website"
        try:
            if any(path.suffix.lower() != ".csv" for path in files):
                raise ValueError("Select only Sun Life website activity CSVs.")
            if CONFIG_ERROR:
                raise ValueError(CONFIG_ERROR)
            if from_date and date.fromisoformat(from_date).isoformat() != from_date:
                raise ValueError("Use YYYY-MM-DD for the first Sun Life purchase date.")
        except ValueError as error:
            batch.errors = {path: str(error) for path in files}
            batch.checks = [{"Source": path.name, "Status": "ERROR", "Details": str(error)}
                            for path in files]
            return batch
        sun.populate(batch, SUN_SETTINGS, progress, from_date, include_unpaired=include_unpaired)
        return batch
    if any(path.suffix.lower() == ".csv" for path in files):
        batch.brokerage = True
        try:
            if any(path.suffix.lower() != ".csv" for path in files):
                raise ValueError("Process PDF statements and Direct Investing CSVs separately.")
            if CONFIG_ERROR:
                raise ValueError(CONFIG_ERROR)
            mappings = direct_mappings(*DIRECT_ROWS, CASH_SUFFIX)
        except ValueError as error:
            batch.errors = {path: str(error) for path in files}
            batch.checks = [{"Source CSV": path.name, "Status": "ERROR", "Details": str(error)}
                            for path in files]
            return batch
        direct.populate(batch, mappings, CASH_SUFFIX, progress)
        return batch
    seen = {}
    for index, path in enumerate(files, 1):
        if progress:
            progress(index, len(files), path)
        try:
            if CONFIG_ERROR or not ACCOUNT_MAP:
                raise ValueError(CONFIG_ERROR or f"Configure [accounts] in {CONFIG_PATH}.")
            if path.suffix.lower() != ".pdf":
                raise ValueError("Select a PDF statement.")
            # Commit a file's deduplication state only if every balance passes.
            # Otherwise a failed file could hide trades from a later valid copy.
            candidate_seen = seen.copy()
            rows, checks, capital = [], [], []
            for position in read_statement(path):
                new_rows, check = reconcile(position, candidate_seen)
                rows.extend(new_rows)
                checks.append(check)
                for return_date, amount in position.capital_returns:
                    key = ("return-of-capital", position.account_number, position.code, return_date, amount)
                    if key not in candidate_seen:
                        candidate_seen[key] = path.name
                        capital.append({"Date": return_date, "Account": position.account, "Value": amount,
                                        "Source PDF": path.name})
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            batch.errors[path] = message
            batch.checks.append({"Source PDF": path.name, "Status": "ERROR", "Details": message})
            continue

        batch.checks.extend(checks)
        failures = [f"{check['Account']}: {check['Details']}"
                    for check in checks if check["Status"] != "OK"]
        if failures:
            batch.errors[path] = "\n".join(failures)
        else:
            seen = candidate_seen
            batch.rows.extend(rows)
            batch.capital_returns.extend(capital)
    return batch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="*", help="PDFs or CSVs, or omit for the desktop app")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--performance", choices=("rbc", "sun"), default="",
                        help="Review statement values, growth and XIRR. Use --report for results.")
    source.add_argument("--mortgage", action="store_true",
                        help="Review RBC mortgage PDFs and allocate existing chequing withdrawals (multi-split)")
    parser.add_argument("--include-provisional", action="store_true",
                        help="Include actual payments without a subsequent RBC mortgage balance")
    source.add_argument("--sun-website", action="store_true",
                        help="Sun Life website CSVs for new contributions and fund purchases")
    parser.add_argument("--include-unpaired", action="store_true",
                        help="Include verified single-contributor dates in --sun-website exports")
    source.add_argument("--sun-statements", action="store_true",
                        help="Reconcile Sun Life plan PDFs with optional website activity CSVs")
    parser.add_argument("--from-date", metavar="YYYY-MM-DD",
                        help="First Sun Life purchase or mortgage payment to include (required for mortgage CSVs)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install-launcher", action="store_true",
                      help="Add Statement Extractor to your Linux applications menu")
    mode.add_argument("--check", action="store_true", help="Check files without saving transactions")
    mode.add_argument("-o", "--output", type=Path, help="Destination for the GnuCash CSV")
    mode.add_argument("--prices", type=Path, help="Statement closing prices or Sun Life website purchase prices")
    parser.add_argument("--report", type=Path, help="Review CSV, or a single-portfolio PDF or HTML with --performance")
    parser.add_argument("--multi-split", action="store_true",
                        help="Write a multi-split transaction CSV for Advanced Portfolio with -o")
    args = parser.parse_args(argv)
    if args.performance and (args.output or args.install_launcher or not args.files):
        parser.error("--performance needs statement files and can only save --report")
    if args.include_provisional and not args.mortgage:
        parser.error("--include-provisional requires --mortgage")
    if args.multi_split and not args.output:
        parser.error("--multi-split requires a transaction output file (-o)")
    if args.install_launcher:
        if (args.files or args.report or args.mortgage or args.sun_statements or args.from_date
                or args.sun_website or args.include_unpaired):
            parser.error("Run --install-launcher without statements or a report.")
        from gi.repository import GLib
        if __package__:
            from .launcher import install_launcher
        else:
            from launcher import install_launcher
        try:
            print(f"Installed {install_launcher()}")
        except (OSError, GLib.Error) as exc:
            parser.error(str(exc))
        return 0
    if not args.files:
        if (args.check or args.output or args.report or args.mortgage or args.sun_statements
                or args.prices or args.from_date or args.sun_website or args.include_unpaired):
            parser.error("Select PDFs or CSVs for command-line processing")
        if __package__:
            from .desktop import launch
        else:
            from desktop import launch
        return launch(process_files, edit_settings)

    if args.prices and not (args.sun_statements or args.sun_website):
        parser.error("--prices requires --sun-statements or --sun-website")
    if args.include_unpaired and not args.sun_website:
        parser.error("--include-unpaired requires --sun-website")
    if args.sun_statements and args.output:
        parser.error("Statement review only writes --report or --prices. No transactions are generated.")
    destination = args.output or args.prices
    if destination and args.report and destination.resolve() == args.report.resolve():
        parser.error("Choose different files for the export and report")
    if args.from_date is not None and (not (args.sun_website or args.mortgage) or not args.from_date):
        parser.error("--from-date requires --sun-website or --mortgage and a date (YYYY-MM-DD)")
    try:
        batch = process_files(args.files, from_date=args.from_date,
                              statements=args.sun_statements, website=args.sun_website,
                              include_unpaired=args.include_unpaired, mortgage=args.mortgage,
                              provisional=args.include_provisional, performance=args.performance)
        if args.report:
            batch.save(args.report, report=True)
        if batch.performance:
            for portfolio in batch.portfolios:
                end = portfolio.periods[-1].end
                print(f"{portfolio.name} as of {end}  ·  CAD {portfolio.periods[-1].closing:,.2f}")
                for row in portfolio.returns[end]:
                    rate = f"{row['XIRR %']:.2f}%" if "XIRR %" in row else "unavailable"
                    print(f"  {row['Period']} XIRR {rate}  {row['Details']}".rstrip())
            for path, error in batch.errors.items():
                print(f"{path}: {error}", file=sys.stderr)
            return int(bool(batch.errors) or not batch.portfolios)
        if args.sun_statements:
            print(f"{len(batch.prices)} distinct statement prices. No transactions generated.")
            for row in batch.checks:
                print(f"{row.get('Date', '')} {row['Status']} {row.get('Source', '')} "
                      f"{row.get('Activity', '')} {row.get('Details', '')}")
            if batch.errors:
                print("Validation failed. No price CSV written.", file=sys.stderr)
                return 1
            if args.prices:
                batch.save(args.prices, prices=True)
                print(f"Saved closing prices to {args.prices}")
            return 0
        for entry in batch.capital_returns:
            print(f"{entry['Date']} {entry['Account']} return of capital ${entry['Value']:.2f} "
                  "requires separate book-cost review. Excluded from import CSV.")
        if batch.errors:
            for path, error in batch.errors.items():
                print(f"{path}: {error}", file=sys.stderr)
            print("Validation failed. No import CSV written.", file=sys.stderr)
            return 1
        if batch.mortgage:
            print(batch.mortgage_summary)
            if batch.rows:
                print(f"Estimated splits. Verify withdrawals already in {MORTGAGE_SETTINGS['clearing']} "
                      "and exclude any previously allocated payments.")
                args.multi_split = True
        elif batch.sun_life:
            print(batch.sun_summary())
            print("Deposits and purchases use Sun Life posting dates. Exclude previously recorded contributions.")
            for check in batch.checks:
                if check["Status"] != "Deposit + Buy":
                    print(f"{check['Source']} {check['Date']} {check['Status']}: {check['Details']}")
        elif batch.brokerage:
            for row in batch.contributions:
                print(f"Excluded {row['Account']} contribution ${row['Value']:.2f} "
                      f"{row['Date']} (settled {row['Settlement Date']}). Verify in chequing.")
            for row in batch.checks:
                print(f"{row['Account']} change {row['Change']} {row['Measure']}")
            print("Changes include contributions. No previous imports or opening balances checked.")
        else:
            print(f"All {len(batch.checks)} balances matched.")
        if args.multi_split:
            splits = batch.splits()
            count = len({r["Transaction ID"] for r in splits})
            print(f"{count} transactions in {len(splits)} splits. Skipped {batch.duplicates} duplicates.")
        else:
            print(f"{len(batch.rows)} import rows. Skipped {batch.duplicates} duplicates.")
        if args.prices:
            batch.save(args.prices, prices=True)
            print(f"Saved purchase prices to {args.prices}")
        elif args.output and batch.rows:
            batch.save(args.output, multi_split=args.multi_split)
            if args.multi_split:
                print("Use the GnuCash multi-split preset. Do not also import the single-line CSV.")
            print(f"Saved transactions to {args.output}")
        elif not batch.rows:
            print("No transactions to export. No import CSV written.")
            if batch.mortgage and args.output:
                return 1
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Could not save CSV: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
