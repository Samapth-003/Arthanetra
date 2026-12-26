"""Page images with the cited region highlighted."""

from __future__ import annotations

import io
import threading
from pathlib import Path

import pypdfium2
from PIL import Image, ImageDraw

# PDFium is not thread-safe, and the API and UI may ask for pages at once.
_LOCK = threading.Lock()


def render_page(path: Path, page_index: int, dpi: int = 110) -> Image.Image:
    with _LOCK:
        document = pypdfium2.PdfDocument(str(path))
        try:
            page = document[page_index - 1]
            return page.render(scale=dpi / 72).to_pil().convert("RGB")
        finally:
            document.close()


def highlighted_png(path: Path, page_index: int, boxes: list[tuple[float, float, float, float]],
                    dpi: int = 110) -> bytes:
    """PNG of one page. Boxes are PDF points measured from the top left."""
    image = render_page(path, page_index, dpi)
    scale = dpi / 72
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for x0, y0, x1, y1 in boxes:
        area = [x0 * scale - 4, y0 * scale - 3, x1 * scale + 4, y1 * scale + 3]
        draw.rectangle(area, fill=(255, 196, 0, 70), outline=(0, 128, 128, 255), width=2)
    result = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    buffer = io.BytesIO()
    result.save(buffer, "PNG")
    return buffer.getvalue()
