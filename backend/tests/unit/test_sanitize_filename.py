import pytest

from app.services.documents import MAX_FILENAME_LENGTH, sanitize_filename


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("invoice.pdf", "invoice.pdf", id="plain"),
        pytest.param("../../etc/passwd.pdf", "passwd.pdf", id="posix-traversal"),
        pytest.param("C:\\Users\\bob\\scan.png", "scan.png", id="windows-path"),
        pytest.param("  spaced name.csv  ", "spaced name.csv", id="trimmed"),
        pytest.param("bad\x00na\x1fme.pdf", "badname.pdf", id="control-chars"),
        pytest.param("invoice\u202egpj.exe", "invoicegpj.exe", id="rtl-override-spoof"),
        pytest.param("Rechnung März.pdf", "Rechnung März.pdf", id="unicode-kept"),
        pytest.param(None, "unnamed", id="none"),
        pytest.param("", "unnamed", id="empty"),
        pytest.param("../", "unnamed", id="only-path"),
        pytest.param("\x00\x01", "unnamed", id="only-control"),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_long_name_is_truncated_keeping_extension() -> None:
    result = sanitize_filename("a" * 400 + ".xlsx")

    assert len(result) == MAX_FILENAME_LENGTH
    assert result.endswith(".xlsx")


def test_decomposed_unicode_is_normalized() -> None:
    assert sanitize_filename("Ma\u0308rz.pdf") == "M\u00e4rz.pdf"
