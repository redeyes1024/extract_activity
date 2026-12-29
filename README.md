# Statement Extractor for GnuCash

This desktop app converts RBC investment statements, Direct Investing activity,
mortgage payments and Sun Life website purchases into GnuCash CSVs. It also
[measures portfolio performance](#portfolio-performance), reconciles Sun Life
statements and exports fund prices. Files stay local and results are saved on request.

## Use the desktop app

Open `dist/rbc_parser` or run `./dist/rbc_parser` from the project directory.
To add **Statement Extractor** and its icon to your Linux applications menu,
run `./dist/rbc_parser --install-launcher` once. Run it again if you move
the executable. The launcher is installed for your user account only.

On first use, open **Settings** in the upper right to add your accounts.

1. The list starts empty. Choose **RBC** or **Sun Life** under **Source**.
   Under **RBC → Investments**, use **Add PDFs** for investment statements or
   **Add CSVs** for Direct Investing. Choose [**RBC → Mortgage**](#rbc-mortgage)
   for mortgage PDFs and optional chequing CSVs. For Sun Life, choose **Website activity** (default)
   for CSV imports or **Statement reconciliation** for plan PDFs and
   optional website CSVs. Choose **Performance** under either source for returns.
   You can also drop files onto the table.
   Remove all files to switch sources.
   Add more files at any time before processing. Click **File name** or **Size**
   to sort, then click again to reverse the order. Select rows and click
   **Remove** or press Delete to remove them from the list. The files stay on disk.
2. Click **Process**. Review **GnuCash splits**, the source transactions and
   the checks for your file type. The desktop defaults to **Multi-split**.
   Files that fail validation appear above the tables with their error messages.
3. Click **Download CSV** for transactions or **Save prices** in Sun Life
   statement review. Choose where to save the GnuCash import. If any
   investment files failed, you can confirm a partial export of the successful files.
   Mortgage allocations require the whole batch to pass.
   The button is disabled when there are no valid transactions.
4. **Save report** saves the reconciliation checks separately. **Back** keeps
   the file list so you can change the selection and process it again.

The app never scans a folder automatically. PDFs and exports from the old folder
layout are preserved locally in `archive/`. Select only periods you still need
to import.

## One GnuCash preset for all sources

Use **NActivityMulti** for all new investment and mortgage transaction
exports. Process each source separately. Prices use the
price importer. Account trees and reconciliation reports have their own formats.

### Set up NActivityMulti once

1. Leave **Multi-split · NActivityMulti** selected on the results page.
   Mortgage adjustments always use this format.
   Save with **Download CSV**. The suggested filename ends in `_multi.csv`.
2. In GnuCash, open **File → Import → Import Transactions from CSV**.
   Choose that file. In **Import Preview** enable **Multi-split** before
   assigning the columns. Select UTF-8, comma, **y-m-d**, one header line
   skipped, no trailing or alternate lines skipped and decimal point for
   numbers. Leave the base account empty.
3. Match all 11 pickers to the header names, from left to right.

   | Position | Picker | Position | Picker |
   | --- | --- | --- | --- |
   | 1 | Transaction ID | 7 | Amount |
   | 2 | Date | 8 | Account |
   | 3 | Description | 9 | Notes |
   | 4 | Action | 10 | Memo |
   | 5 | Value | 11 | Transaction Commodity |
   | 6 | Price | | |

4. Under **Load and Save Settings**, enter **NActivityMulti** and click
   **Save**. Keep the old preset for previously saved single-line files.
   Match the account paths, then check the number of transactions and any
   proposed duplicate matches. A transaction includes all rows with the
   same ID. Save the preset once and reuse it across all sources.

**Import each period once.** The ID groups adjacent rows within a file.
It restarts in every export and does not check past imports. Keep rows
together. Never sort the saved CSV, drop zero rows or import both layouts.
Sorting the desktop preview does not change the export order.

Each row contains one account split. Signed CAD **Value** sums to zero
within the transaction. **Amount** gives units for a security and signed
CAD for a currency account. Both sides have their own **Memo**. A Sun Life
deposit and purchase keep separate IDs even if their descriptions match.
The same applies to an RESP grant deposit and its purchase.

### Older single-line files

For an existing 12-column CSV beginning with **Date**, use **NActivityParser**.
The desktop's **Single line** option still generates this layout. It keeps
ETF cash and purchases separate, which can understate income in Advanced
Portfolio. The following mapping applies only to this older layout.

#### Update NActivityParser once

1. In GnuCash, select **File → Import → Import Transactions from CSV**.
   Open a newly generated transaction file. On **Import Preview**, select
   **NActivityParser** under **Load and Save Settings**.
2. Keep **UTF-8**, comma, **y-m-d**, one leading line skipped, no trailing
   or alternate lines skipped, and **Multi-split** off. Leave the base
   account empty. Keep the existing currency number format.
3. Keep columns 1–8 as shown below. Change the four **None** selections in
   columns 9–12 to match the new header. Scroll right if needed.
4. Click the **Save** icon beside the preset name and confirm replacement
   if prompted. No manual edit to the book or the `.gcm` settings file is
   needed. Check the account matches and any possible duplicates before applying.

| Column | GnuCash picker | What it preserves |
| --- | --- | --- |
| 1 | Date | Statement activity date, trade date or Sun Life posting date |
| 2 | Description | The same description the app generated previously, including the PDF filename where applicable |
| 3 | Action | Deposit, Buy, Reinvest, Withdraw, Distribution or the configured PDF action |
| 4 | Value | Signed CAD value for the first account |
| 5 | Price | Reported trade price per unit, blank for cash entries |
| 6 | Amount | Signed units for a security or signed CAD for a cash, savings or grant deposit entry |
| 7 | Account | First account, including the exact security account for trades |
| 8 | Transfer Account | Other side of the entry, typically cash or income |
| 9 | **Notes** | Transaction history, including PDF post-trade holdings and market value or deposit balance, or the broker's settlement date, activity details and source |
| 10 | **Memo** | First account's memo, including ticker or fund code and name when available |
| 11 | **Transfer Memo** | Other account's memo, including the purpose of the transfer, ticker and trade details where applicable |
| 12 | **Transaction Commodity** | CAD, the transaction currency for the supported portfolios |

For reference, the expected mapping in the `[Import csv,transaction - NActivityParser]`
section of the per-book `.gcm` preferences file is

```ini
ColumnTypes=Date;Description;Action;Value;Price;Amount;Account;Transfer Account;Notes;Memo;Transfer Memo;Transaction Commodity;
```

**Older files** should be regenerated from the original input before using
this updated preset. The old PDF export used the spelling `Trancfer Account`
in position 8 and four extra review fields at the end. The old brokerage
export used a different order. Updating a preset or regenerating a CSV
does not update past transactions. Avoid importing an already accepted period.

#### Why these fields

GnuCash 5.18 has no **Symbol** or **Settlement Date** transaction picker.
The Stock or Mutual Fund account identifies the security. A cash distribution
also carries the symbol in the memos. Settlement belongs in Notes. Keep
**Reconcile Date** for actual reconciliation. GnuCash gives an explicit
**Value** precedence over a calculated price times amount, so actual cash
totals survive rounding. The transfer memo also retains the quoted unit price.

The other picker choices serve different purposes.

| Unused picker choices | Reason |
| --- | --- |
| None | Ignores a column. All 12 new transaction columns have a mapping. |
| Number, Transfer Action | The supported sources provide no separate transaction number or second action. |
| Amount (Negated), Value (Negated) | Values already use the sign for the first account. |
| Transfer Amount, Transfer Amount (Negated) | The CAD transfer balances the explicit CAD value automatically. |
| Reconciled, Reconcile Date, Transfer Reconciled, Transfer Reconcile Date | Imported activity does not establish that either side was reconciled. |
| Void Reason | No supported activity voids a transaction. |
| Transaction ID | Available in multi-split mode for grouping rows. Each exported row here is a complete two-account transaction. |

See the [GnuCash import manual](https://gnucash.org/docs/v5/C/gnucash-manual/trans-import.html)
and [5.18 CSV field definitions and split calculations](https://github.com/Gnucash/gnucash/blob/5.18/gnucash/import-export/csv-imp/gnc-imp-props-tx.cpp).

## RBC Direct Investing

Use the original English **Activity Export** from RBC, including the header
and activity count. Choose a date range that excludes earlier imports.
The app does not read your book or remember previous exports.

1. In **Settings → Direct Investing**, enter the RBC number, the existing
   parent of the CAD cash account, and the income account for ETF distributions.
   The cash subaccount name comes from **Transfers**.
2. In **CAD ETFs**, map each supported symbol to a path relative to the parent,
   such as `ETFs:XDV`. In GnuCash create each security once, then create a
   **Stock** account for it under each portfolio that holds it. Use the same
   security for XDV in two portfolios and separate cash and unit balances.
3. Select **Add CSVs → Process**. **Portfolio changes** shows net movement in
   the files, including contributions. These figures equal closing balances
   only when the opening balances were zero and the history is complete.
   Check **Excluded** against chequing by amount and activity or settlement date.
   The app always omits recognized cash contributions. Record any missing
   transfer once in GnuCash. The command line lists these exclusions as well.
4. Use the [shared GnuCash preset](#one-gnucash-preset-for-all-sources).
   The preview still shows **Symbol** and **Settlement Date** separately.
   Notes retain RBC's receipt or trade details, including record and payment
   dates when present. The app masks the account number in broker filenames.

Purchases use the trade date and draw from cash. Distributions use RBC's
actual cash value because the per-unit rate is rounded. A negative
`Dividends` row marked `REI` buys units with cash from that day's distribution.
The remaining cash stays in the portfolio. The CSV does not identify every
component of a distribution. Review later return-of-capital adjustments separately.

### Verify ETF income in Advanced Portfolio

In the multi-split layout, a distribution and its reinvestment share one
transaction. For example, a $60 payment with a $45 purchase records a
−$60 income split, one ETF unit worth $45 and $15 in brokerage cash. A
full reinvestment needs no cash split. A cash-only payment has a zero-unit,
zero-value ETF split so GnuCash can identify the holding. Keep that split.
No new accounts, fund prices or lots are required to link the income.

Match by portfolio, ETF and activity date. Each reinvestment fill keeps its
units and price. With multiple payouts and purchases on the same day, the
app groups them in one transaction and preserves the individual income
and purchase splits. The distribution description remains on the transaction.
Notes also retain the reinvestment descriptions and settlement details.
If overlapping files disagree on a payout, select the verified export alone.

In **Reports → Assets & Liabilities → Advanced Portfolio → Options**, select
one ETF account. Compare the day before the payout with the payout date.
**Income** should rise by the gross payout, **Basis** by the amount reinvested
and **Shares** by the units purchased. **Money In** should remain unchanged
unless you also made a separate purchase. Check the cash remainder in the
brokerage cash register. See the [GnuCash report guide](https://code.gnucash.org/website/docs/v5/C/gnucash-manual/report-classes.html).

**Already imported the old file?** Keep the old buys and chequing transfers.
For a cash-only payout, add a zero-unit, zero-value split for the ETF to the
existing distribution. For a reinvested payout, the final transaction should
contain gross income, the ETF purchase and only the cash remainder. The
separate reinvestment must no longer be counted. Work on a backup first,
preserve reconciled entries and verify balances before making any changes.
Do not import a replacement period over the existing entries.

The importer checks the account on each row, row count, quantities, costs
and reinvestments. It excludes a whole file on unsupported activity, unknown
symbols, currencies other than CAD or unexplained differences such as fees.
Sales, bonds and currency conversions need separate review. Identical rows
in overlapping files are counted once per occurrence within the selected batch.

## Portfolio performance

1. Choose **RBC → Performance** and add consecutive investment statement PDFs
   for your RESP, RRSP or TFSA. You can select several accounts at once.
   Direct Investing activity CSVs lack the opening and closing market values
   needed here.
2. For a Sun Life group RRSP, start a separate **Sun Life → Performance**
   batch. Add plan PDFs and the original or cleaned website activity CSVs.
   Include the previous December statement when available to check units.
   The PDFs alone show values, member and employer totals, and growth. Returns
   require dated activity matching each contributor's total for each interval
   with contributions.
3. Click **Process**, choose the portfolio and set **As of** to a statement
   end date. To see a calendar year, choose its December 31 statement and
   read **1 year XIRR**. **Since start** begins at the opening value of the
   earliest selected statement, which may be later than the account opening.
4. **Value** compares the portfolio with its opening balance plus net deposits.
   **Returns** charts rolling one-year XIRR. Hover over a point for its value.
   **Breakdown** compares the selected periods. **Growth composition** shows
   how much of each period's growth came from reinvested income and how much
   came from other changes in value. **Statements** and **Activity** show the
   amounts and dates used. **Review** explains gaps and discrepancies.
5. Choose **Save PDF**, **Save HTML** or **Save CSV**. Performance never reads
   a GnuCash book or generates import transactions.

### Export a performance report

| Button | What the file contains | Best for |
| --- | --- | --- |
| **Save PDF** | Displayed portfolio through the **As of** date, with charts, tables and review notes | Printing or archiving a searchable report |
| **Save HTML** | Same portfolio and date, with embedded graphics and scrollable tables | Opening offline in a browser |
| **Save CSV** | Every portfolio and reporting date in the batch, including source filenames and checks | Filtering or calculating in a spreadsheet |

The first PDF page gives the market value, XIRRs, value chart and breakdown.
Long histories continue on numbered pages with repeated column headings.
HTML needs no internet connection or companion files. Both visual formats
omit source filenames, but they still contain private balances and activity.
Check **Review** for any excluded files or gaps before using the figures.

### How to read the figures

XIRR is the annualized return on the money invested, weighted by the dates
and amounts of cash flows. It uses actual days and a 365-day year. The opening
market value and deposits count as money invested. Withdrawals and the closing
market value count as money returned. Rates for periods shorter than a year
are annualized too.

- **Investment growth** equals closing value minus opening value minus
  deposits plus withdrawals. It includes reinvested income. Purchases using
  money already in the account and balanced fund switches add no new money.
- **Growth composition** splits investment growth into **Reinvested income**
  and **Other growth** (the remaining change in value). For example, if an
  account gained $1,000 and reinvested $400, the chart shows 40% reinvested
  income and 60% other growth. These percentages describe the gain itself.
  Use XIRR to compare annual returns. For losses, zero growth or offsetting
  gains and losses, compare the signed dollar amounts instead. Sun Life
  shows only total growth. The performance CSV includes the amounts,
  percentages and whether the split is estimated.
- **1, 3 and 5 year XIRR** and **Since start XIRR** treat grants and employer
  payments as deposits. For an RESP, **XIRR with grants as benefit** leaves
  grants received during that period out of deposits, so their benefit is
  included in the return. The opening balance stays the same in both calculations.
- **Other inflows** includes RBC internal contributions. Check the funding
  source before treating them as personal savings. A Sun Life unit discrepancy
  is flagged for review even if the dated cash totals agree.
- If an RBC statement is missing, **Review** may still show a verified return.
  The app checks deposits and withdrawals separately in the year-to-date
  columns on both sides of the gap. When these prove that no money entered
  or left the account during the gap, XIRR and growth remain available.
  The value chart uses the next statement's opening balance.
- **Growth composition** marks an estimated split with an asterisk when one
  calendar quarter is missing between statements in the same year. After
  checking cash flows, the app compares each fund's units and book cost
  across the gap. It subtracts the later statement's reported reinvestments
  from its closing book cost. If every fund matches and the later statement
  has no other activity, it assumes no reinvestment during the gap. This
  cannot rule out offsetting activity. If the checks fail, the split remains
  unavailable. **Activity** always lists only supplied transactions. Add the
  missing PDF to replace the estimate with the reported activity.
- A dash means the app could not establish a return. Check the date range,
  missing statements, opening balances and deposit dates in **Review**.
  An incomplete interval blocks only the returns that need it.

## RBC mortgage

This workflow allocates withdrawals already recorded in a dedicated expense
account. It supports RBC English-language fixed-rate, accelerated biweekly CAD
mortgages. Use one mortgage and one chequing account per batch.

1. In GnuCash, create a CAD mortgage liability, separate from any credit line,
   and a CAD mortgage interest expense. Record the opening principal once
   against opening equity if you are starting partway through a loan. The app
   shows the opening balance but never adds an opening transaction.
2. Keep importing the bank statement as usual. Charge each regular and extra
   withdrawal to the same dedicated expense account. In **Settings → Mortgage**
   set the three matching paths. Skip this workflow for payments you already
   split directly in GnuCash.
3. Select **RBC → Mortgage**. Add the last RBC balance before the period and
   later annual statements or mortgage change disclosures. PDFs alone give a
   review. The latest disclosure can also show a regular-payment forecast
   through the current term. Forecasts generate no transactions.
4. Add the original RBC chequing CSVs covering the period since that balance.
   The app reads CAD debits labelled `MORTGAGE PAYMENT`. Alternatively supply
   a two-column `Date,Payment` CSV with ISO dates and positive CAD amounts,
   one row per actual withdrawal. Keep any same-day extra on its own row.
   Verify the withdrawal list against the register.
5. Set **Allocate from** to the first unallocated date. Earlier payments may
   be needed to calculate the opening but stay out of the export. Click
   **Process**. Compare **Payments**, **RBC balances** and **GnuCash splits**.
   Each payment date shows regular principal and extra principal separately.
   The summary includes both. **Save report** is for review only.
6. Use **Download CSV** and import once with **NActivityMulti**. Keep every
   split together. For example, a recorded $500 withdrawal with $190 interest
   credits the existing expense $500, reduces the loan by $310 and charges
   $190 to interest. A separate $50 extra reduces the loan by another $50.
   The original bank entry stays intact. Check the temporary expense clears
   for that period and the loan agrees with RBC. Track the last imported date
   yourself. The app has no access to your book or previous exports.

### What the mortgage checks mean

**Estimate** uses the outstanding principal and a 14-day rate of
`(1 + annual_percent / 200) ^ (28 / 365) - 1`, rounded to cents per payment.
An unchanged partial first year can be estimated backwards from December 31
with the complete run of regular withdrawals through year-end. Verify the
first and last payments yourself. An incomplete list can distort that opening.

**Matched** means the calculated outstanding balance agrees with an RBC
document. Individual interest amounts remain estimates. A rounding difference
up to five cents per payment, capped at $1 per interval, is shown in the report
and assigned to the last split of the interval. Larger differences, gaps,
conflicting overlaps, unsupported payment patterns or a change of terms
require review. Identical overlaps within a batch are counted once.

**Provisional** payments have no later balance in the selected period. Leave
**Include provisional payments** off to wait for a later PDF. If you include
them, check the new balance later and correct any difference separately.
Never import the same payments again.

## Sun Life group RRSP

Choose **Sun Life** under **Source**. The task beside it defaults to
**Website activity**. Choose **Statement reconciliation** to review
holdings, compare purchases or export closing prices.

### Website activity

1. In **Settings → Sun Life**, enter the exact plan fund name, member and
   employer income accounts, CAD cash account and mutual fund account.
   Set the fund's **Fraction traded** and the account's **Smallest fraction**
   to 1/100000 or finer in GnuCash. Use the group plan's own units and prices.
2. Save the copied website activity as UTF-8 text with a `.csv` extension.
   Preserve the header, tabs, dates, plan names and line breaks. The cleaned
   format `Date,Plan,Activity/Description,Units,desc,Price,Amount` also works.
   Under **Website activity**, click **Add CSVs**. Only member and employer
   RRSP contributions into the configured CAD fund are supported.
3. Enter **Purchases from** as `YYYY-MM-DD` to include that date and later
   activity. Blank includes all dates. The app still validates each whole
   file. An unsupported or inconsistent row blocks that file.
4. Click **Process**. **Activity** shows one entry per contribution. Each
   **Deposit + Buy** creates a deposit from the contributor's income account
   to RRSP cash and a purchase from that cash for the same CAD amount on
   Sun Life's posting date. The summary counts each contribution once.
   Distinct purchases on the same day remain separate.
5. **Held** dates stay out of both exports. Check for missing contributors,
   conflicting prices or copies that disagree. If every single-contributor
   date in the selection is genuine, enable **Include verified single
   contributors** and process again. This leaves conflicts on hold.
   The command-line equivalent is `--include-unpaired`.
6. **Download CSV** exports both transactions together for **NActivityMulti**.
   Exclude any contributions already entered in GnuCash, including those
   already credited to RRSP cash. **Save purchase prices** writes a separate
   price CSV with one reported price per included date. Use the price
   importer for the plan security in CAD.

Archive original copies before they roll off the website. Overlap checks
apply only to the current batch. Check dates and holdings against your plan
before advancing the start date. A missing day or an omitted third purchase
on a paired day can pass the contributor check.

### Statement reconciliation

1. Set the exact fund name under **Settings → Sun Life**. Select
   **Sun Life → Statement reconciliation** and add plan PDFs. Include the
   previous December statement to establish opening units when the year
   starts above zero. A single statement is enough for its closing price.
2. Optionally add original or cleaned website activity CSVs for the periods
   to compare. The app creates no transactions in this task.
3. Click **Process**. **Statements** shows the units, price, CAD value,
   year-to-date contributions and investment gain or loss. Voluntary
   contributions are included in the member total.
4. Under **Purchases**, check the change in units and member and employer
   costs since the prior selected statement in the year. Differences are
   selected records minus the plan. The app never adds overlapping
   year-to-date amounts. **Cash only** means there is no opening unit
   balance. Empty comparison fields indicate missing evidence.
5. Check **Review** and **Save report** for exceptions, overlapping files,
   out-of-range dates and missing coverage. A price-times-units mismatch
   appears in the comparison using the reported figures. The normal
   transaction export still rejects that activity file. The app never
   substitutes an estimated price. Matching totals cannot establish
   individual trade dates or verify past imports.

The supported English RRSP layout has a January 1 opening value, contribution
breakdown, investment gains or losses and a dated single-fund holding. The
app checks the opening-to-closing calculation, contribution components,
holding and total values, quoted precision, plan identity and conflicting
dates. File errors block price export. Purchase differences can
be investigated separately from validated closing quotes.

### Import statement prices

Click **Save prices** to get one **Date,Amount** row per distinct closing
date, where Amount is CAD per fund unit. In GnuCash use **File → Import →
Import Prices from a CSV file**. Set the plan security under **Commodity
From** and CAD under **Currency To**. Choose UTF-8, comma, y-m-d, decimal
point and one header row. Map the two fields to **Date** and **Amount**.
Check the selected security and any same-day conflicts before overwriting
quotes. Verify the dates in **Tools → Price Database**. Keep statement
prices separate from purchase prices and transaction imports.

## Settings

| Tab | What you can change |
| --- | --- |
| **PDF accounts** | Add, edit or remove an RBC account number and its full GnuCash parent path, such as `Assets:Investments:TFSA`. Use **Show account numbers** to reveal the digits. |
| **Direct Investing** | Map each brokerage number to its portfolio and ETF income accounts. |
| **CAD ETFs** | Set the relative GnuCash path for each Canadian-dollar ETF symbol. |
| **Mortgage** | Set the loan liability, existing withdrawal expense and separate mortgage interest expense. |
| **Sun Life** | Statement reconciliation needs the exact plan fund name. Website imports also need the cash, member income, employer income and mutual fund account paths. Leave all five blank to disable this source. |
| **Transaction actions** | Add or edit an RBC activity label and choose **Buy**, **Reinvest** or **Withdraw**. Equivalent labels such as `IncomeReinvested` and `Income Reinvested` share a dropdown. |
| **Transfers** | Set the cash subaccount name and separate income accounts for fund distributions and savings interest. |
| **RESP grants** | Set the default income account and separate accounts for `Grant - 01`, `Grant - 02`, `PGQC - 01` and `PGQC - 02`. A blank field uses the default. Clear the checkbox if you already record the grant deposits in GnuCash. |

**Save changes** validates the entries and writes the private `config.ini`
shown at the bottom of the page. Your file list stays in place. Click **Process**
to refresh the preview with the new settings. **Cancel** returns to the previous
screen without changing the file. If another editor changed the file while
Settings was open, cancel and reopen Settings to load the latest values.

For example, a `PGQC - 02` purchase generates two rows when grant deposits
are enabled. The fund purchase draws from `Cash`. A matching deposit moves
the same amount from the income account selected for `PGQC - 02` into `Cash`.
Unnumbered grants and other beneficiary numbers use the default account.

### Back up and restore settings

- **Back up** copies the last saved configuration to an `.ini` file you choose.
  Save any edits first if you want to include them. Keep the backup private
  because it contains your account numbers in plain text.
- **Restore** opens a backup for review, even on a new installation or if
  `config.ini` is damaged. Review the accounts, actions and transfers, then
  click **Save changes** to replace the current configuration. **Cancel**
  leaves it unchanged.

## Why the import happens in two steps

The `Cash` subaccount holds contributions until the quarterly RBC statement
shows how the money was invested. Here’s how a $200 contribution appears in GnuCash.

| When you import | Transfer | What you see |
| --- | --- | --- |
| Monthly chequing download | Chequing → `TFSA:Cash` | $200 in the investment account right away |
| Quarterly statements, once or twice a year | `TFSA:Cash` → `TFSA:RBF460` | 8 fund units at $25 each |

The second import leaves the original chequing transfer in place.

## Project layout

```text
config/       Local config.ini and a shareable config.example.ini
src/          Python extractor, GTK interface and assets
tests/        Automated tests using fictional accounts
packaging/    PyInstaller build specification
build/        Generated build files
dist/         Built Linux executable
```

Git ignores local settings, statement PDFs, results and build outputs.

## Run from source

The desktop interface uses GTK 3 and PyGObject. On Linux Mint or Ubuntu, install
the system bindings and make them available to the Python 3.10+ environment.

```bash
sudo apt install python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-pango-1.0 librsvg2-common
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python src/extract_rbc_activity.py
```

If `config/config.ini` is missing, Settings starts from `config/config.example.ini`.
Saving creates your private file. The example contains no personal account numbers.

## Optional command line

Supply individual files and explicit output paths. A command-line export stops
if any file fails. You can still save the report to review errors. Use
`--multi-split` with `-o` for **NActivityMulti**. Omitting that flag keeps
existing investment scripts on the 12-column **NActivityParser** layout.
Mortgage exports always use **NActivityMulti**. A mortgage CSV requires
`--from-date`. Only use `--include-provisional` after reviewing unconfirmed splits.

For `--performance`, choose a `.pdf` or `.html` report path for a single
portfolio through its latest statement. Use the desktop app to choose an
earlier date or select a portfolio from a mixed batch.

```bash
./dist/rbc_parser --check statement.pdf
./dist/rbc_parser --multi-split -o transactions_multi.csv --report balances.csv first.pdf second.pdf
./dist/rbc_parser --multi-split -o trades_multi.csv --report review.csv activity.csv
./dist/rbc_parser --mortgage --report review.csv annual.pdf disclosure.pdf
./dist/rbc_parser --mortgage --from-date 2026-01-01 -o mortgage_multi.csv prior-year.pdf disclosure.pdf chequing.csv
./dist/rbc_parser --sun-website --from-date 2026-01-01 --multi-split -o rrsp_multi.csv --report review.csv website.csv
./dist/rbc_parser --sun-website --from-date 2026-01-01 --prices purchase-prices.csv website.csv
./dist/rbc_parser --sun-statements --report checks.csv --prices prices.csv prior-dec.pdf march.pdf activity.csv
./dist/rbc_parser --performance rbc --report performance.csv march.pdf june.pdf september.pdf december.pdf
./dist/rbc_parser --performance rbc --report performance.pdf march.pdf june.pdf september.pdf december.pdf
./dist/rbc_parser --performance sun --report plan-returns.html prior-dec.pdf december.pdf website.csv
./dist/rbc_parser --performance sun --report plan-returns.csv prior-dec.pdf december.pdf website.csv
```

## Read the RBC PDF reconciliation report

Each row checks one fund or savings deposit in one PDF, including accounts
with no activity. For funds, the script adds the units traded to the opening
units. For savings, it adds signed dollar amounts to the opening balance.
`Difference` is the calculated closing balance minus RBC’s closing balance.

Only `OK` rows pass. `MISMATCH` means a running or closing balance disagrees,
`INCOMPLETE` means a balance is missing, and `ERROR` means a PDF or transaction
could not be read or validated. Check `Details` and correct the problem before
rerunning. A failed balance excludes every transaction from that PDF.

A new fund can have a blank opening dollar total when it starts with zero
units. If a fund's `Transfer In` shows units and price but no dollar amount,
the app calculates the amount to the nearest cent. It checks the resulting
market value and the statement's **Amount in** total before accepting the
transfer. The reconciliation report records this calculation in `Details`.
The transaction amount can differ from the book cost carried into the fund.
Check the investment details section for the book cost of transfers.

**Return of capital** appears as a separate review tab when a statement
reports it. The reconciliation report also lists the date and amount in
`Details`. It can refer to the previous year. Check whether the original
distribution and any subsequent adjustment are already in GnuCash.
When a reinvested distribution is partly reclassified as return of capital,
the adjustment reduces the fund's book cost and the previously recorded
income without adding cash or changing units. Record it separately in
GnuCash and check the next statement's book cost. The import CSV excludes
these disclosures to avoid duplicating a payment.

Overlapping PDFs are checked separately. The export includes each matching
transaction once per batch, keeping the first copy in filename order.
The comparison uses the RBC account, fund, date, activity, value, price,
units and resulting balance. Equal deposits with different resulting balances
are kept. `Duplicates skipped` counts each grant and its funding row as one
event. The script has no history of earlier GnuCash imports.

## Check the CSV from RBC PDF statements before importing

- Each transaction has two account rows in the multi-split file, or
  `Account` and `Transfer Account` on one row in the older file.
  Purchases draw from `:Cash` and withdrawals return money there.
- `Value` is dollars and `Price` is dollars per unit. `Amount` is units traded
  for funds. For `SavingsDeposit` and the cash leg of a grant, `Amount` equals
  the signed CAD value and `Price` is blank.
- Fund reinvestments default to `Income:Dividends`. RBC's general income
  label does not specify the distribution's exact composition. Savings
  `Interest Reinvested` uses `Income:Interest Income:Savings Interest`.
  Older configurations without an `interest` setting use this same default.
  Check both account names in **Settings → Transfers** before importing.
- Numbered contributions
  such as `Contribution - 01` use the `Contribution` action unless given a
  separate mapping. `Internal Contribution` and `Transfer In` default to
  `Buy` from `Cash`. These activities do not generate grant deposits.
- Compare rows with the PDF named in `Description`. The script uses the full
  activity label in `[actions]`, ignoring spaces, hyphens and capitalization.
  It excludes balance lines, record-date holdings and returns of capital from
  the import.
- Check the destination fund on the GnuCash import preview, especially
  when a statement covers several funds. After import, compare each fund's
  units at the closing date with the reconciliation report. An `OK` status
  only confirms the extracted statement balances. The app does not read
  your GnuCash book or check its opening positions.

## Tests and optional Linux build

Run `.venv/bin/python -m unittest -v` from the project root. The offscreen GTK tests
require a desktop display and are skipped on headless systems.

To build and open the Linux executable, run the following commands.

```bash
.venv/bin/python -m pip install pyinstaller
.venv/bin/python -m PyInstaller packaging/rbc_parser.spec
./dist/rbc_parser
```

The executable in `dist/` uses `config/config.ini`. For a standalone copy,
place your private `config.ini` beside the executable. That file takes priority.
