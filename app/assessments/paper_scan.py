"""Bounded decoding and QR extraction for photos or scanned PDFs."""
from collections.abc import AsyncIterator
from hashlib import sha256
from io import BytesIO
import re
from uuid import UUID

from anyio import BrokenWorkerProcess, fail_after, to_process
from fastapi import Request
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
import pypdfium2 as pdfium
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
import zxingcpp

from pilot.domain.errors import DomainError

from .paper_pdf import QR_PREFIX


MAX_PAGES = 120
MAX_BYTES = 60 * 1024 * 1024
MAX_EDGE = 2200
MAX_PIXELS = 36_000_000
LIMIT_MESSAGE = "Размер пакета превышает 60 МБ."
CODE_PATTERN = re.compile(re.escape(QR_PREFIX) + r"([a-f0-9]{32})")


async def _limited_body(request: Request) -> AsyncIterator[bytes]:
    remaining = MAX_BYTES + 128 * 1024
    async for chunk in request.stream():
        remaining -= len(chunk)
        if remaining < 0:
            raise MultiPartException(LIMIT_MESSAGE)
        yield chunk


def _process_image(image):
    if image.width * image.height > MAX_PIXELS or min(image.size) < 64:
        raise ValueError("Invalid image dimensions")
    image = ImageOps.exif_transpose(image).convert("L")
    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    found = {}
    for barcode in zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode):
        match = CODE_PATTERN.fullmatch(barcode.text)
        if match:
            found[UUID(hex=match[1])] = barcode.orientation
    page_id = next(iter(found)) if len(found) == 1 else None
    if page_id and found[page_id]:
        image = image.rotate(found[page_id], expand=True)
    output = BytesIO()
    image.save(output, "JPEG", quality=86, optimize=True)
    encoded = output.getvalue()
    return (page_id, sha256(encoded).hexdigest(), encoded)


def decode_scans(inputs: list[bytes]):
    register_heif_opener()
    pages = []
    for content in inputs:
        if content.startswith(b"%PDF-"):
            document = pdfium.PdfDocument(content)
            try:
                if not 1 <= len(document) <= MAX_PAGES - len(pages):
                    raise OverflowError
                for page in document:
                    try:
                        w, h = page.get_size()
                        if not min(w, h) > 0:
                            raise ValueError("Invalid page size")
                        bitmap = page.render(scale=MAX_EDGE / max(w, h))
                        try:
                            pages.append(_process_image(bitmap.to_pil()))
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
            finally:
                document.close()
        else:
            if len(pages) >= MAX_PAGES:
                raise OverflowError
            with Image.open(BytesIO(content)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP", "HEIF"}:
                    raise ValueError("Unsupported image")
                pages.append(_process_image(image))
    return pages


async def read_scans(request: Request):
    if not request.headers.get("content-type", "").startswith("multipart/form-data;"):
        raise DomainError(422, "invalid_input", "Приложите PDF или фотографии.")
    try:
        form = await MultiPartParser(request.headers, _limited_body(request), max_files=MAX_PAGES, max_fields=0).parse()
    except MultiPartException as error:
        raise DomainError(413, "invalid_input", LIMIT_MESSAGE if error.message == LIMIT_MESSAGE
                          else "За один раз можно загрузить до 120 страниц.") from None
    try:
        files = form.getlist("files")
        if not files or any(not isinstance(file, UploadFile) for file in files):
            raise DomainError(422, "invalid_input", "Приложите PDF или фотографии.")
        if sum(file.size or 0 for file in files) > MAX_BYTES:
            raise DomainError(413, "invalid_input", LIMIT_MESSAGE)
        contents = [await file.read() for file in files]
    finally:
        await form.close()
    try:
        with fail_after(120):
            return await to_process.run_sync(decode_scans, contents, cancellable=True)
    except OverflowError:
        raise DomainError(413, "invalid_input", "За один раз можно загрузить до 120 страниц.") from None
    except (ValueError, OSError, pdfium.PdfiumError, TimeoutError, BrokenWorkerProcess, Image.DecompressionBombError):
        raise DomainError(422, "invalid_input", "Не удалось открыть пакет. Проверьте PDF и фотографии.") from None
