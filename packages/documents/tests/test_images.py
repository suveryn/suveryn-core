"""Photos and scans made into a PDF (``suveryn_documents.images``, suveryn-tracker#285): a page per image or TIFF page, upright,
at its resolution, a JPEG unchanged; limits checked before decoding. Fictional images, drawn here."""


import pikepdf
import pytest
from PIL import Image

from suveryn_documents import formats, images
from suveryn_documents.reading import Unreadable

ORIENTATION = 0x0112


def picture(size=(600, 400), mode="RGB", color="white") -> Image.Image:
    return Image.new(mode, size, color)


def save(tmp_path, name, image: Image.Image, **kwargs):
    path = tmp_path / name
    image.save(path, **kwargs)
    return path


def pages(pdf) -> list[tuple[float, float]]:
    """Each page's width and height, in points."""
    with pikepdf.open(pdf) as doc:
        return [(float(p.mediabox[2]) - float(p.mediabox[0]), float(p.mediabox[3]) - float(p.mediabox[1])) for p in doc.pages]


def test_image_files_are_kinds_read_like_a_scan_and_heic_has_its_own_refusal():
    assert [formats.kind_of(n) for n in ("a.jpg", "b.JPEG", "c.png", "d.tif", "e.TIFF", "f.webp")] == \
        ["jpeg", "jpeg", "png", "tiff", "tiff", "webp"]
    assert {formats.kind_of(n) for n in ("a.jpg", "c.png", "d.tif", "f.webp")} <= formats.IMAGE_KINDS
    assert formats.kind_of("photo.heic") is None and formats.kind_of("photo.gif") is None
    assert formats.unsupported("photo.HEIC") == formats.unsupported("photo.heif") == "upload.heic_unsupported"
    assert formats.unsupported("macro.docm") == "upload.unsupported"
    assert formats.looks_like("jpeg", b"\xff\xd8\xff\xe1") and not formats.looks_like("jpeg", b"\x89PNG\r\n\x1a\n")
    assert formats.looks_like("png", b"\x89PNG\r\n\x1a\n\0\0") and not formats.looks_like("png", b"\xff\xd8\xff")
    assert formats.looks_like("tiff", b"II*\x00") and formats.looks_like("tiff", b"MM\x00*") and not formats.looks_like("tiff", b"%PDF-")
    assert formats.looks_like("webp", b"RIFF\x10\0\0\0WEBPVP8 ") and not formats.looks_like("webp", b"RIFF\x10\0\0\0WAVEfmt ")
    assert formats.content_type(b"", "jpeg") == "image/jpeg" and formats.content_type(b"", "tiff") == "image/tiff"


def test_a_jpeg_goes_into_the_pdf_unchanged_at_its_resolution(tmp_path):
    src = save(tmp_path, "photo.jpg", picture((600, 300)), quality=80, dpi=(150, 150))
    pdf = images.to_pdf(src, "jpeg", tmp_path / "out.pdf", 2000)
    assert pages(pdf) == [(288.0, 144.0)]  # 600 x 300 pixels at 150 dpi: 4 x 2 inches
    with pikepdf.open(pdf) as doc:
        (name, image), = doc.pages[0].images.items()
        assert image.read_raw_bytes() == src.read_bytes()  # embedded as it is, not recompressed


def test_a_photo_taken_sideways_is_turned_upright(tmp_path):
    image = picture((600, 300))
    exif = image.getexif()
    exif[ORIENTATION] = 6  # the camera was turned: the picture is shown turned 90 degrees
    src = save(tmp_path, "phone.jpg", image, exif=exif, dpi=(100, 100))
    width, height = pages(images.to_pdf(src, "jpeg", tmp_path / "out.pdf", 2000))[0]
    assert (width, height) == (216.0, 432.0)  # upright: 300 x 600 pixels at 100 dpi


def test_an_image_without_a_resolution_or_with_a_made_up_one_is_read_at_the_default(tmp_path):
    for name, kwargs in [("plain.png", {}), ("odd.png", {"dpi": (1, 1)})]:
        src = save(tmp_path, name, picture((900, 600)), **kwargs)
        assert pages(images.to_pdf(src, "png", tmp_path / f"{name}.pdf", 2000)) == [(216.0, 144.0)]  # at 300 dpi


def test_each_page_of_a_tiff_is_a_page_and_transparency_is_put_on_white(tmp_path):
    frames = [picture((300, 300), "L"), picture((600, 300), "1"), picture((300, 600), "RGBA", (0, 0, 0, 0))]
    src = save(tmp_path, "copier.tif", frames[0], save_all=True, append_images=frames[1:], dpi=(300, 300))
    assert pages(images.to_pdf(src, "tiff", tmp_path / "out.pdf", 2000)) == [(72.0, 72.0), (144.0, 72.0), (72.0, 144.0)]
    src = save(tmp_path, "clear.webp", picture((300, 300), "RGBA", (255, 0, 0, 0)), lossless=True)
    assert len(pages(images.to_pdf(src, "webp", tmp_path / "webp.pdf", 2000))) == 1


def test_a_damaged_image_is_refused_as_damaged(tmp_path):
    good = save(tmp_path, "photo.jpg", picture()).read_bytes()
    for name, data in [("cut.jpg", good[: len(good) // 3]), ("noise.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)]:
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(Unreadable) as e:
            images.to_pdf(path, formats.kind_of(name), tmp_path / "out.pdf", 2000)
        assert e.value.code == "document.damaged"


def test_limits_are_checked_before_an_image_is_decoded(tmp_path, monkeypatch):
    src = save(tmp_path, "big.png", picture((400, 300)))
    monkeypatch.setattr(images, "MAX_PIXELS", 100_000)
    with pytest.raises(Unreadable) as e:
        images.to_pdf(src, "png", tmp_path / "out.pdf", 2000)
    assert e.value.code == "document.too_large"
    tif = save(tmp_path, "many.tif", picture((10, 10), "L"), save_all=True, append_images=[picture((10, 10), "L")] * 3)
    with pytest.raises(Unreadable) as e:
        images.to_pdf(tif, "tiff", tmp_path / "out.pdf", 3)
    assert e.value.code == "document.pages_too_many" and e.value.detail == {"pages": 4, "max": 3}


def test_a_tiff_cut_short_is_refused_as_damaged_and_never_read_with_a_page_missing(tmp_path):
    frames = [picture((400, 500), "L") for _ in range(3)]
    data = save(tmp_path, "whole.tif", frames[0], save_all=True, append_images=frames[1:], compression="tiff_deflate").read_bytes()
    assert images.tiff_pages(data) == 3
    outcomes = set()
    for cut in range(16, len(data), max(1, len(data) // 150)):
        path = tmp_path / "cut.tif"
        path.write_bytes(data[:cut])
        try:
            outcomes.add(len(pages(images.to_pdf(path, "tiff", tmp_path / "out.pdf", 2000))))
        except Unreadable as e:
            outcomes.add(e.code)
    assert outcomes <= {"document.damaged", 3}  # refused, or read with every page: never two pages of three


def test_a_16_bit_grey_scan_keeps_its_greys(tmp_path):
    grey = Image.new("I;16", (200, 100), 20 * 257)
    grey.paste(Image.new("I;16", (100, 100), 230 * 257), (0, 0))
    pdf = images.to_pdf(save(tmp_path, "deep.png", grey), "png", tmp_path / "out.pdf", 2000)
    with pikepdf.open(pdf) as doc:
        (_, image), = doc.pages[0].images.items()
        shades = pikepdf.PdfImage(image).as_pil_image().convert("L").getextrema()
    assert shades == (20, 230)  # not clipped to white


def test_a_12_bit_scan_stored_in_16_bits_is_not_read_as_black(tmp_path):
    grey = Image.new("I;16", (200, 100), 320)
    grey.paste(Image.new("I;16", (100, 100), 3700), (0, 0))  # 12-bit values: up to 4,095
    pdf = images.to_pdf(save(tmp_path, "twelve.tif", grey), "tiff", tmp_path / "out.pdf", 2000)
    with pikepdf.open(pdf) as doc:
        (_, image), = doc.pages[0].images.items()
        dark, light = pikepdf.PdfImage(image).as_pil_image().convert("L").getextrema()
    assert (dark, light) == (19, 230)


def test_a_tiff_cut_in_its_last_bytes_is_refused_and_no_page_stands_in_for_another(tmp_path):
    from PIL import ImageDraw
    frames = []
    for n in range(3):
        frame = picture((600, 900), "L")  # tall enough to be stored in several strips, as a scanned page is
        ImageDraw.Draw(frame).text((20, 20 + 40 * n), f"Page {n + 1}", fill=0)
        frames.append(frame)
    for compression in ("tiff_deflate", "tiff_lzw", "group4", None):
        kept = [f.convert("1") for f in frames] if compression == "group4" else frames
        data = save(tmp_path, "whole.tif", kept[0], save_all=True, append_images=kept[1:], compression=compression).read_bytes()
        for cut in range(max(16, len(data) - 400), len(data)):  # every cut in the last bytes
            path = tmp_path / "cut.tif"
            path.write_bytes(data[:cut])
            try:
                pdf = images.to_pdf(path, "tiff", tmp_path / "out.pdf", 2000)
            except Unreadable as e:
                assert e.code == "document.damaged"
                continue
            with pikepdf.open(pdf) as doc:  # read: then every page is the page that was saved, not a stand-in
                assert len(doc.pages) == 3
                for n, page in enumerate(doc.pages):
                    (_, image), = page.images.items()
                    assert list(pikepdf.PdfImage(image).as_pil_image().convert("L").getdata()) == \
                        list(kept[n].convert("L").getdata()), f"{compression}: cut at {cut}, page {n + 1} isn't itself"
