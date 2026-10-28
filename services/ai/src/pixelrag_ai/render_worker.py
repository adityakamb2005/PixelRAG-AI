"""Bounded subprocess PDF renderer. Never extract text for retrieval."""
import json
import math
from pathlib import Path
import sys

import pymupdf


def render(pdf_path: Path, output: Path, max_pages: int, max_pixels: int, dpi: int, max_render_bytes: int) -> list[dict]:
    output.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(pdf_path) as document:
        if not document.is_pdf or document.needs_pass:
            raise ValueError("unsupported_pdf")
        if not 1 <= document.page_count <= max_pages:
            raise ValueError("page_limit")
        # Preflight every page BEFORE allocating a raster.
        for page in document:
            width, height = math.ceil(page.rect.width * dpi / 72), math.ceil(page.rect.height * dpi / 72)
            if width <= 0 or height <= 0 or width * height > max_pixels:
                raise ValueError("pixel_limit")
        result = []
        total_bytes = 0
        for number, page in enumerate(document, start=1):
            pixmap = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            target = output / f"page-{number}.png"
            pixmap.save(target)
            total_bytes += target.stat().st_size
            if target.stat().st_size > 20_971_520 or total_bytes > max_render_bytes:
                raise ValueError("render_byte_limit")
            result.append({"page_number": number, "width": pixmap.width, "height": pixmap.height, "filename": target.name})
        return result


if __name__ == "__main__":
    try:
        pages = render(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6]))
        (Path(sys.argv[2]) / "render.json").write_text(json.dumps(pages), encoding="utf-8")
    except Exception:
        # Never print document-derived paths/content or parser exception strings.
        sys.exit(2)
