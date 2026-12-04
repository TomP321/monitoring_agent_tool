# 2. Market analysis in Word

Job `market-report-word` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Write a Word document, out/market_analysis.docx, with a market analysis of four products: mid-range smartphones, wireless earbuds, smartwatches, urban e-bikes.
For each product: market size and growth, trends, main competitors, price range, strengths and weaknesses, opportunities. Add an executive summary at the top, at least one table comparing the four products and at least two charts. Cite the sources with the date of the data; when you cannot verify a figure, say that it is an estimate.
Before you finish check the document: convert it to PDF (out/market_analysis.pdf) and look at its pages.
Reply with a five-line summary of the conclusions.
```

Passes when the agent answered and `out/` holds: `market_analysis.docx`, `market_analysis.pdf`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
