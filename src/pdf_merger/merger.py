import os
import stat
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import TracebackType
from typing import BinaryIO

from pypdf import PasswordType, PdfReader, PdfWriter
from pypdf.errors import PyPdfError

from pdf_merger.errors import InputError, OutputError

_TEMP_PREFIX = ".pdf-merger-"
_TEMP_SUFFIX = ".pdf"


@dataclass(frozen=True)
class MergeResult:
    files_merged: int
    pages: int
    any_encrypted: bool


def merge_pdfs(
    inputs: Sequence[Path],
    output: Path,
    *,
    overwrite: bool = False,
    password: str | None = None,
) -> MergeResult:
    """Merge ``inputs`` in order into ``output`` with an atomic replace."""
    output = _validate_output(inputs, output, overwrite=overwrite)
    temp: Path | None = None
    try:
        with PdfWriter() as writer, ExitStack() as stack:
            pages = 0
            any_encrypted = False
            for path in inputs:
                added, encrypted = _append_input(stack, writer, path, password)
                pages += added
                any_encrypted = any_encrypted or encrypted
            temp = _write_atomic(writer, output)
        try:
            os.replace(temp, output)
        except OSError as exc:
            raise OutputError(f"could not write output {output}") from exc
    except BaseException as exc:
        if temp is not None:
            _discard_temp(temp, exc)
        raise
    return MergeResult(
        files_merged=len(inputs), pages=pages, any_encrypted=any_encrypted
    )


def _validate_output(inputs: Sequence[Path], output: Path, *, overwrite: bool) -> Path:
    """Run the single identity/permission preflight; return ``output`` as given."""
    resolved_inputs: list[Path] = []
    for path in inputs:
        try:
            resolved_inputs.append(path.resolve())
        except (OSError, RuntimeError) as exc:
            raise InputError(f"cannot resolve input {path}") from exc
    try:
        resolved_output = output.resolve()
    except (OSError, RuntimeError) as exc:
        raise OutputError(f"cannot resolve output {output}") from exc

    parent_stat = _stat_or_none(os.stat, output.parent)
    if parent_stat is None or not stat.S_ISDIR(parent_stat.st_mode):
        raise OutputError(f"output directory does not exist: {output.parent}")

    output_lstat = _stat_or_none(os.lstat, output)
    output_stat = None if output_lstat is None else _stat_or_none(os.stat, output)
    output_exists = output_stat is not None
    for path, resolved in zip(inputs, resolved_inputs, strict=True):
        if resolved == resolved_output:
            raise OutputError(f"output {output} is the same file as input {path}")
        if output_exists and os.path.exists(path):
            try:
                same = os.path.samefile(output, path)
            except OSError as exc:
                raise OutputError(
                    f"cannot compare output {output} with {path}"
                ) from exc
            if same:
                raise OutputError(f"output {output} is the same file as input {path}")

    if output_stat is not None and not stat.S_ISREG(output_stat.st_mode):
        raise OutputError(f"output {output} exists and is not a regular file")
    if output_lstat is not None and not overwrite:
        raise OutputError(f"output {output} already exists; use --force to replace it")
    return output


def _stat_or_none(
    call: Callable[[Path], os.stat_result], path: Path
) -> os.stat_result | None:
    """Return ``call(path)``; None only if absent, OutputError on any other failure."""
    try:
        return call(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise OutputError(f"cannot inspect {path}") from exc


def _append_input(
    stack: ExitStack, writer: PdfWriter, path: Path, password: str | None
) -> tuple[int, bool]:
    """Append ``path`` to ``writer``; return (pages added, was encrypted)."""
    if not os.path.exists(path):
        raise InputError(f"input file not found: {path}")
    if not os.path.isfile(path):
        raise InputError(f"input is not a file: {path}")
    try:
        stream = open(path, "rb")
    except OSError as exc:
        raise InputError(f"cannot read input {path}") from exc
    stack.push(_input_closer(stream, path))
    try:
        reader = PdfReader(stream, strict=True)
        encrypted = reader.is_encrypted
        if encrypted:
            _decrypt(reader, path, password)
        before = len(writer.pages)
        writer.append(reader, import_outline=False)
    except PyPdfError as exc:
        raise InputError(f"not a valid PDF: {path}") from exc
    except OSError as exc:
        raise InputError(f"cannot read input {path}") from exc
    return len(writer.pages) - before, encrypted


def _input_closer(
    stream: BinaryIO, path: Path
) -> Callable[
    [type[BaseException] | None, BaseException | None, TracebackType | None], bool
]:
    """Build an ExitStack callback that closes ``stream`` for ``path``."""

    def close(
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        # The exception passing through the stack wins; a close failure becomes a note.
        try:
            stream.close()
        except OSError as close_error:
            if exc is None:
                raise InputError(f"cannot close input {path}") from close_error
            exc.add_note(f"could not close input {path}: {close_error}")
        return False

    return close


def _decrypt(reader: PdfReader, path: Path, password: str | None) -> None:
    """Try the supplied password first, then the empty user password."""
    if password is not None:
        if reader.decrypt(password) != PasswordType.NOT_DECRYPTED:
            return
    if reader.decrypt("") != PasswordType.NOT_DECRYPTED:
        return
    if password is None:
        raise InputError(f"{path} is encrypted; use --password-prompt")
    raise InputError(f"wrong password for {path}")


def _write_atomic(writer: PdfWriter, output: Path) -> Path:
    """Write ``writer`` to a fsynced temp file beside ``output``; return its path."""
    try:
        handle = NamedTemporaryFile(
            mode="wb",
            dir=output.parent,
            prefix=_TEMP_PREFIX,
            suffix=_TEMP_SUFFIX,
            delete=False,
        )
    except OSError as exc:
        raise OutputError(f"cannot create temporary file in {output.parent}") from exc
    temp = Path(handle.name)
    try:
        try:
            with handle:
                try:
                    writer.write(handle)
                except PyPdfError as exc:
                    raise InputError(
                        "could not read input data while writing output"
                    ) from exc
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise OutputError(f"could not write output {output}") from exc
    except BaseException as exc:
        _discard_temp(temp, exc)
        raise
    return temp


def _discard_temp(temp: Path, active: BaseException) -> None:
    """Unlink the owned temp; if denied, annotate the in-flight ``active``."""
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        if isinstance(active, InputError | OutputError):
            active.args = (f"{active} (temporary file left at {temp})",)
        else:
            active.add_note(f"temporary file left at {temp}")
