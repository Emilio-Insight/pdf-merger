import argparse
import getpass
import sys
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from pdf_merger import __version__
from pdf_merger.errors import InputError, OutputError, PdfMergerError, UsageError
from pdf_merger.merger import merge_pdfs

_INPUT_SUFFIXES = frozenset({".pdf"})
_OUTPUT_SUFFIX = ".pdf"
_ENCRYPTED_WARNING = "warning: encrypted input detected; merged output is unencrypted."


class _Parser(argparse.ArgumentParser):
    """Raises UsageError instead of exiting, without echoing user tokens."""

    def error(self, message: str) -> NoReturn:
        raise UsageError("invalid arguments; use --help")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="pdf-merger",
        description="Merge PDF files safely from the command line.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version", action="version", version=f"pdf-merger {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    merge = subparsers.add_parser(
        "merge",
        help="merge two or more PDF files in the order given",
        allow_abbrev=False,
    )
    merge.add_argument("files", nargs="+", type=Path, metavar="FILE")
    merge.add_argument("-o", "--output", required=True, type=Path, metavar="OUTPUT")
    merge.add_argument(
        "--force", action="store_true", help="replace OUTPUT if it already exists"
    )
    passwords = merge.add_mutually_exclusive_group()
    passwords.add_argument(
        "--password",
        metavar="PASSWORD",
        help="password for encrypted inputs (visible in shell history; "
        "prefer --password-prompt)",
    )
    passwords.add_argument(
        "--password-prompt",
        action="store_true",
        help="read the password for encrypted inputs from a secure prompt",
    )
    return parser


def _read_password() -> str:
    """Prompt once without echo; never fall back to an echoed read."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Password: ")
    except (getpass.GetPassWarning, EOFError) as exc:
        raise UsageError("secure password input unavailable") from exc


def _validate_merge_usage(inputs: Sequence[Path], output: Path) -> None:
    if len(inputs) < 2:
        raise UsageError("at least two input files are required")
    for path in inputs:
        if path.suffix.lower() not in _INPUT_SUFFIXES:
            raise UsageError(f"input must be a .pdf file: {path}")
    if output.suffix.lower() != _OUTPUT_SUFFIX:
        raise UsageError(f"output must be a .pdf file: {output}")


def _exit_code(error: PdfMergerError) -> int:
    if isinstance(error, UsageError):
        return 2
    if isinstance(error, InputError):
        return 3
    if isinstance(error, OutputError):
        return 4
    raise error


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        try:
            args = parser.parse_args(argv)
        except SystemExit as exit_request:
            code = exit_request.code
            return code if isinstance(code, int) else 0
        files: list[Path] = args.files
        output: Path = args.output
        _validate_merge_usage(files, output)
        password: str | None = args.password
        if args.password_prompt:
            password = _read_password()
        result = merge_pdfs(files, output, overwrite=args.force, password=password)
    except PdfMergerError as error:
        print(f"error: {error}", file=sys.stderr)
        return _exit_code(error)

    print(f"Merged {result.files_merged} files ({result.pages} pages) into {output}")
    if result.any_encrypted:
        print(_ENCRYPTED_WARNING, file=sys.stderr)
    return 0


def entry() -> None:
    sys.exit(main())
