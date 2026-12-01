from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from pypdf import PdfWriter

MakePdf = Callable[..., Path]


@pytest.fixture
def make_pdf(tmp_path: Path) -> Callable[..., Path]:
    """Generate a PDF under tmp_path with one blank page per width."""

    def _make(
        name: str, widths: Sequence[float], *, password: str | None = None
    ) -> Path:
        writer = PdfWriter()
        for width in widths:
            writer.add_blank_page(width=width, height=200)
        if password is not None:
            writer.encrypt(
                user_password=password, owner_password="owner", algorithm="AES-256"
            )
        path = tmp_path / name
        with path.open("wb") as handle:
            writer.write(handle)
        return path

    return _make
