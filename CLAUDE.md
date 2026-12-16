# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Both pip and uv work. Don't introduce anything that requires uv.

```bash
python -m pip install -e . --group dev   # install (pip 25.1+; a local venv/ exists)
pytest                              # full suite
pytest tests/test_plan.py::TestBuildPlan -v   # single class/test
ruff check . && ruff format .       # lint and format
python tests/gen_filter_golden.py   # regenerate filter goldens (needs rclone)
python -m build                     # sdist + wheel
```

Docs are Sphinx under `docs/` (built by Read the Docs).
CI (`.github/workflows/test.yml`) runs `ruff check` and `ruff format --check`, then `pytest` on Ubuntu, macOS and Windows with Python 3.11–3.14, so keep path handling portable. One more job runs `pytest` on the oldest supported `globus-sdk`; update its pin when changing the minimum in `pyproject.toml`. It uses pip, not uv. When changing supported Python versions, update the matrix, `requires-python` and the classifiers together. `publish.yml` publishes to PyPI on a `v*` tag.

All packaging metadata lives in `pyproject.toml` (PEP 621, setuptools); there is no `setup.cfg` or `requirements.txt`. The version is set there and read back as `__version__` via `importlib.metadata`. Runtime dependencies go in `[project] dependencies`, dev tools in `[dependency-groups] dev`. The package ships a `py.typed` marker.

## Architecture

A namespace package `educelab.globus` (src layout; `src/educelab/` must stay empty, with no `__init__.py`). The `el-globus` console script (`cli.py`, also `python -m educelab.globus`) dispatches to subcommands. Each subcommand is a pair of module functions, an optional `add_arguments(parser)` and a `run(args, parser)`, registered by name in `cli.py`'s `_COMMANDS`. The old `el-globus-config`/`-login`/`-cp` scripts remain in `[project.scripts]` as deprecated wrappers until 1.3.0: each module's `main()` calls `_cli.run_legacy()`, which warns and then runs the same `run()`. The exception is `el-globus-config`, whose old list/`--edit` behavior lives in `config.py`'s `_add_legacy_arguments`/`_run_legacy_config`. New subcommands should only be added to `el-globus`.

- `el-globus config` (interactive editor), `el-globus config check [--fix]` and `el-globus listendpoints` → `config.py`: reads and writes `~/.globuscp/config.toml` (named endpoints, each with a `uuid` and optional `basedir`). The interactive editor uses prompt-toolkit. `_read_config()` only requires tables of strings (so the editor can open an incomplete entry); `_load_config()`, behind the public accessors, also requires a `uuid` and returns endpoints sorted. Both raise `ConfigError`, which `_cli.run_command` turns into an error message and exit 1. `_save_config()` always writes the file sorted.
- `el-globus login` → `login.py`: a `globus_sdk` v4 `UserApp` with a JSON token store at `~/.globuscp/tokenstore.json`. `login(uuids)` returns a `TransferClient` after probing each endpoint. It handles consent and session/MFA requirements by logging in again with the extra auth params. Over SSH it falls back to a headless (no-browser) flow. Its notices and prompts go to stderr, so callers can keep stdout for results.
- `el-globus copy` → `cp/main.py`: argument parsing and wiring. It resolves `endpoint:path` against the endpoint's `basedir`, stats the source, then builds and submits one `TransferData` task and polls it for progress unless `--background` is set.
- `el-globus listtransfers`, `el-globus status <task-id>` and `el-globus cancel <task-id>...` → `transfers.py`: list the user's `ACTIVE` and `INACTIVE` transfer tasks (one line each on stdout), show one task (finished or not), and cancel tasks by ID. All call `login([])` so offline endpoints don't matter.

All entry points call `_cli.setup_logging()`, which configures the `educelab.globus` logger. `_cli.run_command()` reports login (`AuthAPIError`, or a login that did not finish) and connection (`NetworkError`) errors and exits 1, so subcommands only catch those to continue or add context. Logs go to stderr. Dry-run output, `listtransfers` and `status` output, and the bare task ID from `copy --parsable` go to stdout.

### Filtering (`cp/filters.py`, `cp/plan.py`)

`--filter`, `--include`, `--exclude`, their `-from` variants and `--files-from` implement **rclone filter semantics exactly** (https://rclone.org/filtering/). Any deviation must be documented in `docs/cli.rst`. Unsupported rclone flags must raise an error rather than be silently ignored.

- `filters.py` compiles rclone rules into a matcher. It also does split analysis: `Filter.subtree_rules()` classifies each rule below a directory as never, always, basename-only or path-dependent.
- `plan.py` uses a hybrid execution model. It walks the source with paged `operation_ls` (`ls_all`), going only as deep as the filter needs. Subtrees where only basename rules apply become recursive items, and those rules are sent to Globus as server-side `filter_rules`. Everything else is listed and submitted file by file. Constraints:
  - Everything goes into one transfer task.
  - Globus allows at most 20 filter rules, and they apply to the whole task. A subtree is delegated only if its rule list matches the first delegated subtree's.
  - First-match-wins order must give the same result whether a rule runs on the client or on Globus.
  - Globus creates the parents of transferred items, but `operation_mkdir` is not recursive. `mkdir_p` creates only walked directories that no item would create (so empty traversed directories still exist at the destination, unlike in rclone).

### Tests

- pytest runs with `--import-mode=importlib` against the installed package (do an editable install first). `tests/` is on `pythonpath`, so tests import helpers like `filter_helpers` directly. `tests/filter_helpers.py` provides an in-memory `FakeTransferClient` (`operation_ls` with paging and the `filter` param, and `operation_mkdir`).
- Golden tests: `tests/data/filter_cases.json` holds a fixture tree plus rule sets. `filter_golden.json` is rclone's real output for them. To add a case, edit `filter_cases.json` and regenerate the goldens. CI doesn't need rclone.
- The split-equivalence test (`test_plan.py`) simulates Globus running a plan (recursive expansion, basename fnmatch, pruning of directories) and asserts the resulting file set equals the pure matcher's result for every golden case.
- Tests stub config/login with `monkeypatch` on module attributes (e.g. `config._cfg_path`, `educelab.globus.login`).

## Globus API behavior

Observed or verified Globus endpoint/API behavior (limits, error codes, what Globus does server-side) is recorded in `docs/developer/globus-behavior.md`, **not in code comments**. When code depends on a new Globus behavior, add it to that doc. Mark it *verified* with a date only if it was confirmed against real endpoints.
