"""Render a static SVG preview from the same synthetic data as the dashboard."""
from datetime import date
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from gamepulse.seed import seed
from gamepulse.store import cohorts


def main():
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "preview.sqlite3"
        seed(str(db), as_of=date(2026, 12, 9))
        report = cohorts(db, as_of="2026-12-09", country="AU", platform="android")

    elements = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 544" role="img" aria-labelledby="title desc">',
        '<title id="title">GamePulse cohort report preview</title>',
        '<desc id="desc">Synthetic Australian Android data through 8 December 2026. Newest cohorts have incomplete observation windows.</desc>',
        '<rect width="1080" height="544" rx="12" fill="#0b1422"/>',
    ]

    def shape(x, y, width, height):
        elements.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="8" fill="#132033" stroke="#293e55"/>')

    def text(x, y, value, size=15, color="#e4edf7", weight=500):
        elements.append(f'<text x="{x}" y="{y}" fill="{color}" font-family="system-ui,sans-serif" font-size="{size}" font-weight="{weight}">{escape(str(value))}</text>')

    text(40, 46, "ANALYTICS / COHORT EXPLORER", 13, "#78f0c4", 700)
    text(40, 99, "GamePulse", 53, weight=750)
    text(40, 130, "Australia · Android · Synthetic data · As of 9 Dec 2026 UTC", 16, "#a5b8cc")
    t = report["totals"]
    fields = [
        ("First opens", t["first_opens"], "Unique player IDs"),
        ("D1 retention", f'{t["d1_percent"]:.1f}%',
         f'{t["d1_returned"]} / {t["d1_eligible"]} observable'),
        ("D7 retention", f'{t["d7_percent"]:.1f}%',
         f'{t["d7_returned"]} / {t["d7_eligible"]} observable'),
        ("Buyer rate", f'{t["buyers_percent"]:.1f}%',
         f'{t["buyers"]} / {t["buyers_eligible"]} observable'),
    ]
    for i, (label, amount, detail) in enumerate(fields):
        x = 40 + 252 * i
        shape(x, 157, 243, 116)
        text(x + 15, 186, label, 14, "#a5b8cc")
        text(x + 15, 225, amount, 31, "#78f0c4", 700)
        text(x + 15, 251, detail, 13, "#a5b8cc")
    shape(40, 292, 999, 216)
    text(56, 325, "Selected first-open cohorts", 22, weight=700)
    for x, heading in zip([58, 260, 438, 626, 807],
                          ("UTC date", "First opens", "D1 retained", "D7 retained", "Day 0–6 buyers")):
        text(x, 359, heading, 14, "#a5b8cc", 650)

    def cell(row, name, numerator):
        value = row[name + "_percent"]
        return "—" if value is None else f'{value:.1f}% ({row[numerator]}/{row[name + "_eligible"]})'

    for y, row in zip((394, 434, 474), (report["cohorts"][4], report["cohorts"][16], report["cohorts"][19])):
        values = (row["day"], row["first_opens"], cell(row, "d1", "d1_returned"),
                  cell(row, "d7", "d7_returned"), cell(row, "buyers", "buyers"))
        for x, value in zip([58, 260, 438, 626, 807], values):
            text(x, y, value)
    elements.append("</svg>")
    Path(__file__).with_name("dashboard.svg").write_text("\n".join(elements) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
