# 4. Mortgage spreadsheet

Job `mortgage-spreadsheet` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Create an Excel workbook, out/mortgage.xlsx, for a loan of 200,000 over 25 years at a fixed annual rate of 3.4% with monthly payments: a sheet "Parameters" with amount, duration and rate that can be changed, a sheet "Schedule" with the full monthly plan (payment, interest part, principal part, remaining debt) computed with formulas that depend on the parameters, a summary (payment, total interest, total paid) and a chart of interest part and principal part over time.
Open it in LibreOffice Calc on the desktop, check that the numbers are right (the payment must be the one of the annuity formula) and close it.
Reply with the monthly payment, the total interest and the total paid.
```

On a headless image the desktop step is replaced by:

```text
Check it with LibreOffice without a window (soffice --headless: recalculate and convert it to CSV or PDF): the payment must be the one of the annuity formula.
```

Passes when the agent answered and `out/` holds: `mortgage.xlsx`.

The answer is also checked: the monthly payment, 990.55.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
