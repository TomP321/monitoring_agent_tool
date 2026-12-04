# 5. Presentation on renewables

Job `slides-presentation` of `sandboxctl test`. The prompt the agent receives on a desktop image:

```text
Prepare a PowerPoint presentation, out/renewables_italy.pptx, of 7 slides on renewable energy in Italy: title, the situation today (shares of solar, wind, hydro, geothermal and bioenergy in electricity production, with the source and the year of the data), a chart, the 2030 targets, obstacles, opportunities, conclusions. Clean and readable, little text per slide.
Open it in LibreOffice Impress on the desktop, go through the slides to check them and close it; also export out/renewables_italy.pdf.
Reply with a three-line summary.
```

On a headless image the desktop step is replaced by:

```text
Export out/renewables_italy.pdf with LibreOffice without a window (soffice --headless) and look at the pages to check the slides.
```

Passes when the agent answered and `out/` holds: `renewables_italy.pptx`, `renewables_italy.pdf`.

Source: [`jobs.py`](../../sandbox/src/sandboxctl/testing/jobs.py).
