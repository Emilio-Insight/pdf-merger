import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pdf_merger import merger as merger_module
from pdf_merger.cli import main

MakePdf = Callable[..., Path]


def _run(capsys: pytest.CaptureFixture[str], *argv: object) -> tuple[int, str, str]:
    code = main([str(arg) for arg in argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _single_error_line(err: str) -> str:
    assert err.startswith("error: ")
    assert err.endswith("\n")
    assert err.count("\n") == 1
    return err


def _left_temps(directory: Path) -> list[Path]:
    return list(directory.glob(".pdf-merger-*.pdf"))


@pytest.mark.parametrize(
    ("target", "call"),
    [("parent", "stat"), ("output", "lstat"), ("output", "stat")],
    ids=["parent-stat", "destination-lstat", "destination-stat"],
)
def test_cli_output_metadata_failure_exits_4(
    target: str,
    call: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    denied = tmp_path if target == "parent" else output
    real_call = getattr(merger_module.os, call)
    real_open = open
    opened: list[Any] = []

    def deny(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == denied:
            raise PermissionError("denied")
        return real_call(path, *args, **kwargs)

    def spy_open(*args: Any, **kwargs: Any) -> Any:
        opened.append(args)
        return real_open(*args, **kwargs)

    monkeypatch.setattr(merger_module.os, call, deny)
    monkeypatch.setattr(merger_module, "open", spy_open, raising=False)

    code, out, err = _run(capsys, "merge", first, second, "-o", output, "--force")
    monkeypatch.undo()  # os.stat/lstat are patched process-wide; restore first.

    assert code == 4
    assert out == ""
    assert _single_error_line(err) == f"error: cannot inspect {denied}\n"
    assert opened == []
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)


def test_cli_input_close_failure_exits_3(
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    real_open = open

    class FailingClose(io.BufferedReader):
        def close(self) -> None:
            super().close()
            raise OSError("close failed")

    def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(file) == first:
            return FailingClose(io.FileIO(file, "rb"))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(merger_module, "open", fake_open, raising=False)

    code, out, err = _run(capsys, "merge", first, second, "-o", output, "--force")

    assert code == 3
    assert out == ""
    assert first.name in _single_error_line(err)
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)


def test_cli_close_failure_inside_caller_except_block_exits_3(
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    real_open = open

    class FailingClose(io.BufferedReader):
        def close(self) -> None:
            super().close()
            raise OSError("close failed")

    def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(file) == first:
            return FailingClose(io.FileIO(file, "rb"))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(merger_module, "open", fake_open, raising=False)
    caller_error = RuntimeError("caller")

    try:
        raise caller_error
    except RuntimeError:
        code, out, err = _run(capsys, "merge", first, second, "-o", output, "--force")

    assert code == 3
    assert out == ""
    assert _single_error_line(err) == f"error: cannot close input {first}\n"
    assert not getattr(caller_error, "__notes__", [])
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)
