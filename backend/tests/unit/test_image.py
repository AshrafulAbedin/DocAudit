"""Image ingestion: formats, multi-frame TIFF, modes, EXIF rotation, bombs, damage."""

import struct
import zlib
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.db.enums import DocumentErrorCode
from app.pipeline.ingest import image as image_module
from app.pipeline.ingest.errors import CorruptedFileError, ImageTooLargeError
from app.pipeline.ingest.image import ImageFile, to_grayscale
from tests.image_factory import encode, multi_frame_tiff, text_page

WriteFile = Callable[[bytes], Path]


@pytest.fixture
def write_file(tmp_path: Path) -> WriteFile:
    def write(data: bytes) -> Path:
        path = tmp_path / "upload.bin"  # extension is irrelevant: content decides
        path.write_bytes(data)
        return path

    return write


def frame_array(source: ImageFile, page_no: int = 1) -> np.ndarray:  # type: ignore[type-arg]
    frame = source.frame(page_no)
    return np.frombuffer(frame.pixels, np.uint8).reshape(frame.height, frame.width)


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "TIFF"])
def test_single_image_formats(write_file: WriteFile, fmt: str) -> None:
    page = text_page(dpi=200)

    with ImageFile(write_file(encode(page, fmt))) as source:
        assert source.frame_count == 1
        frame = source.frame(1)

    assert (frame.page_no, frame.width, frame.height) == (1, page.width, page.height)
    assert frame.dpi == pytest.approx(200, abs=1)
    assert len(frame.pixels) == frame.width * frame.height


def test_multi_frame_tiff_gives_every_frame(write_file: WriteFile) -> None:
    frames = [text_page(lines=[f"Page {n}"], size_in=(4, 2)) for n in (1, 2, 3)]
    frames[1] = frames[1].resize((600, 300))  # frames may differ in size

    with ImageFile(write_file(multi_frame_tiff(frames))) as source:
        assert source.frame_count == 3
        sizes = [(f.width, f.height) for f in (source.frame(n) for n in (1, 2, 3))]

    assert sizes == [(1200, 600), (600, 300), (1200, 600)]


def test_missing_dpi_is_none(write_file: WriteFile) -> None:
    page = text_page()
    page.info.pop("dpi")

    with ImageFile(write_file(encode(page, "PNG"))) as source:
        assert source.frame(1).dpi is None


def test_exif_orientation_is_applied(write_file: WriteFile) -> None:
    """Phones store photos sideways plus an EXIF 'rotate me' tag; OCR must see it upright."""
    upright = Image.new("L", (300, 100), 255)
    sideways = upright.rotate(90, expand=True)  # stored 100 x 300
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90 CW to display
    data = encode(sideways, "JPEG", exif=exif.tobytes())

    with ImageFile(write_file(data)) as source:
        frame = source.frame(1)

    assert (frame.width, frame.height) == (300, 100)


def test_transparent_png_lies_on_white_paper(write_file: WriteFile) -> None:
    """Fully transparent pixels are often black underneath; they must not turn black."""
    rgba = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    rgba.paste((0, 0, 0, 255), (10, 10, 20, 20))  # one opaque black square

    with ImageFile(write_file(encode(rgba, "PNG"))) as source:
        pixels = frame_array(source)

    assert pixels[0, 0] == 255
    assert pixels[15, 15] == 0


@pytest.mark.parametrize("mode", ["1", "P", "RGB", "CMYK", "LA"])
def test_modes_become_8_bit_gray(mode: str) -> None:
    image = text_page(size_in=(2, 1), dpi=100).convert(mode)

    gray = to_grayscale(image)

    assert gray.mode == "L"
    assert np.asarray(gray).max() > 200  # paper stays light
    assert np.asarray(gray).min() < 80  # ink stays dark


def test_16_bit_scan_is_stretched_not_clipped() -> None:
    """A plain convert() would clip every value above 255 to white: a blank page."""
    values = np.array([[1000, 60000], [30000, 1000]], dtype=np.uint16)

    image = Image.fromarray(values)
    assert image.mode == "I;16"

    gray = np.asarray(to_grayscale(image))

    assert gray.tolist() == [[0, 255], [125, 0]]


def test_frame_out_of_range(write_file: WriteFile) -> None:
    with ImageFile(write_file(encode(text_page(), "PNG"))) as source, pytest.raises(ValueError):
        source.frame(2)


# --- hostile and damaged files -----------------------------------------------------------


def png_header_only(width: int, height: int) -> bytes:
    """A valid PNG *header* claiming the given size, with a tiny compressed body."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 64))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("width", "height"),
    [
        pytest.param(100_000, 100_000, id="10 gigapixels (Pillow's own guard)"),
        pytest.param(8_000, 6_000, id="48 MP: over our limit"),
    ],
)
def test_decompression_bomb_is_rejected_before_decoding(
    write_file: WriteFile, width: int, height: int
) -> None:
    data = png_header_only(width, height)
    assert len(data) < 200  # tiny file...

    with pytest.raises(ImageTooLargeError) as info:  # ...rejected without allocating
        ImageFile(write_file(data))

    assert info.value.code is DocumentErrorCode.IMAGE_TOO_LARGE


def test_too_many_frames_is_rejected(
    write_file: WriteFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(image_module, "MAX_FRAMES", 2)
    data = multi_frame_tiff([text_page(size_in=(1, 1), dpi=50)] * 3)

    with pytest.raises(ImageTooLargeError, match="more than 2 frames"):
        ImageFile(write_file(data))


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="zero bytes"),
        pytest.param(b"not an image at all", id="text"),
        pytest.param(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, id="broken png header"),
    ],
)
def test_unreadable_image_is_rejected(write_file: WriteFile, data: bytes) -> None:
    with pytest.raises(CorruptedFileError) as info:
        ImageFile(write_file(data))

    assert info.value.code is DocumentErrorCode.CORRUPTED_FILE


def test_truncated_image_fails_when_decoding_the_frame(write_file: WriteFile) -> None:
    data = encode(text_page(noise=30), "JPEG")
    path = write_file(data[: len(data) // 3])

    with ImageFile(path) as source, pytest.raises(CorruptedFileError, match="Frame 1"):
        source.frame(1)
