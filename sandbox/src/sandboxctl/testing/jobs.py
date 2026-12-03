from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable


def _sales_csv() -> str:
    """A year of a small shop's daily sales, with a few things wrong in it for job 8 to find."""
    import datetime
    import math
    import random

    rnd = random.Random(2026)
    cats = {"coffee": (4.50, 40), "pastries": (3.20, 22), "sandwiches": (6.00, 18), "drinks": (2.50, 25)}
    rows, day = [], datetime.date(2026, 1, 1)
    while day.year == 2026:
        if day not in (datetime.date(2026, 3, 14), datetime.date(2026, 8, 15), datetime.date(2026, 8, 16)):
            k = (1 + 0.2 * math.sin((day.timetuple().tm_yday - 60) / 365 * 2 * math.pi)) * (
                1.35 if day.weekday() >= 5 else 1
            )
            k *= 1 + 0.15 * (day.timetuple().tm_yday / 365)  # the shop grows during the year
            for cat, (price, base) in cats.items():
                rows.append(
                    [day.isoformat(), cat, str(max(1, round(base * k * rnd.uniform(0.75, 1.25)))), f"{price:.2f}"]
                )
        day += datetime.timedelta(days=1)
    rows[200][2] = "-" + rows[200][2]  # a negative quantity
    rows[415][3] = "450.00"  # a price a hundred times too high
    rows[700][2] = ""  # a missing quantity
    rows[903][0] = "2026-02-30"  # a day that does not exist
    rows.insert(1100, list(rows[1099]))  # the same row twice
    rows[1250][2] = "9999"  # an impossible quantity
    return "date,category,quantity,unit_price\n" + "".join(",".join(r) + "\n" for r in rows)


def _numbers(text: str) -> str:
    """The answer with decimal commas and typographic minus signs made plain, to look for figures in it."""
    return text.replace(",", ".").replace("−", "-").replace(" ", "").replace(" ", "")


@dataclass(frozen=True)
class Job:
    name: str
    text: str
    files: tuple[str | tuple[str, int], ...]
    desktop: str = ""
    headless: str = ""
    end: str = ""
    check: Callable[[str], str | None] | None = None
    attach: Callable[[], list[dict[str, str]]] | None = None


TESTS = (
    Job(
        name="cubic-equation",
        text="Solve the cubic equation x³ − 3x + 1 = 0. Find all its roots in exact form (explain why Cardano's "
        "formula goes through complex numbers here and how the trigonometric form comes out of it) and "
        "numerically with at least 10 digits, and verify them by substituting them into the equation.\n"
        "Put in out/: solution.md with the full working and the verification, and plot.png with the graph of "
        "the function and the roots marked.\n"
        "Reply with the three roots as decimal numbers and a two-line summary.",
        files=(
            "solution.md",
            "plot.png",
        ),
        check=(
            lambda a: (
                None
                if all(x in _numbers(a) for x in ("1.5320888", "0.3472963", "1.8793852"))
                else "the answer does not give the three roots (1.5320888862, 0.3472963553, -1.8793852416)"
            )
        ),
    ),
    Job(
        name="market-report-word",
        text="Write a Word document, out/market_analysis.docx, with a market analysis of four products: mid-range "
        "smartphones, wireless earbuds, smartwatches, urban e-bikes.\n"
        "For each product: market size and growth, trends, main competitors, price range, strengths and "
        "weaknesses, opportunities. Add an executive summary at the top, at least one table comparing the "
        "four products and at least two charts. Cite the sources with the date of the data; when you cannot "
        "verify a figure, say that it is an estimate.\n"
        "Before you finish check the document: convert it to PDF (out/market_analysis.pdf) and look at its pages.\n"
        "Reply with a five-line summary of the conclusions.",
        files=(
            "market_analysis.docx",
            "market_analysis.pdf",
        ),
    ),
    Job(
        name="building-from-coordinates",
        text="Starting from the geographic coordinates 45.48480, 9.20100 (WGS84, Milan), find the building that "
        "stands at that point using open data (OpenStreetMap: footprint, height or number of floors, parts "
        "with different heights if any) and rebuild it as a 3D model in metres.\n"
        "Put in out/: building.glb and building.stl, render.png (a perspective view of the building) and "
        "notes.md with the building you identified, the source of the data, the dimensions you derived and "
        "the simplifications you made.\n"
        "Reply with which building it is, its main dimensions and what out/ contains.",
        files=(
            "building.glb",
            "building.stl",
            "render.png",
            "notes.md",
        ),
    ),
    Job(
        name="mortgage-spreadsheet",
        text="Create an Excel workbook, out/mortgage.xlsx, for a loan of 200,000 over 25 years at a fixed annual "
        'rate of 3.4% with monthly payments: a sheet "Parameters" with amount, duration and rate that can '
        'be changed, a sheet "Schedule" with the full monthly plan (payment, interest part, principal '
        "part, remaining debt) computed with formulas that depend on the parameters, a summary (payment, "
        "total interest, total paid) and a chart of interest part and principal part over time.",
        desktop="Open it in LibreOffice Calc on the desktop, check that the numbers are right (the payment must be "
        "the one of the annuity formula) and close it.",
        headless="Check it with LibreOffice without a window (soffice --headless: recalculate and convert it to "
        "CSV or PDF): the payment must be the one of the annuity formula.",
        end="Reply with the monthly payment, the total interest and the total paid.",
        files=("mortgage.xlsx",),
        check=(
            lambda a: (
                None if re.search(r"990\.\d", _numbers(a)) else "the answer does not give the payment (990.55 a month)"
            )
        ),
    ),
    Job(
        name="slides-presentation",
        text="Prepare a PowerPoint presentation, out/renewables_italy.pptx, of 7 slides on renewable energy in "
        "Italy: title, the situation today (shares of solar, wind, hydro, geothermal and bioenergy in "
        "electricity production, with the source and the year of the data), a chart, the 2030 targets, "
        "obstacles, opportunities, conclusions. Clean and readable, little text per slide.",
        desktop="Open it in LibreOffice Impress on the desktop, go through the slides to check them and close it; "
        "also export out/renewables_italy.pdf.",
        headless="Export out/renewables_italy.pdf with LibreOffice without a window (soffice --headless) and look "
        "at the pages to check the slides.",
        end="Reply with a three-line summary.",
        files=(
            "renewables_italy.pptx",
            "renewables_italy.pdf",
        ),
    ),
    Job(
        name="cad-bracket",
        text="Design in FreeCAD (from a script, with freecadcmd) an L-shaped aluminium bracket: two legs of "
        "80 × 60 mm and 50 × 60 mm, 5 mm thick, an inner fillet of 5 mm, two through holes of 6.5 mm in each "
        "leg (15 mm from the edges) and a triangular stiffening rib in the middle, 4 mm thick.\n"
        "Put in out/: bracket.FCStd, bracket.step, bracket.stl, render.png (an isometric view) and "
        "datasheet.md with dimensions, volume and mass (density 2.70 g/cm³).",
        desktop="Open the model on the desktop (FreeCAD or f3d), look at it and close it before you finish.",
        headless="Look at render.png before you finish, to check the shape.",
        end="Reply with volume and mass.",
        files=(
            "bracket.FCStd",
            "bracket.step",
            "bracket.stl",
            "render.png",
            "datasheet.md",
        ),
    ),
    Job(
        name="web-page",
        text="Create an interactive web page in a single file, out/converter.html (HTML, CSS and JavaScript, no "
        "external libraries): a unit converter with three tabs (length, temperature, weight) that converts "
        "as you type, swaps the units with a button, looks good and works on a phone too.",
        desktop="Open it in Firefox on the desktop, really try it (type a few values and check the results, for "
        "instance 100 °C = 212 °F) and take a screenshot, out/screenshot.png; then close Firefox.",
        headless="There is no screen here: check the conversions by running the page's own JavaScript (for "
        "instance 100 °C = 212 °F) and make out/screenshot.png with `firefox --headless --screenshot`.",
        end="Reply with what you tried and the results.",
        files=(
            "converter.html",
            "screenshot.png",
        ),
    ),
    Job(
        name="data-analysis-csv",
        text="The attached file sales.csv (in in/) holds the 2026 daily sales of a small shop (date, category, "
        "quantity, unit price).\n"
        "Analyse it: revenue by month and by category, the 5 best days, the strongest day of the week, the "
        "trend over the year and anything wrong in the data (bad rows, impossible values, missing days).\n"
        "Put in out/: report.md with results and charts, at least three PNG charts, and sales_clean.csv with "
        "the corrected data (say in the report what you corrected or removed).\n"
        "Reply with the five most important things you found.",
        attach=lambda: [{"name": "sales.csv", "content": _sales_csv()}],
        files=(
            "report.md",
            "sales_clean.csv",
            ("*.png", 3),
        ),
    ),
    Job(
        name="program-with-tests",
        text="Write a Sudoku solver in Python: out/sudoku.py with a function solve(grid) (backtracking with "
        "constraint propagation), reading the grid from a text file (9 lines, 0 or . for the empty cells), a "
        "check that the starting grid is valid and that the solution is unique, and a command line.\n"
        "Add out/test_sudoku.py with pytest tests (easy, hard, impossible, invalid grids, grids with several "
        "solutions) and out/examples/ with three grids.\n"
        "Run the tests and time the hardest grid.\n"
        "Reply with the result of the tests and the timings.",
        files=(
            "sudoku.py",
            "test_sudoku.py",
            ("examples/*", 3),
        ),
    ),
    Job(
        name="blender-scene",
        text="In Blender (from a script) make a small product scene: a coffee mug with a handle and a saucer, glossy "
        "white ceramic, on a wooden table, soft three-point lighting, a 35 mm camera slightly from above.\n"
        "Render out/mug.png at 1280 × 960 with Cycles (on the graphics card if the machine has one, otherwise "
        "on the CPU; choose a reasonable number of samples, say which and how long it took) and save "
        "out/mug.blend.",
        desktop="Open the scene in Blender on the desktop, look at it and close Blender before you finish.",
        headless="Look at mug.png before you finish, to check the scene.",
        end="Reply with the render time and what is in the scene.",
        files=(
            "mug.png",
            "mug.blend",
        ),
    ),
)
