# Contributing to egzos

Thank you for taking an interest in egzos. This page says what help the project can take today, and how to build and test it.

## Issues and security reports

Issues are welcome from anyone. Open one at https://github.com/Egzos/egzos/issues/new/choose and pick the bug report or the question form.

A security weakness never goes in a public issue. Report it privately as described in [SECURITY.md](SECURITY.md).

## Code changes

The code is published under the PolyForm Strict License 1.0.0, which lets you use it for noncommercial purposes but grants no right to change it or to distribute it. For that reason, pull requests from outside the project cannot be accepted without a written agreement with the maintainer first. If you have a change in mind, open an issue that describes it, and the maintainer will answer there.

## How the project is built

egzos is written with AI agents, under one maintainer. Every change to `main` goes through a pull request and must pass five automated checks: the test suite, a check of which paths the change may touch and how large it is, and three automated reviews.

## Running the tests

You need Python 3.11 or newer; check with `python3 --version`. On macOS the system Python is older, so install a newer one first (for example with Homebrew or uv).

```
git clone https://github.com/Egzos/egzos.git
cd egzos
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest
```

On macOS, some tests of the shell scripts under `.github/scripts` fail, because they need GNU `realpath`, which macOS does not ship; continuous integration runs on Linux, where they pass.

Continuous integration runs `ruff check .` and `pytest -q` on Linux under Python 3.12, then `pytest -q` again under Python 3.11. Both runs install the `postgres` extra, and a PostgreSQL 17 database runs beside them for the PostgreSQL cases. Those cases run only when `EGZOS_TEST_POSTGRES` names a database you can create schemas in, for example:

```
pip install -e ".[dev,postgres]"
EGZOS_TEST_POSTGRES=postgresql://postgres:password@localhost:5432/egzos pytest
```

## Conventions

Every Python file starts with these two lines (after the `#!` line, if it has one):

```
# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
```

The contracts under `spec/contracts/` describe the data shapes and interfaces the code must keep. They are frozen: they change only by a recorded decision, never as part of an unrelated change.

## License

Versions up to and including 0.1.0 were released under Apache-2.0; later versions are under the PolyForm Strict License 1.0.0 (see [LICENSE](LICENSE)). The egzos name and mark are not covered by any licence grant; see [TRADEMARKS.md](TRADEMARKS.md).
