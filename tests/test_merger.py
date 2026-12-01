import io
import os
import tomllib
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, LimitReachedError, ParseError, PyPdfError
from pypdf.generic import DecodedStreamObject, NameObject

import pdf_merger
from pdf_merger import merger as merger_module
from pdf_merger.errors import InputError, OutputError, PdfMergerError, UsageError
from pdf_merger.merger import MergeResult, merge_pdfs


def test_distribution_version_matches_project() -> None:
    pyproject = Path(__file__).parent.parent / "pyproject.toml"
    declared = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"][
        "version"
    ]
    assert version("pdf-merger") == pdf_merger.__version__ == declared == "0.1.0"


@pytest.mark.parametrize("error_type", [UsageError, InputError, OutputError])
def test_domain_error_contract(error_type: type[PdfMergerError]) -> None:
    error = error_type("something went wrong")
    assert isinstance(error, PdfMergerError)
    assert isinstance(error, Exception)
    assert str(error) == "something went wrong"


MakePdf = Callable[..., Path]


def _widths(path: Path) -> list[float]:
    return [float(page.mediabox.width) for page in PdfReader(path).pages]


def _no_temp_files(directory: Path) -> bool:
    return not list(directory.glob(".pdf-merger-*.pdf"))


def test_merge_order_and_counts(
    make_pdf: MakePdf, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = make_pdf("a.pdf", [100, 110])
    second = make_pdf("b.pdf", [120])
    before = (first.read_bytes(), second.read_bytes())
    output = tmp_path / "out.pdf"

    result = merge_pdfs([first, second], output)

    assert result == MergeResult(2, 3, False)
    assert _widths(output) == [100, 110, 120]
    assert not PdfReader(output).is_encrypted
    assert (first.read_bytes(), second.read_bytes()) == before
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert _no_temp_files(tmp_path)


def test_duplicate_input(make_pdf: MakePdf, tmp_path: Path) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [120, 130])
    output = tmp_path / "out.pdf"

    result = merge_pdfs([first, second, first], output)

    assert result.files_merged == 3
    assert result.pages == 4
    assert _widths(output) == [100, 120, 130, 100]


def test_content_survives_serialization(make_pdf: MakePdf, tmp_path: Path) -> None:
    data = b"BT /F1 12 Tf (x) Tj ET"
    writer = PdfWriter()
    page = writer.add_blank_page(width=100, height=200)
    stream = DecodedStreamObject()
    stream.set_data(data)
    page[NameObject("/Contents")] = writer._add_object(stream)
    source = tmp_path / "content.pdf"
    with source.open("wb") as handle:
        writer.write(handle)
    other = make_pdf("other.pdf", [100])
    output = tmp_path / "out.pdf"

    merge_pdfs([source, other], output)

    contents = PdfReader(output).pages[0].get_contents()
    assert contents is not None
    assert contents.get_data() == data


def test_existing_output_requires_force(make_pdf: MakePdf, tmp_path: Path) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    with pytest.raises(OutputError):
        merge_pdfs([first, second], output)

    assert output.read_bytes() == b"previous"
    assert _no_temp_files(tmp_path)


def test_force_replaces_output(make_pdf: MakePdf, tmp_path: Path) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    merge_pdfs([first, second], output, overwrite=True)

    assert _widths(output) == [100, 110]
    assert _no_temp_files(tmp_path)


def test_output_is_input_even_with_force(make_pdf: MakePdf) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    before = first.read_bytes()

    with pytest.raises(OutputError):
        merge_pdfs([first, second], first, overwrite=True)

    assert first.read_bytes() == before


def test_missing_output_parent(make_pdf: MakePdf, tmp_path: Path) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "missing" / "out.pdf"

    with pytest.raises(OutputError):
        merge_pdfs([first, second], output)

    assert not output.parent.exists()


def _inventory(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")


def _pair(make_pdf: MakePdf) -> list[Path]:
    return [make_pdf("a.pdf", [100]), make_pdf("b.pdf", [110])]


class _TempProxy:
    """Delegating temp-file wrapper that fails one chosen operation."""

    def __init__(self, real: Any, fail: str) -> None:
        self._real = real
        self._fail = fail
        self.name = real.name

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._real, attr)

    def write(self, data: Any) -> int:
        return self._real.write(data)

    def flush(self) -> None:
        if self._fail == "flush":
            raise OSError("flush failed")
        self._real.flush()

    def fileno(self) -> int:
        return self._real.fileno()

    def close(self) -> None:
        self._real.close()
        if self._fail == "close":
            raise OSError("close failed")

    def __enter__(self) -> "_TempProxy":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _fail_temp(monkeypatch: pytest.MonkeyPatch, fail: str) -> None:
    real = merger_module.NamedTemporaryFile
    monkeypatch.setattr(
        merger_module,
        "NamedTemporaryFile",
        lambda *args, **kwargs: _TempProxy(real(*args, **kwargs), fail),
    )


def _failing_write(exc: BaseException) -> Callable[[PdfWriter, Any], None]:
    def write(self: PdfWriter, stream: Any) -> None:
        stream.write(b"%PDF-partial")
        raise exc

    return write


def _deny_temp_unlink(monkeypatch: pytest.MonkeyPatch) -> None:
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name.startswith(".pdf-merger-"):
            raise PermissionError("unlink denied")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def _left_temps(directory: Path) -> list[Path]:
    return list(directory.glob(".pdf-merger-*.pdf"))


@pytest.mark.parametrize("has_output", [False, True])
@pytest.mark.parametrize(
    "case",
    ["missing", "directory", "unreadable", "empty", "junk", "truncated"],
)
def test_invalid_input(
    case: str,
    has_output: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = make_pdf("good.pdf", [100])
    bad = tmp_path / "bad.pdf"
    if case == "directory":
        bad = tmp_path / "folder.pdf"
        bad.mkdir()
    elif case == "empty":
        bad.write_bytes(b"")
    elif case == "junk":
        bad.write_bytes(b"this is not a pdf" * 20)
    elif case == "truncated":
        valid = make_pdf("whole.pdf", [100, 200]).read_bytes()
        bad.write_bytes(valid[: len(valid) // 2])
    elif case == "unreadable":
        bad = make_pdf("locked.pdf", [100])
        real_open = open

        def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(file) == bad:
                raise PermissionError("denied")
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(merger_module, "open", fake_open, raising=False)
    output = tmp_path / "out.pdf"
    if has_output:
        output.write_bytes(b"previous")
    inputs_before = {p: p.read_bytes() for p in (good, bad) if p.is_file()}
    before = _inventory(tmp_path)

    with pytest.raises(InputError) as excinfo:
        merge_pdfs([good, bad], output, overwrite=True)

    assert bad.name in str(excinfo.value)
    assert {p: p.read_bytes() for p in inputs_before} == inputs_before
    assert _inventory(tmp_path) == before
    if has_output:
        assert output.read_bytes() == b"previous"
    else:
        assert not output.exists()


def test_output_directory_and_permissions(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    directory = tmp_path / "dest.pdf"
    directory.mkdir()
    with pytest.raises(OutputError):
        merge_pdfs(inputs, directory, overwrite=True)

    file_parent = tmp_path / "plain.txt"
    file_parent.write_bytes(b"x")
    with pytest.raises(OutputError):
        merge_pdfs(inputs, file_parent / "out.pdf")

    def deny(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("denied")

    monkeypatch.setattr(merger_module, "NamedTemporaryFile", deny)
    with pytest.raises(OutputError):
        merge_pdfs(inputs, tmp_path / "out.pdf")
    assert not (tmp_path / "out.pdf").exists()


@pytest.mark.parametrize("kind", ["relative", "absolute", "dotdot"])
def test_output_aliases_are_rejected(
    kind: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    before = inputs[0].read_bytes()
    relative_inputs = [Path("a.pdf"), Path("b.pdf")]
    if kind == "relative":
        call = (relative_inputs, tmp_path / "a.pdf")
    elif kind == "absolute":
        call = (inputs, Path("a.pdf"))
    else:
        call = (relative_inputs, Path("sub") / ".." / "a.pdf")

    with pytest.raises(OutputError):
        merge_pdfs(*call, overwrite=True)

    assert inputs[0].read_bytes() == before


def test_output_aliases_symlink(make_pdf: MakePdf, tmp_path: Path) -> None:
    inputs = _pair(make_pdf)
    link = tmp_path / "link.pdf"
    _symlink(link, inputs[0])
    with pytest.raises(OutputError):
        merge_pdfs(inputs, link, overwrite=True)
    assert PdfReader(inputs[0]).pages


def test_output_aliases_hardlink(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    hard = tmp_path / "hard.pdf"
    try:
        os.link(inputs[0], hard)
    except OSError:
        hard.write_bytes(b"unrelated")
        monkeypatch.setattr(merger_module.os.path, "samefile", lambda a, b: True)
    with pytest.raises(OutputError):
        merge_pdfs(inputs, hard, overwrite=True)
    assert PdfReader(inputs[0]).pages


def test_output_aliases_samefile_failure(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    def boom(a: Any, b: Any) -> bool:
        raise OSError("samefile failed")

    monkeypatch.setattr(merger_module.os.path, "samefile", boom)
    with pytest.raises(OutputError):
        merge_pdfs(inputs, output, overwrite=True)
    assert output.read_bytes() == b"previous"


@pytest.mark.parametrize("case", ["force", "no_force", "to_input", "dangling"])
def test_output_symlink_policy(
    case: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    link = tmp_path / "link.pdf"
    target = tmp_path / "target.pdf"
    if case in {"force", "no_force"}:
        target.write_bytes(b"unrelated")
        _symlink(link, target)
    elif case == "to_input":
        _symlink(link, inputs[0])
    else:
        _symlink(link, target)

    temp_dirs: list[Any] = []
    replaced_to: list[Path] = []
    real_temp = merger_module.NamedTemporaryFile
    real_replace = os.replace

    def spy_temp(*args: Any, **kwargs: Any) -> Any:
        temp_dirs.append(kwargs.get("dir"))
        return real_temp(*args, **kwargs)

    def spy_replace(src: Any, dst: Any) -> None:
        replaced_to.append(dst)
        real_replace(src, dst)

    monkeypatch.setattr(merger_module, "NamedTemporaryFile", spy_temp)
    monkeypatch.setattr(merger_module.os, "replace", spy_replace)

    if case in {"no_force", "to_input"}:
        with pytest.raises(OutputError):
            merge_pdfs(inputs, link, overwrite=(case == "to_input"))
        assert link.is_symlink()
        return
    if case == "dangling":
        with pytest.raises(OutputError):
            merge_pdfs(inputs, link)
        assert link.is_symlink()

    merge_pdfs(inputs, link, overwrite=True)

    assert not link.is_symlink()
    assert _widths(link) == [100, 110]
    assert temp_dirs == [link.parent]
    assert replaced_to == [link]
    if case == "force":
        assert target.read_bytes() == b"unrelated"
    else:
        assert not target.exists()


@pytest.mark.parametrize(
    "exc_type", [PyPdfError, ParseError, LimitReachedError], ids=lambda t: t.__name__
)
@pytest.mark.parametrize("stage", ["reader", "append", "decrypt"])
def test_input_pypdf_errors(
    exc_type: type[PyPdfError],
    stage: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    if stage == "decrypt":
        inputs[0] = make_pdf("a.pdf", [100], password="secret")
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise exc_type("boom")

    if stage == "reader":
        monkeypatch.setattr(merger_module, "PdfReader", boom)
    elif stage == "append":
        monkeypatch.setattr(PdfWriter, "append", boom)
    else:
        monkeypatch.setattr(PdfReader, "decrypt", boom)

    with pytest.raises(InputError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    assert inputs[0].name in str(excinfo.value)
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)


@pytest.mark.parametrize("stage", ["reader", "append", "write", "decrypt"])
def test_dependency_error_propagates(
    stage: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    if stage == "decrypt":
        inputs[0] = make_pdf("a.pdf", [100], password="secret")
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    error = DependencyError("missing crypto")

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise error

    if stage == "reader":
        monkeypatch.setattr(merger_module, "PdfReader", boom)
    elif stage == "append":
        monkeypatch.setattr(PdfWriter, "append", boom)
    elif stage == "decrypt":
        monkeypatch.setattr(PdfReader, "decrypt", boom)
    else:
        monkeypatch.setattr(PdfWriter, "write", boom)

    with pytest.raises(DependencyError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    assert excinfo.value is error
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)


@pytest.mark.parametrize("has_output", [False, True])
@pytest.mark.parametrize(
    "exc_type", [PyPdfError, ParseError, LimitReachedError], ids=lambda t: t.__name__
)
def test_input_error_during_write(
    exc_type: type[PyPdfError],
    has_output: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    if has_output:
        output.write_bytes(b"previous")
    inputs_before = [p.read_bytes() for p in inputs]
    monkeypatch.setattr(PdfWriter, "write", _failing_write(exc_type("boom")))

    with pytest.raises(InputError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    assert str(excinfo.value) == "could not read input data while writing output"
    assert not _left_temps(tmp_path)
    assert [p.read_bytes() for p in inputs] == inputs_before
    if has_output:
        assert output.read_bytes() == b"previous"
    else:
        assert not output.exists()


@pytest.mark.parametrize("has_output", [False, True])
@pytest.mark.parametrize(
    "failure",
    ["write", "flush", "fsync", "close", "replace", "replace_permission"],
)
def test_atomic_failure_preserves_files(
    failure: str,
    has_output: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    if has_output:
        output.write_bytes(b"previous")
    unrelated = tmp_path / ".pdf-merger-unrelated.pdf"
    unrelated.write_bytes(b"keep me")
    inputs_before = [p.read_bytes() for p in inputs]
    before = _inventory(tmp_path)

    def os_error(*args: Any, **kwargs: Any) -> Any:
        raise OSError("injected")

    def permission_error(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("injected")

    if failure == "write":
        monkeypatch.setattr(PdfWriter, "write", _failing_write(OSError("disk full")))
    elif failure in {"flush", "close"}:
        _fail_temp(monkeypatch, failure)
    elif failure == "fsync":
        monkeypatch.setattr(merger_module.os, "fsync", os_error)
    elif failure == "replace":
        monkeypatch.setattr(merger_module.os, "replace", os_error)
    else:
        monkeypatch.setattr(merger_module.os, "replace", permission_error)

    with pytest.raises(OutputError):
        merge_pdfs(inputs, output, overwrite=True)

    assert _inventory(tmp_path) == before
    assert unrelated.read_bytes() == b"keep me"
    assert [p.read_bytes() for p in inputs] == inputs_before
    if has_output:
        assert output.read_bytes() == b"previous"


def test_handles_closed_before_replace(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    handles: list[Any] = []
    real_open = open
    real_temp = merger_module.NamedTemporaryFile
    real_replace = os.replace
    seen: list[Path] = []

    def spy_open(*args: Any, **kwargs: Any) -> Any:
        handle = real_open(*args, **kwargs)
        handles.append(handle)
        return handle

    def spy_temp(*args: Any, **kwargs: Any) -> Any:
        handle = real_temp(*args, **kwargs)
        handles.append(handle)
        return handle

    def spy_replace(src: Any, dst: Any) -> None:
        assert len(handles) == 3
        assert all(handle.closed for handle in handles)
        seen.append(dst)
        real_replace(src, dst)

    monkeypatch.setattr(merger_module, "open", spy_open, raising=False)
    monkeypatch.setattr(merger_module, "NamedTemporaryFile", spy_temp)
    monkeypatch.setattr(merger_module.os, "replace", spy_replace)

    merge_pdfs(inputs, output)

    assert seen == [output]


@pytest.mark.parametrize("deny_unlink", [False, True])
def test_unexpected_exception_propagates_and_cleans_temp(
    deny_unlink: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    error = RuntimeError("unexpected")
    monkeypatch.setattr(PdfWriter, "write", _failing_write(error))
    if deny_unlink:
        _deny_temp_unlink(monkeypatch)

    with pytest.raises(RuntimeError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    assert excinfo.value is error
    assert str(error) == "unexpected"
    assert output.read_bytes() == b"previous"
    temps = _left_temps(tmp_path)
    if deny_unlink:
        assert len(temps) == 1
        assert error.__notes__ == [f"temporary file left at {temps[0]}"]
    else:
        assert not temps
        assert not getattr(error, "__notes__", [])


@pytest.mark.parametrize(
    ("injected", "message"),
    [
        (OSError("disk full"), "could not write output {output}"),
        (PyPdfError("bad"), "could not read input data while writing output"),
    ],
    ids=["oserror", "pypdferror"],
)
def test_cleanup_failure_is_reported(
    injected: Exception,
    message: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    monkeypatch.setattr(PdfWriter, "write", _failing_write(injected))
    _deny_temp_unlink(monkeypatch)

    with pytest.raises(PdfMergerError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    temps = _left_temps(tmp_path)
    assert len(temps) == 1
    expected = message.format(output=output) + f" (temporary file left at {temps[0]})"
    assert str(excinfo.value) == expected
    assert output.read_bytes() == b"previous"


def _reopened_widths(path: Path) -> list[float]:
    reader = PdfReader(path)
    assert not reader.is_encrypted
    return [float(page.mediabox.width) for page in reader.pages]


def test_encrypted_input_requires_password(make_pdf: MakePdf, tmp_path: Path) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110], password="s3cret")
    output = tmp_path / "out.pdf"

    for order in ([locked, plain], [plain, locked]):
        with pytest.raises(InputError) as excinfo:
            merge_pdfs(order, output)
        message = str(excinfo.value)
        assert "locked.pdf" in message
        assert "use --password-prompt" in message
        assert not output.exists()


def test_encrypted_input_wrong_password(make_pdf: MakePdf, tmp_path: Path) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110], password="s3cret")
    output = tmp_path / "out.pdf"

    with pytest.raises(InputError) as excinfo:
        merge_pdfs([plain, locked], output, password="wrong-sentinel")

    assert str(excinfo.value) == f"wrong password for {locked}"
    assert "wrong-sentinel" not in str(excinfo.value)
    assert not output.exists()


def test_encrypted_input_correct_password(make_pdf: MakePdf, tmp_path: Path) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110, 120], password="s3cret")
    other = make_pdf("other.pdf", [130], password="s3cret")
    output = tmp_path / "out.pdf"

    result = merge_pdfs([locked, plain, other], output, password="s3cret")

    assert result == MergeResult(3, 4, True)
    assert _reopened_widths(output) == [110, 120, 100, 130]


def test_empty_password_is_supplied(make_pdf: MakePdf, tmp_path: Path) -> None:
    permissions_only = make_pdf("perm.pdf", [100], password="")
    locked = make_pdf("locked.pdf", [110], password="s3cret")

    result = merge_pdfs([permissions_only, make_pdf("p.pdf", [90])], tmp_path / "a.pdf")
    assert result.any_encrypted

    result = merge_pdfs(
        [permissions_only, make_pdf("p2.pdf", [90])], tmp_path / "b.pdf", password=""
    )
    assert result == MergeResult(2, 2, True)

    with pytest.raises(InputError) as excinfo:
        merge_pdfs([locked, permissions_only], tmp_path / "c.pdf", password="")
    assert str(excinfo.value) == f"wrong password for {locked}"
    assert "--password-prompt" not in str(excinfo.value)


def test_unencrypted_inputs_ignore_password(make_pdf: MakePdf, tmp_path: Path) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"

    result = merge_pdfs(inputs, output, password="ignored")

    assert result == MergeResult(2, 2, False)
    assert _widths(output) == [100, 110]


def test_empty_user_password_without_password(
    make_pdf: MakePdf, tmp_path: Path
) -> None:
    permissions_only = make_pdf("perm.pdf", [100], password="")
    plain = make_pdf("plain.pdf", [110])
    output = tmp_path / "out.pdf"

    result = merge_pdfs([plain, permissions_only], output, password=None)

    assert result == MergeResult(2, 2, True)
    assert _reopened_widths(output) == [110, 100]


def test_one_password_for_all_encrypted_inputs(
    make_pdf: MakePdf, tmp_path: Path
) -> None:
    first = make_pdf("one.pdf", [100], password="alpha")
    second = make_pdf("two.pdf", [110], password="beta")
    permissions_only = make_pdf("perm.pdf", [120], password="")
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    with pytest.raises(InputError) as excinfo:
        merge_pdfs([first, second], output, password="alpha", overwrite=True)
    assert str(excinfo.value) == f"wrong password for {second}"
    assert output.read_bytes() == b"previous"

    result = merge_pdfs(
        [permissions_only, first], output, password="alpha", overwrite=True
    )
    assert result == MergeResult(2, 2, True)
    assert _reopened_widths(output) == [120, 100]


@pytest.mark.parametrize(
    ("supplied", "user_password", "expected", "succeeds"),
    [
        ("right", "right", ["right"], True),
        ("wrong", "right", ["wrong", ""], False),
        (None, "right", [""], False),
        ("anything", "", ["anything", ""], True),
        ("", "", [""], True),
    ],
)
def test_encrypted_input_decrypt_order(
    supplied: str | None,
    user_password: str,
    expected: list[str],
    succeeds: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked = make_pdf("locked.pdf", [100], password=user_password)
    plain = make_pdf("plain.pdf", [110])
    attempts: list[str] = []
    real_decrypt = PdfReader.decrypt

    def spy(self: PdfReader, password: str) -> Any:
        attempts.append(password)
        return real_decrypt(self, password)

    monkeypatch.setattr(PdfReader, "decrypt", spy)
    output = tmp_path / "out.pdf"

    if succeeds:
        result = merge_pdfs([locked, plain], output, password=supplied)
        assert result == MergeResult(2, 2, True)
        assert _reopened_widths(output) == [100, 110]
    else:
        with pytest.raises(InputError):
            merge_pdfs([locked, plain], output, password=supplied)
        assert not output.exists()

    assert attempts == expected


def _fail_stat(monkeypatch: pytest.MonkeyPatch, call: str, target: Path) -> None:
    real = getattr(os, call)

    def fake(path: Any, *args: Any, **kwargs: Any) -> Any:
        if os.fspath(path) == os.fspath(target):
            raise PermissionError("stat denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(merger_module.os, call, fake)


def _spy_side_effects(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    calls: dict[str, list[Any]] = {"open": [], "temp": [], "replace": []}
    real_open = open
    real_temp = merger_module.NamedTemporaryFile
    real_replace = os.replace

    def spy_open(*args: Any, **kwargs: Any) -> Any:
        calls["open"].append(args)
        return real_open(*args, **kwargs)

    def spy_temp(*args: Any, **kwargs: Any) -> Any:
        calls["temp"].append(kwargs)
        return real_temp(*args, **kwargs)

    def spy_replace(src: Any, dst: Any) -> None:
        calls["replace"].append(dst)
        real_replace(src, dst)

    monkeypatch.setattr(merger_module, "open", spy_open, raising=False)
    monkeypatch.setattr(merger_module, "NamedTemporaryFile", spy_temp)
    monkeypatch.setattr(merger_module.os, "replace", spy_replace)
    return calls


@pytest.mark.parametrize(
    ("target", "call", "has_output"),
    [
        ("parent", "stat", False),
        ("parent", "stat", True),
        ("output", "lstat", False),
        ("output", "lstat", True),
        ("output", "stat", True),
    ],
)
def test_output_metadata_failure_is_output_error(
    target: str,
    call: str,
    has_output: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    if has_output:
        output.write_bytes(b"previous")
    inputs_before = [p.read_bytes() for p in inputs]
    before = _inventory(tmp_path)
    _fail_stat(monkeypatch, call, output.parent if target == "parent" else output)
    calls = _spy_side_effects(monkeypatch)

    with pytest.raises(OutputError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    message = str(excinfo.value)
    assert message.startswith("cannot inspect ")
    assert str(output.parent if target == "parent" else output) in message
    assert calls == {"open": [], "temp": [], "replace": []}
    assert _inventory(tmp_path) == before
    assert [p.read_bytes() for p in inputs] == inputs_before
    if has_output:
        assert output.read_bytes() == b"previous"


class _FailingClose(io.BufferedReader):
    """Binary reader that closes for real, then reports a teardown failure."""

    def close(self) -> None:
        super().close()
        raise OSError("close failed")


def _fail_close_on(monkeypatch: pytest.MonkeyPatch, victim: Path) -> None:
    real_open = open

    def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(file) == victim:
            return _FailingClose(io.FileIO(file, "rb"))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(merger_module, "open", fake_open, raising=False)


@pytest.mark.parametrize("has_output", [False, True])
def test_input_close_failure_after_success_is_input_error(
    has_output: bool,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    if has_output:
        output.write_bytes(b"previous")
    inputs_before = [p.read_bytes() for p in inputs]
    before = _inventory(tmp_path)
    _fail_close_on(monkeypatch, inputs[0])

    with pytest.raises(InputError) as excinfo:
        merge_pdfs(inputs, output, overwrite=True)

    assert str(excinfo.value) == f"cannot close input {inputs[0]}"
    assert not _left_temps(tmp_path)
    assert _inventory(tmp_path) == before
    assert [p.read_bytes() for p in inputs] == inputs_before
    if has_output:
        assert output.read_bytes() == b"previous"


@pytest.mark.parametrize("failure", ["corrupt_input", "write_oserror", "unexpected"])
def test_input_close_failure_does_not_replace_active_error(
    failure: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    expected: type[BaseException] = OutputError
    if failure == "corrupt_input":
        second = tmp_path / "junk.pdf"
        second.write_bytes(b"this is not a pdf" * 20)
        expected = InputError
    elif failure == "write_oserror":
        monkeypatch.setattr(PdfWriter, "write", _failing_write(OSError("disk full")))
    else:
        monkeypatch.setattr(PdfWriter, "write", _failing_write(RuntimeError("boom")))
        expected = RuntimeError
    _fail_close_on(monkeypatch, first)

    with pytest.raises(expected) as excinfo:
        merge_pdfs([first, second], output, overwrite=True)

    assert type(excinfo.value) is expected
    assert "cannot close" not in str(excinfo.value)
    assert any(f"could not close input {first}" in n for n in excinfo.value.__notes__)
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)


def test_input_close_failure_inside_caller_except_block(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    before = _inventory(tmp_path)
    _fail_close_on(monkeypatch, inputs[0])
    caller_error = RuntimeError("caller")

    try:
        raise caller_error
    except RuntimeError:
        with pytest.raises(InputError) as excinfo:
            merge_pdfs(inputs, output, overwrite=True)

    assert str(excinfo.value) == f"cannot close input {inputs[0]}"
    assert not getattr(caller_error, "__notes__", [])
    assert output.read_bytes() == b"previous"
    assert not _left_temps(tmp_path)
    assert _inventory(tmp_path) == before


@pytest.mark.parametrize(
    ("injected", "expected", "message"),
    [
        (OSError("disk full"), OutputError, "could not write output {output}"),
        (
            PyPdfError("bad"),
            InputError,
            "could not read input data while writing output",
        ),
    ],
    ids=["oserror", "pypdferror"],
)
def test_temp_cleanup_failure_inside_caller_except_block(
    injected: Exception,
    expected: type[PdfMergerError],
    message: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    monkeypatch.setattr(PdfWriter, "write", _failing_write(injected))
    _deny_temp_unlink(monkeypatch)
    caller_error = RuntimeError("caller")

    try:
        raise caller_error
    except RuntimeError:
        with pytest.raises(PdfMergerError) as excinfo:
            merge_pdfs(inputs, output, overwrite=True)

    temps = _left_temps(tmp_path)
    assert len(temps) == 1
    assert type(excinfo.value) is expected
    assert str(excinfo.value) == (
        message.format(output=output) + f" (temporary file left at {temps[0]})"
    )
    assert not getattr(caller_error, "__notes__", [])
    assert output.read_bytes() == b"previous"


def test_close_failure_then_temp_cleanup_failure_inside_caller_except_block(
    make_pdf: MakePdf, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = _pair(make_pdf)
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    _fail_close_on(monkeypatch, inputs[0])
    _deny_temp_unlink(monkeypatch)
    caller_error = RuntimeError("caller")

    try:
        raise caller_error
    except RuntimeError:
        with pytest.raises(InputError) as excinfo:
            merge_pdfs(inputs, output, overwrite=True)

    temps = _left_temps(tmp_path)
    assert len(temps) == 1
    assert str(excinfo.value) == (
        f"cannot close input {inputs[0]} (temporary file left at {temps[0]})"
    )
    assert not getattr(caller_error, "__notes__", [])
    assert output.read_bytes() == b"previous"
