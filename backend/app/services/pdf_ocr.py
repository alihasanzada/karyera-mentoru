import io
import math
import os
import shutil
import subprocess
from threading import BoundedSemaphore, Lock
from time import monotonic

import pypdfium2

from app.config import settings

OCR_SLOTS = BoundedSemaphore(1)
PDFIUM_LOCK = Lock()
MAX_OCR_PAGES = 5
MAX_IMAGE_EDGE = 2400
OCR_BUDGET_SECONDS = 30


class OCRError(ValueError):
    pass


def _page_image(content: bytes, index: int) -> bytes:
    # PDFium calls must be serialized even when working on separate documents.
    with PDFIUM_LOCK, pypdfium2.PdfDocument(content) as document:
        page = document[index]
        try:
            width, height = page.get_size()
            edge = max(width, height)
            if not math.isfinite(edge) or edge <= 0 or min(width, height) <= 0:
                raise OCRError("Skan edilmiş PDF səhifəsinin ölçüsü düzgün deyil.")
            scale = min(3.0, MAX_IMAGE_EDGE / edge)
            bitmap = page.render(scale=scale, grayscale=True, draw_annots=False)
            try:
                with io.BytesIO() as target:
                    bitmap.to_pil().save(target, format="PNG")
                    return target.getvalue()
            finally:
                bitmap.close()
        finally:
            page.close()


def read_scanned_pages(content: bytes, indices: list[int]) -> dict[int, str]:
    command = shutil.which(settings.cv_ocr_command) if settings.cv_ocr_command else None
    if not command:
        raise OCRError("Skan olunmuş PDF üçün OCR hazırda əlçatan deyil. Mətnli PDF göndər və ya CV-ni mətn kimi yapışdır.")
    if len(indices) > MAX_OCR_PAGES:
        raise OCRError("Bir CV-də maksimum 5 skan olunmuş səhifə oxuna bilər.")
    if not OCR_SLOTS.acquire(blocking=False):
        raise OCRError("OCR hazırda məşğuldur. Bir az sonra yenidən cəhd et.")
    try:
        deadline = monotonic() + OCR_BUDGET_SECONDS
        result = {}
        for index in indices:
            png = _page_image(content, index)
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise OCRError("Skanın oxunması çox uzun çəkdi.")
            process = subprocess.run(
                [command, "stdin", "stdout", "-l", settings.cv_ocr_languages],
                input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=min(10, remaining), check=True,
                env={**{key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TESSDATA_PREFIX")
                        if key in os.environ}, "OMP_THREAD_LIMIT": "1"},
            )
            result[index] = process.stdout.decode("utf-8", errors="replace").strip()
        return result
    except subprocess.TimeoutExpired as error:
        raise OCRError("Skanın oxunması çox uzun çəkdi.") from error
    except (OSError, subprocess.CalledProcessError, pypdfium2.PdfiumError) as error:
        raise OCRError("Skan olunmuş PDF-i oxumaq mümkün olmadı.") from error
    finally:
        OCR_SLOTS.release()
