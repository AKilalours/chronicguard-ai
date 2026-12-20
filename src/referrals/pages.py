"""Open a packet (PDF, PNG, TIFF or JPEG) as grayscale page images at 200 dpi."""

from __future__ import annotations

import io
import threading

import pypdfium2
from PIL import Image

MAX_PAGES = 10
_PDFIUM = threading.Lock()                          # PDFium crashes the process if two threads use it at once


def open_pages(data: bytes) -> list[Image.Image]:
    if data[:5] == b"%PDF-":
        with _PDFIUM:
            pdf = pypdfium2.PdfDocument(data)
            try:
                return [pdf[n].render(scale=200 / 72, grayscale=True).to_pil().convert("L")
                        for n in range(min(len(pdf), MAX_PAGES))]
            finally:
                pdf.close()
    return [Image.open(io.BytesIO(data)).convert("L")]
