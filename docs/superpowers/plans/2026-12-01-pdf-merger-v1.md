# PDF Merger V1 Implementation Plan

> **For agentic workers:** Junior implements these tasks in order, using test-first steps and the per-task checks below. Do not commit or push, create branches, open PRs, or post remotely. The final task is the Ms. Minchin QA gate. This document authorizes no implementation during the planning session.

**Size:** LARGE: CLI contract plus core logic, a runtime dependency, output-writing semantics, packaging, and multiple acceptance criteria.

**Goal:** Deliver a free Python command-line tool that merges two or more PDFs in argument order and installs as `pdf-merger`.

**Architecture:** Use a src-layout package with an argparse reporting boundary, typed domain exceptions, and an importable merge function that never prints or exits. Use pypdf with its crypto extra and same-directory temporary output followed by flush, fsync, close, and `os.replace`; the safety limits below must not be represented as stronger guarantees. Reject pikepdf for v1 because of its C++/qpdf binary dependency; do not reconsider the settled library or layout during implementation.

**Tech Stack:** Python >=3.12, uv, argparse/getpass/pathlib/tempfile/os from the standard library, `pypdf[crypto]`, pytest, ruff, mypy, uv_build. Task 1 verifies available dependency versions through uv resolution rather than copying unverified version pins.

**Spec:** The user's 2026-12-01 chat specification, reproduced as executable contracts and acceptance checks below. "V1" means this feature scope; retain package version `0.1.0`, not an unrequested release bump.

## Context Health

- Original planning baseline: hello-world `main.py`, empty `README.md`, scaffold `pyproject.toml` with Python >=3.12 and no dependencies, scripts, or build system; no `src/`, `tests/`, or `uv.lock`; the plan directory was empty. Git reported no commits yet on `master`. Revision baseline: this plan now exists and remains untracked alongside the scaffold, including `.gitignore`. Preserve all unrelated files and work.
- Contrary to the supplied current-state note, `.github/agents/project-context/pdf-merger-architecture.md` exists. Its target layout and Integration Playbook support the files below. Its library/framework decisions are still open and its suggested entry point targets `cli:main`; the explicit chat decisions supersede those provisional choices with pypdf, argparse, and `cli:entry`.
- The architecture map needs refreshing before it is relied upon as a complete implemented-system reference. After implementation, request user approval to invoke `update-pdf-merger-architecture-context` to refresh the existing map (or create it if absent then). This is deliberately outside this plan's tasks; do not edit `.github/**` while executing them.
- Sasori was unavailable in the planning session. Direct file reads verified the scaffold instead. There are no existing core signatures, fixture helpers, or relationship graph to reuse.

## Verified API Decisions

Documentation checked on 2026-12-01:

- [pypdf installation](https://pypdf.readthedocs.io/en/stable/user/installation.html): install with `uv add "pypdf[crypto]"`; Task 1 records the actually resolved version and generated lower bound, not an assumed release from documentation. uv records resolved runtime/dev versions in its generated lockfile.
- [Merging](https://pypdf.readthedocs.io/en/stable/user/merging-pdfs.html) and [PdfWriter](https://pypdf.readthedocs.io/en/stable/modules/PdfWriter.html): use `PdfWriter.append(reader, import_outline=False)` and `writer.write(binary_stream)`, never deprecated `PdfMerger`. Create a fresh reader for each positional occurrence, including duplicates. Keep source streams/readers alive through serialization using context-managed ownership; close them before replacing output.
- [Encryption](https://pypdf.readthedocs.io/en/stable/user/encryption-decryption.html), [PdfWriter](https://pypdf.readthedocs.io/en/stable/modules/PdfWriter.html), and [PdfReader](https://pypdf.readthedocs.io/en/stable/modules/PdfReader.html): the crypto extra supplies AES support. `reader.decrypt(password)` returns `PasswordType.NOT_DECRYPTED` (0) on failure; either nonzero password-match result is success. `is_encrypted` remains true after decryption. Verified fixture keywords: `writer.encrypt(user_password="", owner_password="owner", algorithm="AES-256")` for a permissions-only input; never encrypt merged output. Try a supplied password first, then the empty password if absent or unsuccessful.
- [pypdf errors](https://pypdf.readthedocs.io/en/stable/modules/errors.html): `ParseError` and `LimitReachedError` derive from `PyPdfError`, not necessarily `PdfReadError`. Map `PyPdfError` at the input and serialization boundaries as specified below; always let `DependencyError` propagate.
- [uv build backend](https://docs.astral.sh/uv/concepts/build-backend/): choose `uv_build` because it directly supports this conventional pure-Python src layout without extra backend-specific package discovery. Task 1 resolves it with `uv add --dev uv_build`, verifies its installed version, and derives the bounded `[build-system].requires` range from that version; use `build-backend = "uv_build"`. For a resolved 0.x.y version, use `>=0.x.y,<0.(x+1)` with actual numeric values, following uv's minor-version compatibility policy. Keep the backend out of runtime dependencies; hatchling would work but adds no needed capability here.
- [argparse](https://docs.python.org/3.12/library/argparse.html): parser errors normally exit and may echo supplied arguments. Adapt them in `cli.py` so `main(argv)` returns a code, errors start with `error:`, and parse diagnostics cannot disclose a password. Help and version retain successful parser actions.
- [getpass](https://docs.python.org/3.12/library/getpass.html): getpass can fall back to echoed input with `GetPassWarning`. Promote that warning to an exception inside a local warnings context so the fallback never reads a password with echo enabled.

## Global Constraints

### CLI And Exit Contract

```text
pdf-merger merge FILE FILE [FILE ...] -o OUTPUT [--force] [--password PASSWORD | --password-prompt]
pdf-merger --version
```

- Input order is preserved; duplicate paths are intentional and counted separately. At least two inputs are required. Only `.pdf` suffixes, compared case-insensitively, are accepted for inputs and output. `-o/--output` is required. No format flags, tool-side glob/directory expansion, or extension/plugin framework.
- `--force` permits replacing an existing output only; it never permits modifying an input. Existing output aliases of any input must be rejected using resolved paths and, when output exists, `os.path.samefile` for existing inputs. Do not normalize away or deduplicate positional occurrences.
- The output parent must already be a directory. Never create parents. Directories used as output are output errors even with `--force`; directories supplied as inputs are input errors.
- Password flags are mutually exclusive. One supplied password is tried first on every encrypted input, is ignored for unencrypted inputs, and is never printed or logged. Distinguish `None` (absent) from `""` (explicitly supplied empty password).
- For each encrypted input, try the supplied password first if present; if it returns `NOT_DECRYPTED`, or no password was supplied, try `""`. Accept permissions-only PDFs that open with an empty user password. If still `NOT_DECRYPTED`, raise `InputError`: no supplied password means a filename plus `use --password-prompt` hint; a supplied password means `wrong password for <file>`, never including the password. Every encrypted input, including an empty-user-password input, sets `any_encrypted=True`.
- Output is always unencrypted. After successful publication only, if any input was encrypted, emit exactly `warning: encrypted input detected; merged output is unencrypted.` plus newline to stderr. No such warning on a failed merge.
- Success stdout is exactly `Merged {files_merged} files ({pages} pages) into {output}` plus newline, using the supplied output Path representation. No other success stdout. Expected failures have empty stdout and one stderr line `error: {message}`. CLI help/version are exceptions to the merge-success format.
- Exit codes: 0 success/help/version; 2 usage (parser failures, fewer than two inputs, invalid suffix, conflicting password flags); 3 input (missing, non-file, unreadable, invalid/corrupt PDF, missing/wrong decryption password); 4 output (existing without force, input alias, missing parent, permissions, write/publication failure).
- `main(argv: list[str] | None = None) -> int` returns these codes without `SystemExit`, including usage/help/version. Only `entry() -> None` calls `sys.exit(main())`; `__main__.py` invokes `entry()` under its main guard. Unexpected exceptions propagate instead of being converted to codes 2/3/4.

### Core And Safety Contract

- `merge_pdfs(inputs: Sequence[Path], output: Path, *, overwrite: bool = False, password: str | None = None) -> MergeResult` is typed, importable, and has filesystem effects but no terminal effects. "Pure core" means free of CLI/reporting concerns, not a mathematically pure function.
- `MergeResult` is a frozen dataclass with `files_merged: int`, `pages: int`, and `any_encrypted: bool`. Domain errors are `PdfMergerError(Exception)`, `UsageError(PdfMergerError)`, `InputError(PdfMergerError)`, and `OutputError(PdfMergerError)`; inherited `Exception(message)`/`str(error)` carries the user-facing message, with no redundant message field.
- CLI owns count/suffix validation through `_validate_merge_usage(inputs: Sequence[Path], output: Path) -> None`, raising `UsageError`. Keep allowed input suffixes in one `frozenset({".pdf"})` in `cli.py`; output's PDF restriction stays separate. Direct core callers must supply at least two PDF paths; the core independently enforces all filesystem and data-safety checks.
- Core preflights output before reading PDF content: resolve identities, verify the parent, reject input aliases, reject non-file destinations, then enforce overwrite permission. Preserve positional input order during subsequent regular-file/open/read checks. An input-resolution failure maps to `InputError`; an output-resolution, destination-stat, or samefile-check failure maps to `OutputError`. Tests of individual failures must otherwise supply valid paths so mixed-error precedence is unambiguous.
- Resolve paths only for identity checks, also using `os.path.samefile` when the destination and input targets exist. Perform this safety check once, before inputs are read. Publish with `os.replace(temp, output)` on the output path as given, never its resolved target; create the temp in `output.parent`. Use `os.path.lexists(output)` for overwrite permission so dangling links also require `--force`. With force, an output symlink to an unrelated file becomes a regular file and its old target is unchanged. A symlink pointing to an input is rejected even with force. Do not add a pre-publication identity re-check.
- Use `PdfReader(source_stream, strict=True)` for deterministic invalid-file rejection rather than relying on repair behavior. Do not claim all malformed files are recoverable or sandboxed. Use a fresh unencrypted writer and append all pages with `import_outline=False`; there are no outline preservation guarantees.
- Catch `OSError` at the operation boundary: input opens/reads become `InputError`; temp creation, write, flush/fsync, close, and replace become `OutputError`. Map any `pypdf.errors.PyPdfError` while opening/parsing, decrypting, or appending an input to `InputError` naming that input, except `pypdf.errors.DependencyError`, which propagates unchanged. Inside `writer.write`, map `PyPdfError` except `DependencyError` to `InputError("could not read input data while writing output")`; clean the temp and preserve the prior output. Do not use broad `except Exception` or map all `ValueError`, dependency errors, or programming errors to expected failures.
- Use context-managed sources and writer, retaining input streams through `writer.write` to avoid lazy-object lifetime bugs. Open inputs through `open` referenced in `pdf_merger.merger` so tests can wrap that symbol and record handles. Duplicate arguments receive separate readers. Close inputs and temp handles before publication, particularly on Windows. This uses handles proportional to the number of inputs; v1 promises no unbounded-input scalability.
- Create a unique temp file in `output.parent`, with prefix `.pdf-merger-` and suffix `.pdf`, using `NamedTemporaryFile(delete=False)` with explicit ownership. Write, flush, fsync, close, release input/writer resources, then `os.replace(temp, output)` without rechecking identity. Never delete or truncate the old destination first. Do not perform further fallible filesystem work after successful replacement.
- On any Python exception before publication, close owned handles and attempt to unlink only the temp path owned by this invocation. Preserve inputs and the prior output byte-for-byte within the settled concurrency limits. Cleanup runs in `finally` even for unexpected exceptions; it must not mask the original exception. If deletion is denied, expected errors retain their original message with ` (temporary file left at {temp})` appended; unexpected exceptions are re-raised unchanged with `exc.add_note(...)` naming the temp path. Use the active exception (for example via `sys.exception()` in cleanup) without a broad exception handler. Cleanup is guaranteed for Python exceptions when deletion is permitted, not process kill, power loss, or denied deletion.
- `os.replace` cannot atomically implement "replace only if still absent". Concurrent destination modification between the single preflight and replacement is a known v1 limitation, outside scope; do not claim protection against concurrently changed directories/files or symlinks.
- Secrets must not reach diagnostics, log records, or traceback text for expected errors. Never format raw argument lists, passwords, or third-party exception messages into user errors. The CLI does not configure logging, mute pypdf, change root logging, or permanently suppress process-wide warnings.

### Scope And Quality

- No images/Office input, page ranges, compression, output encryption, GUI, format flags, internal globbing, or outline/bookmark fidelity guarantees. Images are phase 2 only. PDF merging is not sanitization or malware removal.
- Keep Python >=3.12, version 0.1.0, and a single version source: `__version__ = importlib.metadata.version("pdf-merger")`. Installation through uv is a prerequisite; do not hide broken packaging with a fallback version or sys.path hacks.
- Use `uv add "pypdf[crypto]"`, `uv add --dev pytest ruff mypy`, and `uv add --dev uv_build` during implementation. Verify actual pypdf and uv_build versions before recording dependency constraints. `uv.lock` is generated by uv, not hand-written. Runtime dependencies must not include test tools or the build backend.
- Configure ruff with line-length 88, target-version `py312`, and lint selection `E`, `F`, `I`, `UP`, `B`. Configure mypy with Python 3.12, `strict = true`, and files `src`; no blanket ignores or disabled checks. Configure pytest discovery at `tests`.
- Every task ends with all four commands: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`. Exit 0 is required for each; formatting failures require actual formatting, not weakening configuration. No skipped/deleted tests to get green, except the explicit Windows symlink-creation capability skips in Task 3. Tests asserting future functionality are introduced only in their owning task.
- The bare scaffold cannot pass these checks before tooling/tests/src exist. Task 1 bootstraps the test runner first, records its initial missing-package failure, then establishes the first green baseline. Afterward every task preserves it.

## File Map

Paths below either exist today or follow the architecture map's target layout and Integration Playbook (including dependency-generated `uv.lock`). No additional modules are needed.

| Path | Action | Responsibility |
|---|---|---|
| `.gitignore` | Create or extend | Preserve existing entries; ignore environment, distribution and tool caches |
| `pyproject.toml` | Modify | Dependencies, build backend, script, description, tool configuration; version authority |
| `uv.lock` | Generate/update | uv-resolved runtime/build project environment and dev dependency versions |
| `src/pdf_merger/__init__.py` | Create | Expose installed distribution version |
| `src/pdf_merger/errors.py` | Create | Typed usage/input/output domain exceptions |
| `src/pdf_merger/merger.py` | Create | MergeResult, safe merge, decryption, atomic publication |
| `src/pdf_merger/cli.py` | Create | Parser, usage validation, secure prompt, all terminal output, exit mapping |
| `src/pdf_merger/__main__.py` | Create | Module execution via entry wrapper |
| `tests/conftest.py` | Create | Generated PDF fixtures, never committed binary PDFs |
| `tests/test_merger.py` | Create | Domain, page order, password, file-safety and injected-failure tests |
| `tests/test_cli.py` | Create | Argument, output, prompt, exit-code, module and installed-command tests |
| `main.py` | Delete in Task 5 | Remove hello-world scaffold after replacement entry point works |
| `README.md` | Modify | User installation, PowerShell examples, safety and exit-code documentation |

## Review Focus

1. Alias bypass or destructive overwrite: relative paths, symlinks, hard links and forced output aliases; Task 3 `test_output_aliases_are_rejected` and `test_output_symlink_policy` cover replacing links without modifying their old targets. Concurrent destination mutation is out of scope.
2. Partial writes or Windows-open handles: write/fsync/replace failures, lazy input errors, resource close ordering, cleanup denial; Task 3 `test_atomic_failure_preserves_files`, `test_input_error_during_write`, `test_handles_closed_before_replace`, `test_cleanup_failure_is_reported`, and `test_unexpected_exception_propagates_and_cleans_temp`.
3. Secrets and silent security downgrade: parser errors, wrong/absent/empty passwords, getpass fallback, unencrypted result; Tasks 4 and 6 encryption/prompt tests.
4. Accidental deduplication or lazy data loss: distinct page dimensions and nonblank content streams, repeated inputs; Task 2 `test_merge_order_and_counts`, `test_duplicate_input`, and `test_content_survives_serialization`.
5. False packaging success from source-tree imports: installed metadata, module execution, console exit propagation outside repository cwd; Task 7 `test_installed_entry_point` and `test_module_version`.

## Task Overview

| # | Task | Depends on | Parallel-safe | Files |
|---|---|---|---|---|
| 1 | Packaging foundation and error contracts | None | No | `.gitignore`, `pyproject.toml`, `uv.lock`, `src/pdf_merger/__init__.py`, `src/pdf_merger/errors.py`, `tests/test_merger.py` |
| 2 | Ordered merge with guarded atomic publication | 1 | No | `src/pdf_merger/merger.py`, `tests/conftest.py`, `tests/test_merger.py` |
| 3 | Input failures and atomic-safety fault injection | 2 | No: shared core/tests | `src/pdf_merger/merger.py`, `tests/conftest.py`, `tests/test_merger.py` |
| 4 | Encrypted input support | 3 | No: shared core/tests | `src/pdf_merger/merger.py`, `tests/conftest.py`, `tests/test_merger.py` |
| 5 | CLI contract and executable entry points | 4 | No | `src/pdf_merger/cli.py`, `src/pdf_merger/__main__.py`, `pyproject.toml`, `uv.lock`, `main.py` (delete), `tests/test_cli.py` |
| 6 | Secure password prompting and diagnostic privacy | 5 | No: shared CLI/tests | `src/pdf_merger/cli.py`, `tests/test_cli.py` |
| 7 | Installation verification and user documentation | 6 | README drafting may run alongside 2-6; integrate after 6 | `README.md`, `tests/test_cli.py` |
| 8 | Aggregate verification and Ms. Minchin QA gate | 1-7 | No | Review all above; fix only files implicated by findings |

---

### Task 1: Packaging Foundation And Error Contracts

**Files:** Create or extend `.gitignore`; modify `pyproject.toml`; generate `uv.lock`; create `src/pdf_merger/__init__.py`, `src/pdf_merger/errors.py`, `tests/test_merger.py`.

**Interfaces:** Consumes the existing project name/version/Python floor. Produces `__version__: str` and `PdfMergerError`, `UsageError`, `InputError`, `OutputError`, all instantiated with `message: str` through inherited Exception initialization.

- [x] Bootstrap dev tools with `uv add --dev pytest ruff mypy` before enabling an unpopulated src-layout build. Add `test_distribution_version_matches_project` (installed metadata, package version, and TOML project version all equal `0.1.0`) and parametrized `test_domain_error_contract` (correct base type and preserved `str(error)`).
- [x] Run `uv run pytest tests/test_merger.py -k "distribution_version or domain_error"`; expect FAIL because the package does not exist, not because pytest is unavailable.
- [x] Before enabling the build backend, run `uv add "pypdf[crypto]"` and `uv add --dev uv_build`. Verify actual installed versions with `uv run python -c "from importlib.metadata import version; print('pypdf', version('pypdf')); print('uv_build', version('uv_build'))"` and the generated `uv.lock`; retain this evidence. Use uv's generated pypdf lower bound and derive the backend's bounded build requirement from the verified version as above, never hard-coded unverified pins.
- [x] Create or extend `.gitignore` to cover `.venv/`, `dist/`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, and `.ruff_cache/`; preserve every existing entry. Verify coverage with `git check-ignore --no-index .venv/probe dist/probe __pycache__/probe .pytest_cache/probe .mypy_cache/probe .ruff_cache/probe`; expect all six paths.
- [x] Create the package/version module and exceptions, enable the verified uv_build backend, set description to `Merge PDF files safely from the command line.`, and configure pytest/ruff/mypy exactly as above. Defer the console-script declaration until Task 5 supplies its target. Synchronize with `uv sync`.
- [x] Rerun `uv run pytest tests/test_merger.py -k "distribution_version or domain_error"`; expect PASS. Verify installed metadata works without a fallback.
- [x] Run all four per-task checks; expect exit 0. Acceptance: importable package and domain contract, reproducible dependency metadata, no executable placeholder CLI and no changes to the unrelated scaffold beyond project setup.

### Task 2: Ordered Merge With Guarded Atomic Publication

**Files:** Create `src/pdf_merger/merger.py`, `tests/conftest.py`; modify `tests/test_merger.py`.

**Interfaces:** Consumes Task 1 errors. Produces frozen `MergeResult(files_merged: int, pages: int, any_encrypted: bool)` and the exact `merge_pdfs` signature in Global Constraints. Internal helpers: `_validate_output(inputs: Sequence[Path], output: Path, *, overwrite: bool) -> Path` checks identities once and returns the output path as given, not its resolved target; `_write_atomic(writer: PdfWriter, output: Path) -> Path` creates its temp in `output.parent`, writes/flushes/fsyncs/closes and returns the owned temp path without publishing. `merge_pdfs` owns final cleanup and publication; `_write_atomic` removes its temp if it fails before returning. Both owners apply the same cleanup-failure reporting contract.

- [x] Add a typed `make_pdf` fixture whose callable signature is `(name: str, widths: Sequence[float], *, password: str | None = None) -> Path`; use height 200 and generate pages under `tmp_path`. Add `test_merge_order_and_counts` with widths `[100, 110]` followed by `[120]`, asserting three output pages, exact width order, `MergeResult(2, 3, False)`, unencrypted output, unchanged inputs, and no core stdout/stderr.
- [x] Add `test_duplicate_input` for inputs `[first, second, first]`, expecting repeated pages and `files_merged == 3`; add `test_content_survives_serialization`: create a `pypdf.generic.DecodedStreamObject`, call `set_data(b"BT /F1 12 Tf (x) Tj ET")`, and assign it to the generated page's `NameObject("/Contents")`. Serialize the fixture, merge, reopen the output, and compare the page's `get_contents().get_data()` with those exact bytes. Add basic guards: `test_existing_output_requires_force`, `test_force_replaces_output`, `test_output_is_input_even_with_force`, `test_missing_output_parent`.
- [x] Run `uv run pytest tests/test_merger.py -k "merge_order or duplicate_input or content_survives or existing_output or force_replaces or output_is_input or missing_output_parent"`; expect FAIL because `merge_pdfs` is absent.
- [x] Implement the core and helpers using the specified preflight, fresh readers, append order, context-managed resource lifetimes, and temp-write/publication sequence. Start with unencrypted input behavior; the public password parameter remains in its final signature and encryption support is completed in Task 4. Never publish a partial result. Ensure helper ownership covers exceptions both before and after a temp path returns.
- [x] Rerun the same focused command; expect PASS, including byte-identical prior output after refused replacement and no leftover `.pdf-merger-*.pdf` files.
- [x] Run all four per-task checks; expect exit 0. Acceptance: successful ordered merge and basic non-destructive output behavior work before CLI wiring.

### Task 3: Input Failures And Atomic-Safety Fault Injection

**Files:** Modify `src/pdf_merger/merger.py`, `tests/conftest.py`, `tests/test_merger.py`.

**Interfaces:** Consumes Task 2 core and helpers unchanged; produces documented `InputError`/`OutputError` behavior without changing public signatures. Fault injection targets the symbols used by `pdf_merger.merger`, not unrelated global operations.

- [x] Add parametrized `test_invalid_input` for missing paths, a directory named `folder.pdf`, unreadable input (injected PermissionError rather than chmod), empty PDF, junk bytes, and a truncated generated PDF. Require `InputError`, filename in the message, unchanged input/old-output bytes, and no published output for a fresh destination. Add `test_output_directory_and_permissions` for an output directory, parent that is a file, and denied temp creation.
- [x] Add `test_output_aliases_are_rejected` for relative/absolute spellings, symlink aliases, and hard-link aliases, always with overwrite enabled. Use real links where supported; on Windows, catch `OSError` only around symlink creation and call `pytest.skip` with the capability reason when creation is not permitted. Keep non-symlink cases independent so they still execute. For unavailable hard links use deterministic `samefile` fault injection. Exercise samefile lookup failure as an output error.
- [x] Add parametrized `test_output_symlink_policy`: (a) force on a link to an unrelated file publishes a regular file at the link path, with the old target unchanged; (b) the same link without force raises `OutputError`; (c) a link to an input with force raises `OutputError`; (d) a dangling link without force raises `OutputError`, while force replaces it with a regular file and does not create its old target. Record the temp creator's `dir` argument as `output.parent` and replacement destination as the path given. Apply the same Windows symlink-creation `OSError` skip rule.
- [x] Add parametrized `test_input_pypdf_errors` injecting `ParseError` and `LimitReachedError` during reader construction and append; require `InputError` naming the offending input. Add `test_dependency_error_propagates` injecting `DependencyError` at those boundaries and inside `writer.write`; require the original exception, unchanged prior output, and no temp when deletion is allowed. Task 4 extends both tests to decryption.
- [x] Add `test_input_error_during_write` injecting `PyPdfError`, `ParseError`, and `LimitReachedError` after partial serialization; require exactly `InputError("could not read input data while writing output")`, temp cleanup, and unchanged prior output/input bytes. Also cover an initially absent destination.
- [x] Add parametrized `test_atomic_failure_preserves_files` for partial `PdfWriter.write` plus OSError, flush, fsync, close, and `os.replace` failures, each with absent and pre-existing destinations. Include `PermissionError` from `os.replace`, expecting `OutputError`, prior output intact, and no temp left (CLI exit 4 is checked in Task 5). Assert exact before/after directory inventory, unchanged prior destination/input bytes, and no owned temp remaining. Do not delete unrelated pre-existing files with matching temp prefixes.
- [x] Add `test_handles_closed_before_replace`: wrap `open` referenced in `pdf_merger.merger` (install the wrapper in that module) and its `NamedTemporaryFile` creator, delegating to the originals while recording all returned source/temp handles. The `os.replace` spy asserts every recorded handle is `.closed`, asserts the supplied output path, then delegates to the real replacement.
- [x] Add `test_unexpected_exception_propagates_and_cleans_temp` injecting RuntimeError during serialization, parametrized for successful and denied unlink: require the identical exception object and original message, unchanged prior output, and cleanup attempted. Successful unlink leaves no temp; denied unlink leaves the owned temp and adds an `exc.__notes__` entry naming that path without wrapping or replacing the exception. Add `test_cleanup_failure_is_reported` for denied unlink after expected OSError and PyPdfError write failures: preserve the domain error type and exact original message, appending only ` (temporary file left at {temp})`; preserve the old output and assert the temp remains.
- [x] Run `uv run pytest tests/test_merger.py -k "invalid_input or output_directory or output_aliases or symlink or input_pypdf_errors or dependency_error or input_error_during_write or atomic_failure or handles_closed or unexpected_exception or cleanup_failure"`; expect at least the newly unimplemented failure behavior to FAIL. Tests already covered by Task 2 may pass; do not break working code merely to force red.
- [x] Add only the missing narrow error conversions, single-preflight symlink handling, and cleanup handling. Never wrap the entire core in a catch-all returning an expected error; do not add identity rechecks. Rerun the same command; expect PASS, allowing only documented Windows symlink capability skips.
- [x] Run all four per-task checks; expect exit 0. Acceptance: deterministic failure coverage, correctly classified errors, and Windows-safe handle ordering, with limitations recorded rather than hidden.

### Task 4: Encrypted Input Support

**Files:** Modify `src/pdf_merger/merger.py`, `tests/conftest.py`, `tests/test_merger.py`.

**Interfaces:** Consumes the existing optional password and fixture parameter. Produces accurate `MergeResult.any_encrypted` and input errors for failed decryption; no new public API.

- [x] Extend `make_pdf` to generate AES-256 encryption when password is not None, using `writer.encrypt(user_password=password, owner_password="owner", algorithm="AES-256")`; specifically `password=""` generates the permissions-only fixture. Add `test_encrypted_input_requires_password` (real nonempty user password and absent supplied password; hint only after empty fallback fails), `test_encrypted_input_wrong_password`, `test_encrypted_input_correct_password`, `test_empty_password_is_supplied` (empty supplied password succeeds for permissions-only input but reports `wrong password for <file>` rather than an absent-password hint for a real-password input), and `test_unencrypted_inputs_ignore_password`. Test encrypted inputs in more than one argument position and a mix of encrypted/unencrypted files.
- [x] Add `test_empty_user_password_without_password`: permissions-only input merges with `password=None`, sets `any_encrypted=True`, and yields unencrypted output. Add `test_one_password_for_all_encrypted_inputs`: matching real passwords succeed; differing real passwords fail on the named file without publishing or replacing output; a mixed permissions-only/real-password set succeeds with the real password. Add `test_encrypted_input_decrypt_order` wrapping decrypt to verify supplied-first then empty-on-failure, empty-only when absent, and no fallback after supplied-password success.
- [x] Extend `test_input_pypdf_errors` with injected `ParseError` and `LimitReachedError` from decrypt, requiring `InputError` naming that input; extend `test_dependency_error_propagates` with decrypt, requiring unchanged propagation and preserved files.
- [x] Run `uv run pytest tests/test_merger.py -k "encrypted_input or empty_password or empty_user_password or unencrypted_inputs or one_password or input_pypdf_errors or dependency_error"`; expect new decryption success/contract tests to FAIL.
- [x] Before page access, save encryption status and set `any_encrypted` for every encrypted reader. If a password was supplied, try it first; if absent or the result is `PasswordType.NOT_DECRYPTED`, try `""`. If still not decrypted, raise the absent-password hint or supplied-password error defined above. Append only successfully decrypted content and count pages afterward. Do not use the post-decryption `is_encrypted` flag as a success test and do not encrypt the writer.
- [x] Rerun the focused command; expect PASS. Successful encrypted merges preserve page order, set `any_encrypted=True`, and reopen without a password with `is_encrypted=False`; expected error messages contain no sentinel password. The core remains silent.
- [x] Run all four per-task checks; expect exit 0. Acceptance: real AES fixtures prove crypto is installed and decryption failure never partially publishes output.

### Task 5: CLI Contract And Executable Entry Points

**Files:** Create `src/pdf_merger/cli.py`, `src/pdf_merger/__main__.py`, `tests/test_cli.py`; modify `pyproject.toml` and uv-generated `uv.lock` as needed; delete `main.py` only after its replacement is verified.

**Interfaces:** Consumes `merge_pdfs`, `MergeResult`, domain errors, and `__version__`. Produces `main(argv: list[str] | None = None) -> int`, `entry() -> None`, `_build_parser() -> argparse.ArgumentParser`, and `_validate_merge_usage(inputs: Sequence[Path], output: Path) -> None`.

- [x] Add `test_cli_merge_success` asserting code 0 and exact stdout using generated PDFs; `test_cli_usage_errors` covers no subcommand, zero/one input, missing output, unknown option/command, non-PDF input/output, and unknown format flags. Require code 2, empty stdout, one `error:` stderr line, and no exception from `main`.
- [x] Add `test_cli_suffix_case_and_duplicate_order` for uppercase/mixed-case `.PDF` and repeated inputs. Add `test_cli_input_exit_codes` for missing, directory, unreadable, corrupt, serialization-time PyPdfError, and real-password encrypted inputs with missing/wrong passwords, asserting code 3 and the specified message/filename/hint. Add `test_cli_output_exit_codes` for exists without force, alias even with force, missing parent, injected write failure, and injected `PermissionError` from `os.replace`, asserting code 4, preserved prior output, and no temp. Verify `--force` actually replaces a distinct existing output.
- [x] Add `test_cli_password_argument_and_warning` for a correct password, permissions-only input without a password, and a mixed permissions-only/real-password set with `--password`: exact success line plus exactly one unencrypted-output warning in every successful encrypted case, none on failure. Add `test_cli_unexpected_exception_propagates`, `test_cli_help_and_version`, and `test_entry_propagates_exit_code`; monkeypatch `main` only in the last test and assert entry's SystemExit code for 0, 2, 3, and 4.
- [x] Run `uv run pytest tests/test_cli.py -k "cli_ or entry_propagates"`; expect FAIL because the CLI is absent.
- [x] Implement argparse with `prog="pdf-merger"`, required `merge` subcommand, positional `files` using `nargs="+"` and Path conversion, required `-o/--output`, `--force`, and `--password`. Use a small private ArgumentParser subclass overriding `error(message: str) -> NoReturn` to raise `UsageError("invalid arguments; use --help")`, rather than repeating arbitrary user tokens. Use it for subparsers too. Set `allow_abbrev=False`.
- [x] Use `_validate_merge_usage` after parsing for count and suffix errors with descriptive fixed text. Catch UsageError/InputError/OutputError only at the CLI boundary and print once. Catch SystemExit only around argparse help/version parsing, converting its normal integer status to a return value; do not catch SystemExit from arbitrary core code. Add top-level `--version` output `pdf-merger {__version__}`. Do not configure logging.
- [x] Add `entry()` and `__main__.py`, declare `[project.scripts] pdf-merger = "pdf_merger.cli:entry"`, run `uv sync`, and verify `uv run pdf-merger --version` and `uv run python -m pdf_merger --version` both print `pdf-merger 0.1.0` and exit 0. Delete the hello-world `main.py` now that replacement entry points work. Prompt support is the next slice, not an advertised stub in this one.
- [x] Rerun the focused command; expect PASS. Run all four per-task checks; expect exit 0. Acceptance: every specified exit-code family and non-interactive merge flow is usable from the real command.

### Task 6: Secure Password Prompting And Diagnostic Privacy

**Files:** Modify `src/pdf_merger/cli.py`, `tests/test_cli.py`.

**Interfaces:** Keeps public CLI signatures. Adds `_read_password() -> str`, which securely prompts once or raises UsageError; adds `--password-prompt` in an argparse mutually exclusive group with `--password`.

- [x] Add `test_password_prompt` monkeypatching `pdf_merger.cli.getpass.getpass` to return a sentinel; merge AES input, assert the prompt is called exactly once, output is unencrypted, and warning/success text matches Task 5. Add `test_password_flags_mutually_exclusive` requiring return 2 before prompting or invoking the core.
- [x] Add `test_password_never_in_diagnostics` for successful/wrong-password merges, conflicting flags, missing values, and malformed invocations with both `--password VALUE` and `--password=VALUE`. Inspect stdout, stderr, and caplog; the sentinel must never appear, and no parsed Namespace or argv is logged.
- [x] Add `test_prompt_refuses_echo_fallback` whose fake getpass raises GetPassWarning before its fallback read and asserts no fallback read occurred. Add `test_prompt_eof` and `test_prompt_empty_password`; secure input unavailable or EOF becomes return 2 with `error: secure password input unavailable`, no core call, and no echoed password. Empty returned passwords remain supplied passwords: permissions-only input succeeds with the warning; real-password input returns 3 with `wrong password for <file>`, not the absent-password hint. Leave KeyboardInterrupt outside domain mappings rather than inventing a new v1 exit code.
- [x] Run `uv run pytest tests/test_cli.py -k "password or prompt"`; expect the new prompt behavior to FAIL.
- [x] Implement the mutually exclusive flags, prompt only after usage validation, use a local `warnings.catch_warnings` with GetPassWarning promoted to error, and pass one password to the core. Catch only GetPassWarning and EOFError for secure-input-unavailable handling; never implement an echoed fallback. Rerun the same command; expect PASS.
- [x] Run all four per-task checks; expect exit 0. Acceptance: secure prompting works under monkeypatch, insecure fallback fails closed, explicit empty passwords work, and expected-error reporting does not disclose secrets.

### Task 7: Installation Verification And User Documentation

**Files:** Modify `README.md`, `tests/test_cli.py`. Build outputs and isolated install directories are disposable artifacts, not new source files.

**Interfaces:** Consumes the installed `pdf-merger` script and `python -m pdf_merger`; documents the settled public interface, not internal helpers.

- [x] Add `test_module_version` using `subprocess.run([sys.executable, "-m", "pdf_merger", "--version"], ...)` from `tmp_path` with a copied environment that does not inject repository PYTHONPATH; assert exit 0, exact version stdout, empty stderr. Add `test_installed_entry_point` resolving the script from the current interpreter's scripts directory (including `.exe` on Windows), then invoke it outside the repository for version, successful merge of generated PDFs, and usage/input/output failures. Assert process return codes 0/2/3/4 and exact output rules; do not use shell=True.
- [x] Run `uv run pytest tests/test_cli.py -k "module_version or installed_entry_point"`. These are acceptance tests for existing packaging and may already PASS; if they fail, repair the Task 5 packaging boundary before proceeding rather than adding source-path workarounds.
- [x] Write README sections for purpose, Python/uv prerequisites, local checkout installation `uv tool install .`, development setup `uv sync`, command syntax, and PowerShell-friendly examples using quoted paths with spaces. Include a normal merge, `--force`, preferred `--password-prompt`, `--password` with an explicitly fake placeholder, top-level version, and `uv run python -m pdf_merger --version` for development.
- [x] Document argument order/duplicates, count/suffix restrictions, output parent requirements, existing-output behavior, aliases, atomic publication and the Settled Safety Limits, unencrypted output plus warning (including permissions-only PDFs), empty-user-password fallback, no internal glob expansion, the complete 0/2/3/4 table, and no traceback for expected errors. Explicitly document that `--force` replaces an output symlink itself with a regular file without changing its old target, dangling links also need force, and input aliases are always rejected. List known limitations: concurrent destination modification between preflight and `os.replace` is out of v1 scope; temp cleanup covers Python exceptions when deletion is permitted, not kill/power loss/denied deletion; Ctrl+C at the password prompt prints a traceback; `strict=True` may reject damaged PDFs that other readers repair. Warn that `--password` can remain in shell history and be visible in process arguments; recommend `--password-prompt`. State images are phase 2 and list the v1 exclusions. Do not imply PDF sanitization or an unchosen project license.
- [x] During implementation, run `uv build`, then verify `uv tool install .` with `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` set to fresh disposable locations (restore their prior values afterward). Invoke that isolated installed command explicitly for version and one merge outside the repository. This tests the user's installation path without replacing a globally installed tool. Retain the stdout/exit results for QA, not the generated PDFs or artifacts.
- [x] Rerun `uv run pytest tests/test_cli.py -k "module_version or installed_entry_point"`; expect PASS. Run all four per-task checks; expect exit 0. Acceptance: built/installable package works without cwd-dependent imports, and every advertised README command/exit code is implemented. No global installation changes without user consent.

### Task 8: Aggregate Verification And Ms. Minchin QA Gate

**Files:** Review every changed file in Tasks 1-7 and this plan. Modify only implementation/test/docs files required by specific findings; no unrelated cleanup.

**Interfaces:** Consumes the complete diff, task acceptance evidence, installation smoke results, and the Settled Safety Limits. Produces Ms. Minchin's READY verdict or an honest blocked/NOT READY report, not a release or push.

- [x] Confirm every task checkbox and every row in Review Focus has evidence, no binaries/secrets entered source files, no skips/suppressions weakened the checks beyond the explicit Windows symlink capability allowance, and no unapproved scope changes occurred. Recheck that output guarantees in README match the agreed limits.
- [x] Run `uv run pytest`; require exit 0 with all runnable tests passing, including the failure-injection matrix and subprocess tests; report any Windows symlink capability skips explicitly.
- [x] Run `uv run ruff check .`; require exit 0.
- [x] Run `uv run ruff format --check .`; require exit 0.
- [x] Run `uv run mypy src`; require exit 0 without blanket ignores.
- [ ] Invoke Ms. Minchin with the implementation baseline, changed-file list, intended v1 behavior, all acceptance criteria in this plan, verification outputs, and the installation evidence. Because this repository initially has no commits, explicitly report that there is no base ref and provide the original scaffold baseline plus all new/untracked files; do not fabricate a commit or create one for review. If a real baseline exists when implementation begins, record and supply that instead.
- [ ] Address findings within scope, rerun focused tests and all four checks, then invoke Ms. Minchin again until READY. If that subagent or any required check is unavailable, stop with the exact blocker and do not claim QA passed. No commits, pushes, branches, or remote posts follow this gate.

## Settled Safety Limits

1. **Concurrent destination changes:** Concurrent destination modification between the single check before reading inputs and `os.replace` is out of v1 scope, a known limitation. Replacement can overwrite a destination created after preflight even without force. Do not add a pre-publication identity re-check or claim an unconditional no-clobber guarantee.
2. **Best-effort temp cleanup:** Cleanup is guaranteed for Python exceptions when deletion is permitted, not process kill, power loss, or denied deletion. Preserve the prior output on failures before publication within the concurrency limit and attempt owned-temp cleanup. Denied deletion appends ` (temporary file left at {temp})` to expected errors; unexpected exceptions retain identity/message and gain an `exc.add_note(...)` naming the path. File fsync plus replacement does not promise directory-entry crash durability on every filesystem.
3. **Output symlinks:** Publish with `os.replace(temp, output)` on the path as given, with the temp in `output.parent`. `os.path.lexists(output)` requires force for any existing entry, including a dangling link. Force replaces a link to an unrelated file with a regular file, leaving the old target unchanged; resolved-path and `os.path.samefile` identity checks still reject a link to an input even with force.

All product and safety decisions are settled. Argparse, pypdf, src layout, password behavior, exit-code families, exclusions, uv_build, metadata-derived versioning, strict PDF parsing, and the secure-prompt-unavailable usage error remain in force.

## Critique Log

Single revision round applying all Obito findings and the architect rulings; no decisions reopened.

| # | Applied / Rebutted | Note |
|---|---|---|
| 1 | Applied | Supplied-path symlink replacement, lexists overwrite check, input-alias rejection, four Task 3 cases, Windows capability skips, and Task 7 documentation. |
| 2 | Applied | Settled Safety Limits replace questions; Task 2 confirmation, Task Overview safety dependency, and Task 8 caller-decision requirement removed. |
| 3 | Applied | One preflight only; removed the destination-change recheck/test and documented concurrency as a known limitation. |
| 4 | Applied | Input-boundary PyPdfError mapping excludes DependencyError; injected ParseError/LimitReachedError and dependency propagation cases in Tasks 3-4. |
| 5 | Applied | Serialization PyPdfError maps to the exact InputError message; Task 3 test checks cleanup and prior-output preservation. |
| 6 | Applied | Supplied-first/empty-fallback decryption, verified permissions-only AES fixture keywords, mixed-password CLI coverage, and warning for every encrypted input. |
| 7 | Applied | Exact expected-error cleanup suffix and unchanged unexpected exception with temp-path note, tested for successful/denied cleanup. |
| 8 | Applied | Module-local open and temp-creator wrappers record handles; replace spy checks closure; PermissionError covered in core and CLI exit 4 tests. |
| 9 | Applied | Every pytest -k expression uses double quotes. |
| 10 | Applied | Concrete DecodedStreamObject fixture and exact reopened content-byte assertion. |
| 11 | Applied | Removed logger muting and its restoration test; CLI does not configure logging. |
| Additional observations | Applied | README covers prompt Ctrl+C traceback, strict parsing, and concurrency; Task 1 preserves/extends ignores and verifies pypdf/uv_build versions through uv add. |

## Plan Self-Check

- All requested behaviors map to Tasks 1-7, with aggregate checks and Ms. Minchin last.
- File paths follow the verified tree, target layout, and Integration Playbook. No architecture-map edits or refresh task is included; the separately approved post-implementation refresh is noted in Context Health.
- Public names and fields are consistent across task boundaries; the core owns filesystem safety, the CLI owns usage validation/reporting, and entry alone exits.
- Checkboxes describe tests before their owning changes; each task supplies a focused command and the four mandatory completion checks. Packaging acceptance tests are allowed to start green rather than manufacturing a failure.
- Revision self-check: all eleven findings and additional observations are mapped above; contracts, helpers, task dependencies, test names, quoting, and README requirements agree. No blocking questions remain; Ms. Minchin remains the final implementation task.
- No implementation, tests, dependencies, or runtime checks were executed by the planner. No source/config files were changed, and nothing was committed or pushed.
