"""Reclassify existing RESP deposits in a separate GnuCash XML copy.

Dry run by default. The RBC CSV supplies independent evidence for each
deposit. Only the current INI and the book determine the destination accounts.
"""

import argparse
import csv
import gzip
import io
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from configparser import ConfigParser, Error as ConfigError
from fractions import Fraction
from pathlib import Path


DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "config.ini"
NS = {prefix: "http://www.gnucash.org/XML/" + prefix
      for prefix in ("gnc", "act", "cmdty", "trn", "ts", "split", "slot")}
GRANTS = "governement_grants"
LABELS = ("Grant - 01", "Grant - 02", "PGQC - 01", "PGQC - 02")
DESCRIPTION = re.compile(r"(Grant|PGQC)\s*-\s*(0[12])\s+src\s*=\s*.+\.pdf", re.I)
REPORT = ("Status", "Date", "Grant", "Amount CAD", "Income account", "Transaction ID", "Reason")


def field(element, key):
    return element.findtext(key, "", NS)


def grant_label(description):
    match = DESCRIPTION.fullmatch(description)
    if match:
        return f"{'Grant' if match[1].lower() == 'grant' else 'PGQC'} - {match[2]}"


def settings(data):
    config = ConfigParser(interpolation=None)
    config.read_string(data.decode("utf-8-sig"))
    old = config.get(GRANTS, "RESP")
    targets = {label: config.get(GRANTS, label) for label in LABELS}
    if not all(targets.values()) or len({old, *targets.values()}) != 5:
        raise ValueError("Configure four distinct grant destinations and a separate original account.")
    suffix = config.get("transfer_accounts", "cash_suffix")
    cash = {f"{parent}:{suffix}" for parent in config["accounts"].values()}
    return old, targets, cash


def reference(data, cash):
    # Identical deposits can legitimately occur more than once on a given date.
    expected = Counter()
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        if row["Account"] in cash and not row["Fund code"] and grant_label(row["Description"]):
            expected[row["Date"], row["Description"], row["Account"], Fraction(row["Value"])] += 1
    if not expected:
        raise ValueError("No numbered grant deposits in the reference CSV.")
    return expected


def account_index(book):
    accounts = {field(a, "act:id"): a for a in book.findall("gnc:account", NS)}

    def full_name(guid):
        parts = []
        seen = set()
        while field(accounts[guid], "act:type") != "ROOT":
            if guid in seen:
                raise ValueError("Account parent cycle")
            seen.add(guid)
            parts.append(field(accounts[guid], "act:name"))
            guid = field(accounts[guid], "act:parent")
        return ":".join(reversed(parts))

    paths = {guid: full_name(guid) for guid in accounts}
    if len(set(paths.values())) != len(paths):
        raise ValueError("Ambiguous account paths")
    return accounts, paths, {name: guid for guid, name in paths.items()}


def cad(element, key):
    return (field(element, key + "/cmdty:space"), field(element, key + "/cmdty:id")) == ("CURRENCY", "CAD")


def plan(root, ini, export):
    old, targets, cash = settings(ini)
    expected = reference(export, cash)
    book, = root.findall("gnc:book", NS)
    accounts, paths, ids = account_index(book)
    for name in [old, *targets.values()]:
        account = accounts[ids[name]]
        if field(account, "act:type") != "INCOME" or not cad(account, "act:commodity"):
            raise ValueError(f"Expected CAD income account {name}")
        for slot in account.findall("act:slots/slot", NS):
            if field(slot, "slot:key") == "placeholder" and field(slot, "slot:value") == "true":
                raise ValueError(f"Placeholder account {name}")

    moves = {}
    report = []
    for txn in book.findall("gnc:transaction", NS):
        splits = txn.findall("trn:splits/trn:split", NS)
        income = [s for s in splits if paths[field(s, "split:account")] in (old, *targets.values())]
        if not income:
            continue
        date = field(txn, "trn:date-posted/ts:date")[:10]
        desc = field(txn, "trn:description")
        label = grant_label(desc)
        item = income[0]
        current = paths[field(item, "split:account")]
        amount = -Fraction(field(item, "split:value"))
        destination = targets.get(label, "")
        status, reason = "Review", ""
        if not label or len(splits) != 2 or len(income) != 1:
            reason = "Unrecognized description or split structure"
        else:
            other = next(s for s in splits if s is not item)
            other_id = field(other, "split:account")
            key = (date, desc, paths[other_id], amount)
            if not cad(txn, "trn:currency") or not cad(accounts[other_id], "act:commodity"):
                reason = "Unexpected currency"
            elif amount <= 0 or Fraction(field(other, "split:value")) != amount or any(
                Fraction(field(s, "split:value")) != Fraction(field(s, "split:quantity")) for s in splits
            ):
                reason = "Unexpected split values"
            elif not expected[key]:
                reason = "No matching CSV occurrence"
            elif current == destination:
                status = "Already assigned"
                expected[key] -= 1
            elif current != old or field(item, "split:reconciled-state") != "n":
                reason = "Income split already assigned elsewhere or reconciled"
            else:
                split_id = field(item, "split:id")
                if not split_id or split_id in moves:
                    raise ValueError("Missing or duplicate split ID")
                moves[split_id] = ids[destination]
                item.find("split:account", NS).text = ids[destination]
                expected[key] -= 1
                status = "Reassign"
        report.append((status, date, label, f"{float(amount):.2f}", destination, field(txn, "trn:id"), reason))

    for (date, desc, _, amount), count in expected.items():
        label = grant_label(desc)
        for _ in range(count):
            report.append(("CSV only", date, label, f"{float(amount):.2f}", targets[label], "",
                           "No matching deposit in this book. No transaction added."))
    return ids[old], moves, report


def patch_xml(xml, planned, old_id, moves):
    """Preserve all original XML bytes except the selected split account IDs."""
    before = f'<split:account type="guid">{old_id}</split:account>'.encode()

    def change(match):
        raw = match[0]
        if before not in raw:
            return raw
        split = re.search(rb'<split:id type="guid">([a-f0-9]{32})</split:id>', raw)
        if not split or split[1].decode() not in moves:
            return raw
        target = moves[split[1].decode()]
        return raw.replace(before, f'<split:account type="guid">{target}</split:account>'.encode(), 1)

    result = re.sub(rb"<trn:split>.*?</trn:split>", change, xml, flags=re.S)
    # The entire parsed document must match the planned tree, including every
    # date, amount, ID, reconciliation flag, fund purchase and account.
    if ET.tostring(ET.fromstring(result)) != ET.tostring(planned):
        raise ValueError("XML verification failed. No book written.")
    return result


def create(path, data):
    # Refuse to overwrite anything, including the original book or a symlink.
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
        file.write(data)


def run(book, export, config, output=None, report=None):
    original, source, ini = book.read_bytes(), export.read_bytes(), config.read_bytes()
    compressed = original.startswith(b"\x1f\x8b")
    xml = gzip.decompress(original) if compressed else original
    if b"<!DOCTYPE" in xml or b"\x00" in xml:
        raise ValueError("Expected a UTF-8 GnuCash XML file without a DTD.")
    root = ET.fromstring(xml)
    old_id, moves, rows = plan(root, ini, source)
    checked = patch_xml(xml, root, old_id, moves)
    counts = Counter(row[0] for row in rows)
    if report:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(REPORT)
        writer.writerows(rows)
        create(report, buf.getvalue().encode("utf-8"))
    if counts["Review"]:
        raise ValueError(f"{counts['Review']} entries need review. No book written.")
    if output:
        if not moves:
            raise ValueError("No changes needed. No book written.")
        if output.suffix.lower() != ".gnucash":
            raise ValueError("Choose a new .gnucash file.")
        if (book.read_bytes(), export.read_bytes(), config.read_bytes()) != (original, source, ini):
            raise ValueError("An input changed during verification. No book written.")
        create(output, gzip.compress(checked, mtime=0) if compressed else checked)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book", type=Path)
    parser.add_argument("export", type=Path, help="RBC transaction CSV for the same periods")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, help="New .gnucash copy. Omit for dry run.")
    parser.add_argument("--report", type=Path, help="New audit CSV")
    args = parser.parse_args()
    try:
        counts = run(**vars(args))
        print("Wrote copy" if args.output else "Dry run", dict(counts))
    except (ConfigError, ET.ParseError, KeyError, ValueError, OSError, ZeroDivisionError) as error:
        parser.error(str(error))
