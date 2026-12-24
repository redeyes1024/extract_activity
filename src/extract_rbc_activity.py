"""Convert RBC investment activity to a reconciled GnuCash CSV."""

import argparse
import csv
import re
import sys
from collections import Counter
from configparser import ConfigParser
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfplumber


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


def load_config(config_path):
    config = ConfigParser()
    config.optionxform = str
    # A fresh checkout can run tests with the example's empty account map.
    path = config_path if config_path.exists() else config_path.with_name("config.example.ini")
    if not path.is_file():
        raise FileNotFoundError(f"Missing configuration: {config_path}")
    with path.open(encoding="utf-8") as file:
        config.read_file(file)
    return config


PROJECT_ROOT, CONFIG_PATH = project_paths()
config = load_config(CONFIG_PATH)
INPUT_DIR = PROJECT_ROOT / config.get("paths", "input_dir")
OUTPUT_CSV = PROJECT_ROOT / config.get("paths", "output_csv")
ACTION_MAP = dict(config.items("actions"))
ACCOUNT_MAP = dict(config.items("accounts"))
REINVEST_TRANSFER_ACCOUNT = config.get("transfer_accounts", "reinvest")
CASH_SUFFIX = config.get("transfer_accounts", "cash_suffix")
RESP_GRANT = config.get("governement_grants", "RESP")

# Keep the historical spelling and order for saved GnuCash import mappings.
COLUMNS = [
    "Date", "Description", "Action", "Value", "Price", "Amount", "Account",
    "Trancfer Account", "Units you own (post)", "Total value ($)", "Fund code", "Fund name",
]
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
MUTUAL_TITLE = "yourinvestmentactivitywithroyalmutualfundsinc."
SAVINGS_TITLE = "yoursavingsdepositactivity"


def normalized(text):
    return re.sub(r"[\s-]+", "", text).casefold()


def match_action(description: str) -> str:
    """Match a whole label, allowing numbered grants such as 'Grant - 01'."""
    if description.endswith("-"):
        # A detached grant number may otherwise be mistaken for a missing value.
        return ""
    grant = GRANT_RE.fullmatch(description)
    label = normalized(grant[1] if grant else description)
    for key, action in ACTION_MAP.items():
        if normalized(key) == label:
            return action
    return ""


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
    action = match_action(description)
    if not action:
        raise ValueError(f"Unknown activity or invalid columns: {description!r}")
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
    accounts = [position.account, transfer]
    if position.code and GRANT_RE.fullmatch(description):
        accounts.append(RESP_GRANT)
    if len(set(accounts)) != len(accounts) or any(
        not part.strip() for account in accounts for part in account.split(":")
    ):
        raise ValueError("Empty or conflicting GnuCash accounts, check config.ini")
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
    }


def export_rows(record, source):
    description = f"{record['Description']} src = {source}"
    yield {**record, "Description": description}
    if record["Fund code"] and GRANT_RE.fullmatch(record["Description"]):
        # The funding entry and its purchase must be kept or skipped together.
        yield {
            "Date": record["Date"],
            "Description": description,
            "Action": record["Action"],
            "Value": record["Value"],
            "Account": record["Trancfer Account"],
            "Trancfer Account": RESP_GRANT,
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
    records: list[dict] = field(default_factory=list)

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
            values = numbers(balance[2].split(), 3 if self.code else 1)
            amount = values[1] if self.code else values[0]
            if balance[1].lower() == "opening":
                if self.opening is not None or self.records or self.closing is not None:
                    raise ValueError("Unexpected second or out-of-order opening balance")
                self.opening = amount
            else:
                if self.closing is not None:
                    raise ValueError("Repeated closing balance")
                if date and any(row["Date"] > date for row in self.records):
                    raise ValueError("Transaction dated after statement closing date")
                self.closing = amount
                self.closing_date = date or ""
            return
        if not date:
            # Headers, distribution notes and other non-transaction lines.
            description = line.rsplit(maxsplit=5 if self.code else 2)[0]
            if re.match(r"^(?:[A-Za-z]{3}\s*\d|\d+[-/])", line) or match_action(description):
                raise ValueError("Missing or malformed transaction date")
            return
        if re.match(r"^(?:return\s*of\s*capital|income\s*record\s*date\s*holdings)\b", rest, re.I):
            return
        if self.closing is not None:
            raise ValueError("Transaction after a closing balance, check the fund header")
        self.records.append(parse_transaction(date, rest, self))


def parse_pages(pages, source):
    """Read the activity tables, retaining an unfinished table across page breaks."""
    positions = []
    section = None
    current = None
    for page_number, text in enumerate(pages, 1):
        lines = text.splitlines()
        page_account = extract_account_number(lines)
        if page_number == 1:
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
            rows.extend(export_rows(record, position.source))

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


def main(check_only=False):
    if not ACCOUNT_MAP:
        print(f"Configure [accounts] in {CONFIG_PATH} using config.example.ini as a guide.",
              file=sys.stderr)
        return 1
    input_dir = Path(INPUT_DIR)
    output = Path(OUTPUT_CSV)
    report = output.with_name(f"{output.stem}_reconciliation.csv")
    if not input_dir.is_dir():
        print(f"Input folder not found: {input_dir.resolve()}", file=sys.stderr)
        return 1
    files = sorted(p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    if not files:
        print("No PDF files found. No files written.", file=sys.stderr)
        return 1

    rows, checks, seen = [], [], {}
    for path in files:
        print(f"Processing: {path}")
        try:
            positions = read_statement(path)
        except Exception as exc:
            checks.append({"Source PDF": path.name, "Status": "ERROR", "Details": str(exc)})
            continue
        for position in positions:
            new_rows, check = reconcile(position, seen)
            rows.extend(new_rows)
            checks.append(check)

    write_csv(report, REPORT_COLUMNS, checks)
    skipped = sum(check.get("Duplicates skipped", 0) for check in checks)
    print(f"Reconciliation: {report}. Skipped {skipped} duplicate transaction(s).")
    failures = [check for check in checks if check["Status"] != "OK"]
    if failures:
        for check in failures:
            print(f"{check['Source PDF']}: {check['Status']} - {check['Details']}", file=sys.stderr)
        print("Validation failed. No import CSV written. Do not import an old CSV.", file=sys.stderr)
        return 1
    if check_only:
        print(f"All {len(checks)} balances matched. {len(rows)} import rows. Import CSV unchanged.")
        return 0
    if not rows:
        print("No transactions to export. Any previous import CSV is unchanged.")
        return 0

    write_csv(output, COLUMNS, rows)
    print(f"Done. Saved {len(rows)} rows to {output}. All {len(checks)} balances matched.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Write the reconciliation report only, leaving the import CSV unchanged")
    sys.exit(main(check_only=parser.parse_args().check))
