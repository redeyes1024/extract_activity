"""Read and edit the user's account mappings without changing a running batch."""

import re
import sys
from configparser import ConfigParser, Error as ConfigError
from copy import copy, deepcopy
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile


ACTIONS = ("Buy", "Reinvest", "Withdraw")
DEFAULT_INTEREST = "Income:Interest Income:Savings Interest"
GRANTS = "governement_grants"  # Historical spelling used in existing INI files.
GRANT_LABELS = ("Grant - 01", "Grant - 02", "PGQC - 01", "PGQC - 02")
DIRECT_SECTIONS = ("direct_investing", "direct_income", "direct_etfs")
SUN_FIELDS = {
    "fund_name": "Sun Life fund name",
    "cash_account": "RRSP cash account",
    "member_income_account": "Member income account",
    "employer_income_account": "Employer income account",
    "investment_account": "Mutual fund account",
}


def normalized(text):
    return re.sub(r"[\s-]+", "", text).casefold()


def grant_accounts(config):
    return {label: config.get(GRANTS, label, fallback="").strip() for label in GRANT_LABELS}


def read_ini(data):
    if b"\0" in data:
        raise ValueError("Choose a UTF-8 configuration file.")
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    config.read_string(data.decode("utf-8-sig"))
    return config


def template(path):
    example = path.with_name("config.example.ini")
    if not example.is_file():
        # The standalone build bundles only the example, never the private INI.
        folder = Path(__file__).resolve().parent
        if not getattr(sys, "frozen", False):
            folder = folder.parent
        example = folder / "config" / "config.example.ini"
    return example.read_bytes()


def load_config(path):
    return read_ini(path.read_bytes() if path.exists() else template(path))


def write_private(path, data):
    """Publish a complete, owner-only file, including when replacing an old backup."""
    file = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class InvalidSetting(ValueError):
    """The field and optional row to focus after a validation failure."""

    def __init__(self, field, message, row=None):
        super().__init__(message)
        self.field = field
        self.row = row


def check_path(value, field, title, row=None):
    if any(not part.strip() for part in value.split(":")) or "\n" in value or "\r" in value:
        raise InvalidSetting(field, f"Enter a valid {title} without empty account names.", row)


MORTGAGE_DEFAULTS = {
    "liability": "Liabilities:Loans:Mortgage Loan:RBC Mortgage",
    "clearing": "Expenses:Mortgage Payments",
    "interest": "Expenses:Interest:Mortgage Interest",
}


def mortgage_values(config):
    return {key: config.get("mortgage", key, fallback=value).strip()
            for key, value in MORTGAGE_DEFAULTS.items()}


def check_mortgage(values):
    for key, value in values.items():
        field = "mortgage_" + key
        check_path(value, field, "mortgage account")
        parent = "Liabilities" if key == "liability" else "Expenses"
        if not value.startswith(parent + ":"):
            raise InvalidSetting(field, f"Choose an account under {parent} for mortgage {key}.")
    clearing, interest = values["clearing"], values["interest"]
    if (clearing == interest or clearing.startswith(interest + ":") or interest.startswith(clearing + ":")):
        raise InvalidSetting("mortgage_interest", "Use separate accounts for withdrawals and interest.")


def sun_values(config):
    return {key: config.get("sun_life", key, fallback="").strip() for key in SUN_FIELDS}


def check_sun(values, *, require_accounts=True):
    used = set()
    for key, title in SUN_FIELDS.items():
        value = values[key]
        if key != "fund_name" and not value and not require_accounts:
            continue
        if not value or "\n" in value or "\r" in value:
            raise InvalidSetting(key, f"Enter the {title} in Settings → Sun Life.")
        if key != "fund_name":
            check_path(value, key, title)
            if value in used:
                raise InvalidSetting(key, "Use separate Sun Life cash, income and fund accounts.")
            used.add(value)


def direct_rows(config):
    parents, income, etfs = (dict(config[s]) if s in config else {} for s in DIRECT_SECTIONS)
    return ([(key, parents.get(key, ""), income.get(key, ""))
             for key in dict.fromkeys([*parents, *income])], list(etfs.items()))


def direct_mappings(accounts, securities, cash):
    """Keep brokerage accounts independent of PDF fund mappings, including on restore."""
    parents, income, etfs = {}, {}, {}
    for index, row in enumerate(accounts):
        number, parent, distributions = (s.strip() for s in row)
        if not re.fullmatch(r"[0-9]{6,12}", number) or number in parents:
            raise InvalidSetting("broker_number", "Enter a unique 6 to 12 digit broker account number.", index)
        check_path(parent, "broker_parent", "broker parent account", index)
        if parent in parents.values():
            raise InvalidSetting("broker_parent", "Use a separate parent for each brokerage account.", index)
        check_path(distributions, "broker_income", "ETF distribution income account", index)
        parents[number], income[number] = parent, distributions
    for index, (symbol, path) in enumerate(securities):
        symbol, path = symbol.strip().upper(), path.strip()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,24}", symbol) or symbol in etfs:
            raise InvalidSetting("etf_symbol", "Enter a unique CAD ETF symbol.", index)
        check_path(path, "etf_path", "relative ETF account path", index)
        if path in etfs.values() or path.split(":")[0] == cash:
            raise InvalidSetting("etf_path", "Use a separate account for each security and cash.", index)
        etfs[symbol] = path
    for index, account in enumerate(income.values()):
        if any(account == parent or account.startswith(parent + ":") for parent in parents.values()):
            raise InvalidSetting("broker_income", "Keep distribution income outside the brokerage assets.", index)
    return parents, income, etfs


def write_settings(file, config, original):
    """Update the single-line mapping fields while retaining comments and other sections."""
    if original is None:
        config.write(file)
        return

    pending = {
        "accounts": dict(config["accounts"]),
        **{section: dict(config[section]) for section in DIRECT_SECTIONS if section in config},
        "actions": dict(config["actions"]),
        "transfer_accounts": {key: config["transfer_accounts"][key]
                              for key in ("cash_suffix", "reinvest", "interest")},
        GRANTS: {key: config[GRANTS][key] for key in ("RESP", "fund_grants", *GRANT_LABELS)
                 if key in config[GRANTS]},
    }
    if "sun_life" in config:
        pending["sun_life"] = sun_values(config)
    if "mortgage" in config:
        pending["mortgage"] = mortgage_values(config)
    section = None
    blank_lines = 0

    def finish_section(name):
        for key, value in pending.pop(name, {}).items():
            file.write(f"{key} = {value}\n")

    for line in original.decode("utf-8-sig").splitlines():
        if not line.strip():
            blank_lines += 1
            continue
        header = re.match(r"\s*\[([^]]+)\]", line)
        if header:
            finish_section(section)
            section = header[1]
        elif section in pending and not line.lstrip().startswith(("#", ";")):
            option = re.match(r"(\s*([^:=]+?)\s*[:=]\s*)(.*)", line)
            if option:
                key = option[2].strip()
                if key in pending[section]:
                    line = option[1] + pending[section].pop(key)
                elif section in ("accounts", "actions", *DIRECT_SECTIONS):
                    continue  # Deleted or renamed mapping
        file.write("\n" * blank_lines + line + "\n")
        blank_lines = 0
    finish_section(section)
    file.write("\n" * blank_lines)
    for section in list(pending):
        file.write(f"\n[{section}]\n")
        finish_section(section)


class Settings:
    """An isolated edit session. Only save() updates the file and the extractor."""

    def __init__(self, path, on_saved):
        self.path = path
        self.on_saved = on_saved
        # Keep the on-disk snapshot for conflict detection even after a restore.
        self.original = path.read_bytes() if path.exists() else None
        try:
            self._load(self.original)
        except (ValueError, ConfigError):
            # Leave Restore available if the user's INI can no longer be parsed.
            self._load(None)
            self.load_failed = True

    def _load(self, source):
        self.load_failed = False
        self.source = source
        self.restored_values = None
        config = self.config = read_ini(source if source is not None else template(self.path))
        for section in ("accounts", "actions", "transfer_accounts", GRANTS):
            if not config.has_section(section):
                config.add_section(section)
        self.accounts = list(config["accounts"].items())
        self.broker_accounts, self.etfs = direct_rows(config)
        self.sun_life = sun_values(config)
        self.mortgage = mortgage_values(config)
        self.cash_suffix = config.get("transfer_accounts", "cash_suffix", fallback="Cash")
        self.reinvest = config.get("transfer_accounts", "reinvest", fallback="Income:Dividends")
        self.interest = config.get("transfer_accounts", "interest", fallback=DEFAULT_INTEREST)
        self.grant_account = config.get(GRANTS, "RESP", fallback="Income:Education Grant")
        self.grant_accounts = grant_accounts(config)
        self.fund_grants = config.getboolean(GRANTS, "fund_grants", fallback=True)

        # The parser treats IncomeReinvested and Income Reinvested as one label.
        # Display one row, keeping the original spellings for round-trip edits.
        self.aliases = {}
        for name in config["actions"]:
            self.aliases.setdefault(normalized(name), []).append(name)
        self.actions = [
            (max(names, key=len), config["actions"][names[0]])
            for names in self.aliases.values()
        ]

    def check_unchanged(self):
        current = self.path.read_bytes() if self.path.exists() else None
        if current != self.original:
            raise ValueError("The file changed outside the app. Cancel and reopen Settings to reload it.")

    def backup(self, destination, *, overwrite=False):
        """Copy the saved INI verbatim, independently of any pending edits."""
        if self.original is None or self.load_failed:
            raise ValueError("Save a valid configuration before making a backup.")
        self.check_unchanged()
        if destination.resolve() in (self.path.resolve(), self.path.with_name("config.example.ini").resolve()):
            raise ValueError("Choose a different file from the active configuration or template.")
        if destination.exists() and not overwrite:
            raise FileExistsError(destination)
        write_private(destination, self.original)

    def restore(self, backup):
        """Return a validated draft, leaving both files and the current form intact."""
        candidate = copy(self)
        candidate._load(backup.read_bytes())
        for section, key in (("transfer_accounts", "cash_suffix"),
                             ("transfer_accounts", "reinvest"), (GRANTS, "RESP")):
            if not candidate.config.has_option(section, key):
                raise ValueError(f"The backup is missing {key} in [{section}].")
        for names in candidate.aliases.values():
            if len({candidate.config["actions"][name] for name in names}) > 1:
                raise ValueError("The backup assigns conflicting actions to the same activity.")
        candidate.restored_values = candidate.validated()
        return candidate

    def validated(self):
        numbers = {}
        for index, (number, account) in enumerate(self.accounts):
            number, account = number.strip(), account.strip()
            if not re.fullmatch(r"[0-9]{6,12}", number):
                raise InvalidSetting("number", "Enter an RBC account number with 6 to 12 digits.", index)
            if number in numbers:
                raise InvalidSetting("number", "This RBC account number is already listed.", index)
            check_path(account, "account", "GnuCash parent account", index)
            numbers[number] = account
        sun = {key: value.strip() for key, value in self.sun_life.items()}
        if any(sun.values()):
            check_sun(sun, require_accounts=False)
        elif not numbers and not self.broker_accounts:
            raise InvalidSetting("number", "Add at least one RBC account.")

        actions = {}
        labels = set()
        for index, (name, action) in enumerate(self.actions):
            name = name.strip()
            key = normalized(name)
            if not key or name.endswith("-") or re.search(r"[=:\[\]\r\n]|^[#;]", name):
                raise InvalidSetting("label", "Enter a valid statement activity label.", index)
            if key in labels:
                raise InvalidSetting("label", "This activity already has a mapping. Spaces and hyphens are ignored.", index)
            labels.add(key)
            if not action or action not in (*ACTIONS, *self.config["actions"].values()):
                raise InvalidSetting("action", "Choose a GnuCash action.", index)
            if self.fund_grants and key in ("grant", "pgqc") and action != "Buy":
                raise InvalidSetting("action", "Use Buy for grants when the extra cash deposit is enabled.", index)
            aliases = self.aliases.get(key, [])
            for spelling in aliases if name in aliases else [name]:
                actions[spelling] = action
        if not actions:
            raise InvalidSetting("label", "Add at least one activity mapping.")

        cash = self.cash_suffix.strip()
        if not cash or ":" in cash or "\n" in cash or "\r" in cash:
            raise InvalidSetting("cash_suffix", "Enter a single cash subaccount name without a colon.")
        if cash == "SavingsDeposit" or re.fullmatch(r"RBF\d+", cash):
            raise InvalidSetting("cash_suffix", "Choose a cash account distinct from your funds and savings deposit.")
        check_path(self.reinvest.strip(), "reinvest", "reinvestment account")
        check_path(self.interest.strip(), "interest", "interest income account")
        if self.fund_grants:
            check_path(self.grant_account.strip(), "grant_account", "RESP grant account")
            for index, label in enumerate(GRANT_LABELS):
                override = self.grant_accounts[label].strip()
                if override:
                    check_path(override, "grant_accounts", f"{label} account", index)
                    if any(override == f"{parent}:{cash}" for parent in numbers.values()):
                        raise InvalidSetting("grant_accounts", "Income and cash accounts must differ.", index)
        for parent in numbers.values():
            if self.interest.strip() in (f"{parent}:SavingsDeposit", f"{parent}:{cash}"):
                raise InvalidSetting("interest", "Choose an interest income account separate from savings and cash.")
            if self.reinvest.strip() == f"{parent}:SavingsDeposit":
                raise InvalidSetting("reinvest", "The reinvestment account cannot be the savings deposit itself.")
            if self.fund_grants and self.grant_account.strip() == f"{parent}:{cash}":
                raise InvalidSetting("grant_account", "The grant income account cannot be the receiving cash account.")

        config = deepcopy(self.config)
        mortgage = {key: value.strip() for key, value in self.mortgage.items()}
        check_mortgage(mortgage)
        if mortgage != MORTGAGE_DEFAULTS or "mortgage" in config:
            if "mortgage" not in config:
                config.add_section("mortgage")
            config["mortgage"].update(mortgage)
        if any(sun.values()) or "sun_life" in config:
            if "sun_life" not in config:
                config.add_section("sun_life")
            config["sun_life"].update(sun)
        mappings = direct_mappings(self.broker_accounts, self.etfs, cash)
        for section, values in zip(DIRECT_SECTIONS, mappings):
            if values or section in config:
                config[section] = values
        config["accounts"] = numbers
        config["actions"] = actions
        config["transfer_accounts"]["cash_suffix"] = cash
        config["transfer_accounts"]["reinvest"] = self.reinvest.strip()
        config["transfer_accounts"]["interest"] = self.interest.strip()
        config[GRANTS]["RESP"] = self.grant_account.strip()
        for label in GRANT_LABELS:
            override = self.grant_accounts[label].strip()
            if override or label in config[GRANTS]:
                config[GRANTS][label] = override
        config[GRANTS]["fund_grants"] = "yes" if self.fund_grants else "no"
        return config

    def save(self):
        if self.load_failed:
            raise ValueError("Restore a valid backup before saving.")
        config = self.validated()
        if config == self.restored_values:
            # Unedited backups keep their exact bytes, even before fund_grants was added.
            data, parsed = self.source, self.config
        else:
            output = StringIO()
            write_settings(output, config, self.source)
            data = output.getvalue().encode("utf-8")
            parsed = read_ini(data)
            if parsed != config:
                raise ValueError("The settings cannot be represented in the configuration file.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.check_unchanged()
        write_private(self.path, data)
        self.original = self.source = data
        self.config = parsed
        self.restored_values = None
        self.on_saved(parsed)
