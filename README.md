# pdf-merger

Merge PDF files safely from the command line. Inputs are never modified, and the
output is written through a temporary file and then moved into place.

PDF input only in v1 (image support is planned for phase 2).

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)

## Install

From a checkout of this repository:

```powershell
uv tool install .
pdf-merger --version
```

For development:

```powershell
uv sync
uv run pdf-merger --version
uv run python -m pdf_merger --version
```

## Usage

```text
pdf-merger merge FILE FILE [FILE ...] -o OUTPUT [--force] [--password PASSWORD | --password-prompt]
pdf-merger --version
```

PowerShell examples (quote paths that contain spaces):

```powershell
# Merge in the order given
pdf-merger merge "Part 1.pdf" "Part 2.pdf" -o "Combined.pdf"

# Replace an existing output file
pdf-merger merge a.pdf b.pdf c.pdf -o merged.pdf --force

# Encrypted inputs: prefer the secure prompt
pdf-merger merge secret.pdf other.pdf -o merged.pdf --password-prompt

# Or pass a password directly (placeholder shown; see the warning below)
pdf-merger merge secret.pdf other.pdf -o merged.pdf --password "not-a-real-password"
```

### Rules

- At least two inputs are required. Order is preserved and the same file may be
  listed more than once; each occurrence is merged separately.
- Inputs and the output must have a `.pdf` suffix (case-insensitive).
- `-o/--output` is required. Its parent directory must already exist; it is never
  created. Globs and directories are not expanded by the tool.
- An existing output is refused unless `--force` is given. `--force` never allows
  an input to be overwritten: an output that is the same file as any input (by
  path, symlink or hard link) is always rejected.
- If the output path is a symbolic link, `--force` replaces the link itself with a
  regular file and leaves the old link target unchanged. A dangling link also
  needs `--force`.
- The output is written to a temporary file in the output directory and moved into
  place with an atomic replace, so a failed merge leaves any existing output intact.

### Encrypted PDFs

- `--password` and `--password-prompt` are mutually exclusive. The one password is
  tried first on every encrypted input; the empty password is then tried, so
  PDFs that only restrict permissions open without a password.
- The merged output is always **unencrypted**. When any input was encrypted, a
  warning is printed to stderr after a successful merge.
- `--password` can remain in your shell history and be visible in process
  arguments. Use `--password-prompt` instead where possible.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success, `--help` or `--version` |
| 2 | Usage error (bad arguments, fewer than two inputs, non-PDF suffix, conflicting password flags, secure prompt unavailable) |
| 3 | Input error (missing, unreadable, corrupt PDF, missing or wrong password) |
| 4 | Output error (exists without `--force`, same as an input, missing parent, permission or write failure) |

Expected errors print one `error: ...` line to stderr, with no traceback.

## Known limitations

- Another process changing the destination between the pre-merge check and the
  final replace is out of scope; the replace can overwrite a file created in
  that window.
- Temporary-file cleanup covers Python exceptions when deletion is permitted. It
  does not cover a killed process, power loss or denied deletion (the error then
  names the leftover file). Replacement does not promise directory-entry crash
  durability on every filesystem.
- Pressing Ctrl+C at the password prompt prints a traceback.
- Parsing is strict: a damaged PDF that other readers repair may be rejected.
- Bookmarks/outlines are not preserved.
- Merging is not sanitisation and does not remove malware or hidden content.
- Not in v1: images, Office files, page ranges, compression, output encryption,
  a GUI.

## Development

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src
```
