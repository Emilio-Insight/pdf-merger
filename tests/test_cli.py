import getpass
import os
import subprocess
import sys
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError

import pdf_merger
from pdf_merger import cli
from pdf_merger import merger as merger_module
from pdf_merger.cli import main

MakePdf = Callable[..., Path]

WARNING = "warning: encrypted input detected; merged output is unencrypted.\n"


def _run(capsys: pytest.CaptureFixture[str], *argv: object) -> tuple[int, str, str]:
    code = main([str(arg) for arg in argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _widths(path: Path) -> list[float]:
    return [float(page.mediabox.width) for page in PdfReader(path).pages]


def _left_temps(directory: Path) -> list[Path]:
    return list(directory.glob(".pdf-merger-*.pdf"))


def _single_error_line(err: str) -> str:
    assert err.startswith("error: ")
    assert err.endswith("\n")
    assert err.count("\n") == 1
    return err


def test_cli_merge_success(
    make_pdf: MakePdf, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = make_pdf("a.pdf", [100, 110])
    second = make_pdf("b.pdf", [120])
    output = tmp_path / "out.pdf"

    code, out, err = _run(capsys, "merge", first, second, "-o", output)

    assert code == 0
    assert out == f"Merged 2 files (3 pages) into {output}\n"
    assert err == ""
    assert _widths(output) == [100, 110, 120]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["merge"],
        ["merge", "a.pdf", "-o", "out.pdf"],
        ["merge", "-o", "out.pdf"],
        ["merge", "a.pdf", "b.pdf"],
        ["merge", "a.pdf", "b.pdf", "-o"],
        ["merge", "a.pdf", "b.pdf", "-o", "out.pdf", "--bogus"],
        ["merge", "a.pdf", "b.pdf", "-o", "out.pdf", "--format", "pdf"],
        ["merge", "a.pdf", "b.pdf", "-o", "out.pdf", "--images"],
        ["merge", "a.pdf", "b.pdf", "-o", "out.pdf", "--forc"],
        ["frobnicate", "a.pdf", "b.pdf", "-o", "out.pdf"],
        ["merge", "a.pdf", "b.txt", "-o", "out.pdf"],
        ["merge", "a.pdf", "b.pdf", "-o", "out.txt"],
        ["merge", "a.pdf", "b.pdf", "-o", "out"],
    ],
    ids=lambda argv: " ".join(argv) or "no-args",
)
def test_cli_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    code = main(argv)
    captured = capsys.readouterr()

    assert code == 2
    assert captured.out == ""
    _single_error_line(captured.err)


def test_cli_usage_errors_do_not_echo_arguments(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["merge", "a.pdf", "b.pdf", "-o", "o.pdf", "--zz-sentinel", "x"])
    err = capsys.readouterr().err

    assert code == 2
    assert "zz-sentinel" not in err


def test_cli_suffix_case_and_duplicate_order(
    make_pdf: MakePdf, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = make_pdf("A.PDF", [100])
    second = make_pdf("b.Pdf", [110, 120])
    output = tmp_path / "OUT.PDF"

    code, out, _ = _run(capsys, "merge", first, second, first, "-o", output)

    assert code == 0
    assert out == f"Merged 3 files (4 pages) into {output}\n"
    assert _widths(output) == [100, 110, 120, 100]


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "directory",
        "unreadable",
        "corrupt",
        "serialization",
        "encrypted_no_password",
        "encrypted_wrong_password",
    ],
)
def test_cli_input_exit_codes(
    case: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = make_pdf("good.pdf", [100])
    bad = tmp_path / "bad.pdf"
    extra: list[str] = []
    if case == "directory":
        bad.mkdir()
    elif case == "corrupt":
        bad.write_bytes(b"not a pdf at all" * 10)
    elif case == "unreadable":
        bad = make_pdf("bad.pdf", [100])
        real_open = open

        def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(file) == bad:
                raise PermissionError("denied")
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(merger_module, "open", fake_open, raising=False)
    elif case == "serialization":
        bad = make_pdf("bad.pdf", [100])

        def broken_write(self: PdfWriter, stream: Any) -> None:
            raise PyPdfError("boom")

        monkeypatch.setattr(PdfWriter, "write", broken_write)
    elif case.startswith("encrypted"):
        bad = make_pdf("bad.pdf", [100], password="s3cret-sentinel")
        if case == "encrypted_wrong_password":
            extra = ["--password", "wrong-sentinel"]
    output = tmp_path / "out.pdf"

    code, out, err = _run(capsys, "merge", good, bad, "-o", output, *extra)

    assert code == 3
    assert out == ""
    line = _single_error_line(err)
    if case == "serialization":
        assert line == "error: could not read input data while writing output\n"
    else:
        assert bad.name in line
    if case == "encrypted_no_password":
        assert "use --password-prompt" in line
    if case == "encrypted_wrong_password":
        assert f"wrong password for {bad}" in line
    for secret in ("s3cret-sentinel", "wrong-sentinel"):
        assert secret not in line
    assert not output.exists()
    assert not _left_temps(tmp_path)


@pytest.mark.parametrize(
    "case",
    ["exists", "alias", "missing_parent", "write_failure", "replace_denied"],
)
def test_cli_output_exit_codes(
    case: str,
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")
    flags: list[str] = []
    before = first.read_bytes()
    if case == "alias":
        output = first
        flags = ["--force"]
    elif case == "missing_parent":
        output = tmp_path / "nope" / "out.pdf"
    elif case == "write_failure":
        flags = ["--force"]

        def partial_write(self: PdfWriter, stream: Any) -> None:
            stream.write(b"%PDF-partial")
            raise OSError("disk full")

        monkeypatch.setattr(PdfWriter, "write", partial_write)
    elif case == "replace_denied":
        flags = ["--force"]

        def deny(src: Any, dst: Any) -> None:
            raise PermissionError("denied")

        monkeypatch.setattr(merger_module.os, "replace", deny)
    prior = output.read_bytes() if output.exists() else None

    code, out, err = _run(capsys, "merge", first, second, "-o", output, *flags)

    assert code == 4
    assert out == ""
    _single_error_line(err)
    assert first.read_bytes() == before
    assert not _left_temps(tmp_path)
    if prior is not None:
        assert output.read_bytes() == prior


def test_cli_force_replaces_distinct_output(
    make_pdf: MakePdf, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    output = tmp_path / "out.pdf"
    output.write_bytes(b"previous")

    code, out, err = _run(capsys, "merge", first, second, "-o", output, "--force")

    assert code == 0
    assert out == f"Merged 2 files (2 pages) into {output}\n"
    assert err == ""
    assert _widths(output) == [100, 110]


def test_cli_password_argument_and_warning(
    make_pdf: MakePdf, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110], password="s3cret-sentinel")
    permissions_only = make_pdf("perm.pdf", [120], password="")

    output = tmp_path / "one.pdf"
    code, out, err = _run(
        capsys, "merge", plain, locked, "-o", output, "--password", "s3cret-sentinel"
    )
    assert (code, out, err) == (0, f"Merged 2 files (2 pages) into {output}\n", WARNING)
    assert not PdfReader(output).is_encrypted

    output = tmp_path / "two.pdf"
    code, out, err = _run(capsys, "merge", plain, permissions_only, "-o", output)
    assert (code, out, err) == (0, f"Merged 2 files (2 pages) into {output}\n", WARNING)

    output = tmp_path / "three.pdf"
    code, out, err = _run(
        capsys,
        "merge",
        permissions_only,
        locked,
        "-o",
        output,
        "--password",
        "s3cret-sentinel",
    )
    assert (code, out, err) == (0, f"Merged 2 files (2 pages) into {output}\n", WARNING)

    output = tmp_path / "four.pdf"
    code, out, err = _run(capsys, "merge", plain, plain, "-o", output)
    assert (code, out, err) == (0, f"Merged 2 files (2 pages) into {output}\n", "")

    failed = tmp_path / "failed.pdf"
    code, out, err = _run(capsys, "merge", plain, locked, "-o", failed)
    assert code == 3
    assert "warning" not in err


def test_cli_unexpected_exception_propagates(
    make_pdf: MakePdf,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cli, "merge_pdfs", boom)

    with pytest.raises(RuntimeError, match="unexpected"):
        main(["merge", str(first), str(second), "-o", str(tmp_path / "o.pdf")])


def test_cli_help_and_version(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(capsys, "--version")
    assert (code, out, err) == (0, f"pdf-merger {pdf_merger.__version__}\n", "")

    code, out, err = _run(capsys, "--help")
    assert code == 0
    assert "merge" in out
    assert err == ""

    code, out, err = _run(capsys, "merge", "--help")
    assert code == 0
    assert "--force" in out
    assert err == ""


@pytest.mark.parametrize("code", [0, 2, 3, 4])
def test_entry_propagates_exit_code(code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "main", lambda argv=None: code)

    with pytest.raises(SystemExit) as excinfo:
        cli.entry()

    assert excinfo.value.code == code


class _GetpassSpy:
    def __init__(self, result: str | BaseException) -> None:
        self.result = result
        self.calls = 0

    def __call__(self, prompt: str = "Password: ", stream: Any = None) -> str:
        self.calls += 1
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _spy_getpass(
    monkeypatch: pytest.MonkeyPatch, result: str | BaseException
) -> _GetpassSpy:
    spy = _GetpassSpy(result)
    monkeypatch.setattr(cli.getpass, "getpass", spy)
    return spy


def _forbid_core(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def fail(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        raise AssertionError("core must not run")

    monkeypatch.setattr(cli, "merge_pdfs", fail)
    return calls


def test_password_prompt(
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110], password="prompt-sentinel")
    other = make_pdf("other.pdf", [120], password="prompt-sentinel")
    spy = _spy_getpass(monkeypatch, "prompt-sentinel")
    output = tmp_path / "out.pdf"

    code, out, err = _run(
        capsys, "merge", plain, locked, other, "-o", output, "--password-prompt"
    )

    assert spy.calls == 1
    assert (code, out, err) == (0, f"Merged 3 files (3 pages) into {output}\n", WARNING)
    assert not PdfReader(output).is_encrypted


def test_password_flags_mutually_exclusive(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _spy_getpass(monkeypatch, "never")
    core_calls = _forbid_core(monkeypatch)

    code, out, err = _run(
        capsys,
        "merge",
        "a.pdf",
        "b.pdf",
        "-o",
        "o.pdf",
        "--password",
        "conflict-sentinel",
        "--password-prompt",
    )

    assert code == 2
    assert out == ""
    _single_error_line(err)
    assert "conflict-sentinel" not in err
    assert spy.calls == 0
    assert core_calls == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--password=diag-sentinel", "--password-prompt"],
        ["--password", "diag-sentinel", "--password-prompt"],
        ["--passwor=diag-sentinel"],
        ["--password"],
        ["--password=diag-sentinel", "--bogus"],
        ["--password", "diag-sentinel", "extra.txt"],
    ],
    ids=lambda extra: " ".join(extra),
)
def test_password_never_in_diagnostics(
    extra: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    code, out, err = _run(
        capsys, "merge", "a.pdf", "b.pdf", "-o", tmp_path / "o.pdf", *extra
    )

    assert code in {2, 3}
    assert "diag-sentinel" not in out + err + caplog.text


def test_password_never_in_diagnostics_for_core_failures(
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    plain = make_pdf("plain.pdf", [100])
    locked = make_pdf("locked.pdf", [110], password="real")

    code, out, err = _run(
        capsys,
        "merge",
        plain,
        locked,
        "-o",
        tmp_path / "o.pdf",
        "--password",
        "diag-sentinel",
    )
    assert code == 3
    assert "diag-sentinel" not in out + err + caplog.text

    code, out, err = _run(
        capsys,
        "merge",
        plain,
        plain,
        "-o",
        tmp_path / "ok.pdf",
        "--password",
        "diag-sentinel",
    )
    assert code == 0
    assert "diag-sentinel" not in out + err + caplog.text


def test_prompt_refuses_echo_fallback(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    make_pdf: MakePdf,
    tmp_path: Path,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    fallback_reads: list[str] = []

    def fake_getpass(prompt: str = "Password: ", stream: Any = None) -> str:
        warnings.warn("no secure input", getpass.GetPassWarning, stacklevel=1)
        fallback_reads.append("echoed read")
        return "echoed"

    monkeypatch.setattr(cli.getpass, "getpass", fake_getpass)
    core_calls = _forbid_core(monkeypatch)

    code, out, err = _run(
        capsys, "merge", first, second, "-o", tmp_path / "o.pdf", "--password-prompt"
    )

    assert code == 2
    assert out == ""
    assert err == "error: secure password input unavailable\n"
    assert fallback_reads == []
    assert core_calls == []


def test_prompt_eof(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    make_pdf: MakePdf,
    tmp_path: Path,
) -> None:
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    _spy_getpass(monkeypatch, EOFError())
    core_calls = _forbid_core(monkeypatch)

    code, out, err = _run(
        capsys, "merge", first, second, "-o", tmp_path / "o.pdf", "--password-prompt"
    )

    assert code == 2
    assert out == ""
    assert err == "error: secure password input unavailable\n"
    assert core_calls == []


def test_prompt_not_used_when_usage_invalid(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _spy_getpass(monkeypatch, "never")

    code, _, _ = _run(capsys, "merge", "only.pdf", "-o", "o.pdf", "--password-prompt")

    assert code == 2
    assert spy.calls == 0


def test_prompt_empty_password(
    make_pdf: MakePdf,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain = make_pdf("plain.pdf", [100])
    permissions_only = make_pdf("perm.pdf", [110], password="")
    locked = make_pdf("locked.pdf", [120], password="real")
    _spy_getpass(monkeypatch, "")

    output = tmp_path / "ok.pdf"
    code, out, err = _run(
        capsys, "merge", plain, permissions_only, "-o", output, "--password-prompt"
    )
    assert (code, out, err) == (0, f"Merged 2 files (2 pages) into {output}\n", WARNING)

    code, out, err = _run(
        capsys, "merge", plain, locked, "-o", tmp_path / "bad.pdf", "--password-prompt"
    )
    assert code == 3
    assert out == ""
    assert err == f"error: wrong password for {locked}\n"
    assert "--password-prompt" not in err


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return env


def _installed_script() -> Path:
    scripts = Path(sys.executable).parent
    name = "pdf-merger.exe" if sys.platform == "win32" else "pdf-merger"
    script = scripts / name
    assert script.is_file(), f"console script not installed: {script}"
    return script


def test_module_version(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "pdf_merger", "--version"],
        cwd=tmp_path,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == f"pdf-merger {pdf_merger.__version__}\n"
    assert completed.stderr == ""


def test_installed_entry_point(make_pdf: MakePdf, tmp_path: Path) -> None:
    script = str(_installed_script())
    workdir = tmp_path / "elsewhere"
    workdir.mkdir()
    first = make_pdf("a.pdf", [100])
    second = make_pdf("b.pdf", [110])
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"not a pdf" * 10)
    output = tmp_path / "out.pdf"

    def run(*args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [script, *[str(arg) for arg in args]],
            cwd=workdir,
            env=_clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )

    version = run("--version")
    assert (version.returncode, version.stdout, version.stderr) == (
        0,
        f"pdf-merger {pdf_merger.__version__}\n",
        "",
    )

    merged = run("merge", first, second, "-o", output)
    assert (merged.returncode, merged.stderr) == (0, "")
    assert merged.stdout == f"Merged 2 files (2 pages) into {output}\n"
    assert _widths(output) == [100, 110]

    usage = run("merge", first, "-o", tmp_path / "x.pdf")
    assert usage.returncode == 2
    assert usage.stdout == ""
    assert usage.stderr.startswith("error: ")
    assert "Traceback" not in usage.stderr

    bad_input = run("merge", first, corrupt, "-o", tmp_path / "y.pdf")
    assert bad_input.returncode == 3
    assert bad_input.stdout == ""
    assert bad_input.stderr.startswith("error: ")
    assert "Traceback" not in bad_input.stderr

    existing = run("merge", first, second, "-o", output)
    assert existing.returncode == 4
    assert existing.stdout == ""
    assert existing.stderr.startswith("error: ")
    assert "Traceback" not in existing.stderr
