class PdfMergerError(Exception):
    """Base class for expected, user-facing failures."""


class UsageError(PdfMergerError):
    """Invalid command-line usage."""


class InputError(PdfMergerError):
    """An input file is missing, unreadable, corrupt or cannot be decrypted."""


class OutputError(PdfMergerError):
    """The output cannot be safely written."""
