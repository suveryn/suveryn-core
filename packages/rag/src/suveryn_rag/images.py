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
- **Damaged**: what Pillow can't open, count or decode (``DAMAGED``) is refused as damaged, and so is a TIFF cut
  short: its chain of pages, each page's values and its image data (``tiff_pages``) must lie inside the file, so no
  page goes missing or is read as another unsaid. 16-bit grey scans are brought to 8 bits by the bits their values
  use (a 12-bit scan in 16 too), not clipped. An animated PNG or WebP is read as its first picture.

img2pdf and Pillow are what OCRmyPDF itself uses to turn images into a PDF; both are already in the lock file.
"""

import io
import logging
import struct
from pathlib import Path

import img2pdf
import pikepdf
from PIL import Image, ImageOps

from .reading import Unreadable
from suveryn_harness.limits import limits

log = logging.getLogger(__name__)

MAX_PIXELS = limits.reader.image_pixels
DEFAULT_DPI = limits.reader.image_default_dpi
DPI_RANGE = (50, 2400)    # outside it, a resolution is taken as not written by a scanner or camera
ORIENTATION = 0x0112      # the EXIF tag: 1 is upright, 2 to 8 say how the camera was held
# TIFF field types and their sizes in bytes (TIFF 6.0, section 2; BigTIFF's 16 to 18)
TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
TIFF_DATA = ((273, 279), (324, 325))  # where a page's image data is: (StripOffsets, StripByteCounts), (TileOffsets, TileByteCounts)
# What Pillow and img2pdf raise on a damaged file. Anything else is a fault of ours: it crashes the reader, with its reference.
DAMAGED = (OSError, ValueError, SyntaxError, EOFError, TypeError, KeyError, IndexError, struct.error, ZeroDivisionError,
           img2pdf.ImageOpenError)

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
        if turned.mode.startswith("I;16") or turned.mode == "I":  # 16-bit grey (some scanners): to 8 bits, not clipped
            turned = turned.convert("I")
            # by the bits the values use (12 for a 12-bit scan stored in 16), so greys stay as scanned
            top = max(2 ** int(turned.getextrema()[1]).bit_length() - 1, 255)
            turned = turned.point(lambda v: v * (255 / top)).convert("L")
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


def tiff_pages(data: bytes) -> int:
    """The pages a TIFF says it has, by following its chain of image directories (TIFF 6.0, section 2), or -1 when the
    file is cut short: the chain, a directory's values or a page's image data (its strips or tiles) run past the end
    of the file, or the chain loops. BigTIFF (version 43) is followed the same way."""
    order = {b"II": "<", b"MM": ">"}.get(data[:2])
    if order is None or len(data) < 8:
        return -1
    version = struct.unpack(order + "H", data[2:4])[0]
    big = version == 43
    count_fmt, offset_fmt, entry = ("Q", "Q", 20) if big else ("H", "I", 12)
    try:
        offset = struct.unpack(order + offset_fmt, data[8:16] if big else data[4:8])[0]
        seen, pages = set(), 0
        while offset:
            if offset in seen or offset >= len(data):
                return -1
            seen.add(offset)
            size = struct.calcsize(count_fmt)
            count = struct.unpack(order + count_fmt, data[offset:offset + size])[0]
            fields = {}
            for n in range(count):
                start = offset + size + n * entry
                tag, kind = struct.unpack(order + "HH", data[start:start + 4])
                number = struct.unpack(order + offset_fmt, data[start + 4:start + 4 + struct.calcsize(offset_fmt)])[0]
                length = TIFF_TYPE_SIZES.get(kind, 1) * number
                inline = 8 if big else 4
                where = start + 4 + struct.calcsize(offset_fmt)
                if length > inline:  # the values are elsewhere in the file: they must be inside it
                    where = struct.unpack(order + offset_fmt, data[where:where + inline])[0]
                    if where + length > len(data):
                        return -1
                if kind in (3, 4, 16) and tag in {t for pair in TIFF_DATA for t in pair}:
                    item = {3: "H", 4: "I", 16: "Q"}[kind]
                    fields[tag] = struct.unpack(order + item * number, data[where:where + length])
            for offsets, counts in TIFF_DATA:
                if any(o + c > len(data) for o, c in zip(fields.get(offsets, ()), fields.get(counts, ()))):
                    return -1
            at = offset + size + count * entry
            offset = struct.unpack(order + offset_fmt, data[at:at + struct.calcsize(offset_fmt)])[0]
            pages += 1
    except struct.error:  # a directory, or its pointer to the next, cut off
        return -1
    return pages


def to_pdf(path: Path, kind: str, dst: Path, max_pages: int) -> Path:
    """Write the image at ``path`` (of ``kind``: ``formats.IMAGE_KINDS``) as a PDF at ``dst``, one page per image or
    TIFF page, and return ``dst``. Raises ``Unreadable`` with a code when it can't be read: anything Pillow can't
    open, count or decode is damaged, and so is a TIFF whose pages don't all come through."""
    try:
        with Image.open(path) as image:
            pages = getattr(image, "n_frames", 1) if kind == "tiff" else 1  # an animated PNG or WebP: its first picture
            if kind == "tiff" and tiff_pages(path.read_bytes()) != pages:
                raise Unreadable("the TIFF is cut short: not all its pages can be read", "document.damaged")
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
    except DAMAGED as e:
        log.info("image refused as damaged: %s", type(e).__name__)  # the kind only, never the message (it can quote the file)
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
