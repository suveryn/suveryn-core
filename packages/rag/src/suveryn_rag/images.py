"""Photos and scans (JPEG, PNG, TIFF, WebP) made into a PDF, so they are read as a scanned PDF is: OCR, then the
layout model (``extract``). Each image is a page; each page of a multi-page TIFF is a page of its own.

The PDF is a private work file, deleted with the reader's work directory; the uploaded image is kept as it was.

- **Orientation**: a photo's EXIF orientation is applied, so a phone photo taken sideways is read upright.
- **Resolution**: the image's own (JFIF, PNG pHYs, TIFF), which sets the page's size; an image without one, or
  with one no scanner or camera writes, is read at ``DEFAULT_DPI``. Only the page size changes: the pixels OCR
  reads are the image's own.
- **Lossless**: a JPEG that needs no turning goes into the PDF as it is (img2pdf embeds it unchanged); anything
  else is written as PNG first, so nothing is recompressed with loss.
- **Limits**: an image over ``MAX_PIXELS`` is refused before it is decoded (an image that unpacks to gigabytes
  from a small file), and a TIFF with more pages than the reader takes is refused before any is read.

img2pdf and Pillow are what OCRmyPDF itself uses to turn images into a PDF; both are already in the lock file.
"""

import io
from pathlib import Path

import img2pdf
import pikepdf
from PIL import Image, ImageOps, UnidentifiedImageError

from .reading import Unreadable

MAX_PIXELS = 100_000_000  # per image: an A3 page scanned at 600 dpi is 70 million
DEFAULT_DPI = 300
DPI_RANGE = (50, 2400)    # outside it, a resolution is taken as not written by a scanner or camera
ORIENTATION = 0x0112      # the EXIF tag: 1 is upright, 2 to 8 say how the camera was held

Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard against decompression bombs, at the same limit


def _dpi(image: Image.Image) -> float:
    """The image's resolution, or ``DEFAULT_DPI`` when it has none worth trusting."""
    dpi = image.info.get("dpi")
    try:
        x = float(dpi[0]) if dpi else 0.0
    except (TypeError, ValueError, IndexError):
        x = 0.0
    return x if DPI_RANGE[0] <= x <= DPI_RANGE[1] else float(DEFAULT_DPI)


def _page(image: Image.Image, original: bytes | None) -> bytes:
    """One image as a one-page PDF, upright, at its resolution."""
    dpi = _dpi(image)
    upright = image.getexif().get(ORIENTATION, 1) in (None, 0, 1)
    if original is not None and upright and image.mode in ("RGB", "L", "CMYK"):
        data = original  # a JPEG as it is: embedded unchanged
    else:
        turned = ImageOps.exif_transpose(image)
        if turned.mode not in ("RGB", "L", "1"):
            turned = turned.convert("RGBA" if "A" in turned.getbands() or "transparency" in turned.info else "RGB")
            if turned.mode == "RGBA":  # img2pdf takes no transparency: on white, as it would be printed
                white = Image.new("RGB", turned.size, "white")
                white.paste(turned, mask=turned.getchannel("A"))
                turned = white
        buffer = io.BytesIO()
        turned.save(buffer, "PNG")
        data = buffer.getvalue()
    return img2pdf.convert(data, layout_fun=img2pdf.get_fixed_dpi_layout_fun((dpi, dpi)))


def to_pdf(path: Path, kind: str, dst: Path, max_pages: int) -> Path:
    """Write the image at ``path`` (of ``kind``: ``formats.IMAGE_KINDS``) as a PDF at ``dst``, one page per image or
    TIFF page, and return ``dst``. Raises ``Unreadable`` with a code when it can't be read."""
    try:
        with Image.open(path) as image:
            pages = getattr(image, "n_frames", 1)
            if pages > max_pages:
                raise Unreadable(f"the image has {pages} pages; at most {max_pages} can be read",
                                 "document.pages_too_many", pages=pages, max=max_pages)
            original = path.read_bytes() if kind == "jpeg" and pages == 1 else None
            parts = []
            for number in range(pages):
                image.seek(number)
                width, height = image.size
                if width * height > MAX_PIXELS:
                    raise Unreadable(f"an image of {width}x{height} pixels is too large to be read", "document.too_large")
                image.load()
                parts.append(_page(image, original))
    except Unreadable:
        raise
    except Image.DecompressionBombError:
        raise Unreadable("the image is too large to be read", "document.too_large") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError, img2pdf.ImageOpenError):
        raise Unreadable("the image is damaged", "document.damaged") from None
    if len(parts) == 1:
        dst.write_bytes(parts[0])
        return dst
    sources = [pikepdf.open(io.BytesIO(part)) for part in parts]
    try:
        with pikepdf.new() as pdf:  # the pages of a TIFF, in order; the sources stay open until it is saved
            for source in sources:
                pdf.pages.extend(source.pages)
            pdf.save(dst)
    finally:
        for source in sources:
            source.close()
    return dst
