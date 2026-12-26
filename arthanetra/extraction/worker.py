"""Reads PDF pages in a separate process.

A damaged or hostile PDF can make a parser hang or crash. Because parsing runs
here, the main app can stop it after a time limit and stay healthy.

Usage: python -m arthanetra.extraction.worker FILE FIRST LAST OUT.json
"""

from __future__ import annotations

import json
import logging
import sys


def page_count(path: str) -> int:
    import pypdfium2

    document = pypdfium2.PdfDocument(path)
    try:
        return len(document)
    finally:
        document.close()


def read_pages(path: str, first: int, last: int) -> list[dict]:
    import pdfplumber

    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    pages = []
    with pdfplumber.open(path) as pdf:
        for index in range(first, last + 1):
            page = pdf.pages[index - 1]
            words = [
                [w["text"], round(w["x0"], 1), round(w["top"], 1), round(w["x1"], 1),
                 round(w["bottom"], 1)]
                for w in page.extract_words(x_tolerance=1.5, y_tolerance=2, extra_attrs=["upright"])
                if w["upright"]
            ]
            area = float(page.width * page.height) or 1.0
            image_share = max(
                (abs((i["x1"] - i["x0"]) * (i["bottom"] - i["top"])) / area for i in page.images),
                default=0.0)
            pages.append({"index": index, "width": float(page.width), "height": float(page.height),
                          "words": words, "image_share": round(min(image_share, 1.0), 3),
                          # Letters drawn as shapes, with a hidden text layer behind them.
                          "outlined": len(page.curves) > max(1000, len(page.chars) * 0.8)})
            page.close()  # frees memory on long reports
    return pages


def main(argv: list[str]) -> int:
    path, first, last, out = argv
    if first == "count":
        result: object = page_count(path)
    else:
        result = read_pages(path, int(first), int(last))
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
