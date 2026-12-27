# Instructions for agents working on Statement Extractor

These instructions apply throughout this project, including one-off scripts, tests,
desktop automation and any work delegated to another agent.

## Protect the original GnuCash book

**Never change the user's original GnuCash book. Ask the user for explicit
approval before every read of the original, including making a copy.**

The known original is `~/Documents/HomeFinance/main.gnucash`. Treat any other
live book, its backups, logs and lock files as protected too. A renamed file,
alternate path or link does not remove this protection.

1. Start with the user's description, this repository, exported account trees,
   statements, CSVs, fictional fixtures or an existing independent project copy.
   Most work needs no access to the original.
2. If a fresh copy is necessary, **ask the user and wait for a clear yes**.
   Identify the source, purpose and proposed project-local destination.
   A task request, previous approval or standing filesystem permission
   cannot substitute for this approval. If approval is absent or declined, leave the
   original alone and continue with available local materials.
3. Each approval permits **one read to create one independent local copy**.
   Ask again for every subsequent read, retry or refresh, even in the same task.
   This includes opening, previewing, parsing, querying, hashing, comparing or
   copying the original. Do not probe its existence, metadata or lock status
   before asking. Avoid broad searches that could touch protected files.
4. Put the copy in a real, Git-ignored directory inside this project, preferably
   `migration/<task>/`. Use a fresh filename and owner-only permissions. Never
   use a symlink, hard link, external temporary directory or synced destination.
   Check the destination stays inside the project and cannot point back to
   the original. If provenance is uncertain, treat the file as protected.
5. Perform all inspection, validation and requested experiments on the local
   copy. Verify the copy locally. Do not reread the original to verify it.
   State which snapshot was used and flag any uncertainty about its age.

An appropriate request is “May I read your original GnuCash book once to
create a private copy in `migration/<task>/` for this reconciliation?”

**Approval to read never allows writing.** Never open the original in GnuCash,
run an import against it, save, replace, rename, delete, repair, restore or
change its permissions. Never create or remove locks, logs or backups beside
it. Never copy a modified book back. These rules also apply to indirect access
through libraries, shell commands, helpers and background processes.

The user manages the live book and performs imports. Deliver account or
transaction CSVs and review notes. Use a project-local book copy only when
needed. Do not automate GnuCash's UI unless the user explicitly asks for a
test on a copy. Never infer permission to access the original from that request.

## How the household accounts work

GnuCash is the household ledger. The app prepares local import files. It has
no live-book connection or persistent import history. The proposed read-only
book integration (phase 4) is deferred. Keep it out of the app unless the
user explicitly revisits that decision.

### Monthly funding and later investment activity

1. The user downloads RBC chequing transactions monthly and imports them into
   GnuCash. A contribution moves money from `Assets:Current Assets:RBC Checking`
   to the relevant investment portfolio's `:Cash` account. This is an asset
   transfer. It creates neither an expense nor investment income.
2. Investment statements arrive quarterly. The user usually processes the PDFs
   once or twice a year. RBC Direct Investing activity comes separately as CSV.
3. The later import spends that portfolio's cash to acquire units in a fund
   or ETF. Preserve the original chequing transfer. **Never create a second
   contribution for the same money.** A withdrawal or sale returning proceeds
   to brokerage cash is distinct from a transfer back to chequing.

For example, after a $200 transfer the portfolio holds $200 cash. Buying eight
units at $25 reduces that cash by $200 and adds eight units. Chequing is
unchanged by the purchase. Any uninvested balance stays in the portfolio.
Market prices and changes in market value are separate from cash movements.

### RBC mutual fund and savings PDFs

- Use `[accounts]` in the private INI to resolve the RBC account number to
  its full GnuCash parent under `Assets:Investments`. The user has separate
  RRSP, TFSA and family RESP portfolios. Keep each portfolio's cash, fund
  codes such as `RBF460`, and `SavingsDeposit` under the correct parent.
- Purchases draw from `:Cash`. Withdrawals return money there. Preserve the
  signs of both legs of a switch. A numbered contribution, an internal
  contribution or a transfer in does not by itself generate grant income.
- Reinvested fund income normally goes from `Income:Dividends` directly into
  new fund units. Savings deposit interest uses
  `Income:Interest Income:Savings Interest` and increases `SavingsDeposit`.
  Savings deposits carry dollars without units or a unit price.
- A return-of-capital disclosure goes to review and stays out of the import
  CSV. It may refer to a past distribution. For a reclassification, check
  the prior income and book cost before proposing an adjustment. Do not
  invent a new payment or change the unit count.
- Reconcile opening, running and closing units for funds and signed cash
  balances for deposits. Check derived transfer amounts against the statement.
  A transfer's market value can differ from its carried book cost. A passing
  PDF check says nothing about which transactions the user already imported.

### Family RESP grants

The family RESP uses one portfolio with separate grant income by beneficiary
and program. Preserve the historical INI section spelling `[governement_grants]`.
The current mapping convention is shown below. Resolve exact beneficiary names
and account paths from the private INI each time.

| RBC activity | Program | Beneficiary | Income account under `Income:Education Grant` |
| --- | --- | --- | --- |
| `Grant - 01` | Federal | 01 | `Federal <beneficiary 01>` |
| `Grant - 02` | Federal | 02 | `Federal <beneficiary 02>` |
| `PGQC - 01` | Quebec | 01 | `Quebec <beneficiary 01>` |
| `PGQC - 02` | Quebec | 02 | `Quebec <beneficiary 02>` |

With `fund_grants = yes`, record the grant income into RESP cash and the purchase
from RESP cash into fund units. Keep both rows together during deduplication.
With funding disabled, omit the income deposit. Blank overrides and unnumbered
grants use the configured `RESP` fallback. Earlier imports may have used the
generic `Income:Education Grant`. Reclassifying an existing income split must
never recreate the deposit or purchase.

### RBC Direct Investing activity CSVs

Use the account in the export header and verify each row against it. The
private `[direct_investing]` and `[direct_income]` sections use the same account
number as their key. Preserve the user's actual spelling `Brocker`. The paths
below are relative to `Assets:Investments` and `Income:Investments` respectively.

| Portfolio | Asset parent | Distribution income | Current ETF accounts |
| --- | --- | --- | --- |
| TFSA | `Brocker TFSA:<name>` | `TFSA <name>:ETF Distributions` | `ETFs:XDV` |
| RRSP | `Brocker RRSP:RBC RRSP` | `RRSP RBC:ETF Distributions` | `ETFs:XDV`, `ETFs:XIC` |

- Each portfolio has its own CAD `Cash` bank account. ETF groups are asset
  placeholders. Each holding has a Stock account mapped by `[direct_etfs]`.
  Define XDV and XIC once each in the TSX namespace. The two XDV accounts
  share a security definition and keep independent units and costs.
- Exclude recognized `CON - CONTRIBUTION` deposits from the transaction CSV.
  Include them in the activity totals and show them under **Excluded** for
  manual matching by portfolio, amount and activity or settlement date.
  The dates can differ. The app cannot confirm a chequing entry exists.
- A `Buy` adds units on the trade date and reduces that portfolio's cash.
  Preserve the settlement date separately. Check the actual cost against
  units times price and flag unexplained differences.
- A `Distribution` pays cash from the mapped ETF income account. Use RBC's
  actual `Value`. Multiplication by the rounded distribution rate can be wrong.
  The activity export alone does not establish the tax breakdown.
- A negative `Dividends` row with `REI -`, `REINV@C$` and positive units is
  a reinvestment purchase. Match the same account, date and ETF distribution.
  Count income once. For example, a $60 distribution followed by a $45
  purchase of one unit leaves $15 in cash and increases holdings by one unit.
- In the multi-split export, keep each portfolio's same-day ETF distribution
  and its reinvestment fills in one transaction. Credit gross income, debit
  the security at actual cost and debit only the remainder to cash. For
  cash-only payouts include a zero-quantity, zero-value ETF split. Advanced
  Portfolio needs this link to recognize the income. Do not count a
  reinvestment as new money or put a distribution rate in the price field.
- Portfolio changes include excluded contributions. Treat them as closing
  balances only with complete history and zero opening balances. Validate
  against statements or a user-provided snapshot when available.
- Current support covers CAD ETFs. Flag unsupported sales, ordinary dividend
  formats, fees, bonds, foreign currency and unknown symbols for review.
  Do not guess accounting entries or treat all sale proceeds as income.

### Sun Life group RRSP

- The desktop source picker has two choices, **RBC** and **Sun Life**.
  RBC selects the statement or Direct Investing parser by input type.
  Sun Life defaults to **Website activity**. **Statement reconciliation**
  accepts plan PDFs and optional website CSVs. Keep pay slips and separate
  deposits-only or purchases-only exports outside the app.
- Resolve the fund name and all account paths from the private `[sun_life]`
  section. Use plan prices and five-decimal units. Never substitute a
  public ticker's prices or estimate units from contribution amounts.
- The household records net salary in chequing. Each website contribution
  funds RRSP cash from its own member or employer salary income account
  and buys fund units from that cash for the same CAD value. Use the
  posting date for both transactions. Keep both rows together when
  filtering, holding or deduplicating. Count the CAD amount once.
  Skip contributions already funded in GnuCash.
- Accept the original multiline website copy and the cleaned CSV. Check
  rolling dates, units, prices and overlaps. Keep multiple legitimate
  same-day contributions. Hold single-contributor dates until verified
  and never combine conflicting versions. The website cannot establish
  the exact pay date or identify the voluntary portion of member pay.
- Statement reconciliation creates no transactions. Use year-to-date
  totals once, difference successive statements within the year and
  check units against a verified opening. Voluntary contributions are
  included in the plan's member figure. Compare website purchases by
  contributor, never turning investment gains or closing prices into
  purchases. Preserve closing prices for the single-security GnuCash
  price importer (Date, Amount). A discrepancy retained for review
  must still block the transaction file.

### RBC mortgage

- Select **RBC → Mortgage**. Keep this workflow separate from investment
  imports. Read the three paths from the private `[mortgage]` section.
  Preserve the spelling of the existing withdrawal expense in that file.
- Chequing already records each regular or extra withdrawal. An allocation
  credits that expense and debits the mortgage liability and interest expense.
  An extra debits only the loan. Never post another bank movement or apply
  principal to a separate credit line. Opening equity is a one-time setup.
- Use actual recorded debits only. Validate annual and disclosure balances
  and label estimated splits. Keep forecasts out of all transaction exports.
  Hold provisional payments by default. Stop the whole export on conflicts.
  Keep the starting date explicit because prior imports are unknown.

## Development and verification

- `src/extract_rbc_activity.py` handles PDF extraction, batch processing and
  the CLI. `src/direct_investing.py` handles brokerage CSVs. `src/sun_life.py`
  handles Sun Life transactions. Keep each transaction source and input type
  in a separate batch. `src/sun_statements.py` handles statement comparisons.
  `src/mortgage.py` combines mortgage PDFs and chequing CSVs for allocations.
  The GTK interface is in `src/desktop.py`.
  Settings live in `src/configuration.py` and `src/settings_page.py`.
- Use one 11-column `NActivityMulti` preset for all transaction sources.
  The desktop defaults to multi-split. The CLI enables it with `--multi-split`.
  In `src/gnucash_export.py` keep splits adjacent with a unique transaction
  ID per group and signed CAD values totalling zero. Group IDs are file-local.
  Preserve descriptions, retaining any combined reinvestment description
  in Notes. Each holding's Amount is signed units and each cash Amount is
  signed CAD. Prices and review files remain separate.
- Preserve the older 12-column `NActivityParser` format for single-line
  investment exports. Mortgage adjustments always require multi-split.
  Export `Transfer Account` at position 8
  even though the original PDF preview uses `Trancfer Account` internally.
  The last four fields are Notes, Memo, Transfer Memo and Transaction
  Commodity. `Amount` holds signed units or signed CAD for cash-only entries.
  `Value` holds CAD. See `README.md` for the full mappings.
- Use `Decimal` and the source precision. Validate whole files before emitting
  rows. Report failures explicitly. Deduplicate overlapping inputs within a
  batch while preserving legitimate repeated fills. There is no cross-run
  duplicate detection. Check date ranges before suggesting an import.
- Keep private settings, backups, account trees, statements, transaction data,
  book copies and logs local and out of Git. Never upload them or paste
  account numbers into documentation or tests. Keep `config/config.example.ini`
  generic. Use fictional fixtures and temporary settings in tests.
- Run `.venv/bin/python -B -m unittest -v` for code changes. GTK tests need
  a display and may skip in headless sessions. Routine verification requires
  no access to any GnuCash book. Distinguish parser checks, CSV validation
  and an actual import when reporting results.
