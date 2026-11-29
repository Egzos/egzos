<p align="center">
  <img alt="egzos. The Unified OS for all of your agentic workflows." src="https://raw.githubusercontent.com/Egzos/egzos/main/docs/assets/readme-header.svg" width="100%">
</p>

<p align="center">
  <a href="https://egzos.io">egzos.io</a> · <a href="https://egzos.io/#demo">Demo</a> · <a href="https://www.npmjs.com/package/egzos">Cloud command line</a> · <a href="https://github.com/Egzos/egzos/tree/main/spec/contracts">Contracts</a> · <a href="https://github.com/Egzos/egzos/blob/main/CHANGELOG.md">Changelog</a> · <a href="https://github.com/Egzos/egzos/blob/main/SECURITY.md">Security</a>
</p>

<p align="center">
  <a href="https://pypi.org/project/egzoscore/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/egzoscore?style=flat-square&color=0E2A47"></a>
  <a href="https://pypi.org/project/egzoscore/"><img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-0E2A47?style=flat-square"></a>
  <a href="https://github.com/Egzos/egzos/blob/main/LICENSE"><img alt="License: PolyForm Strict 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Strict%201.0.0-0E2A47?style=flat-square"></a>
  <a href="https://github.com/Egzos/egzos/actions/workflows/tests.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/Egzos/egzos/tests.yml?branch=main&label=tests&style=flat-square"></a>
</p>

**All of your memories, at your fingertips, or your agents', whichever you decide.**

egzos is an MCP-first, CLI-first personal context layer. Your files, notes and rules live in your own container, on your machines and in your cloud. Agents connect over MCP, locals over the shell, and a move or copy that lets someone new see something asks you first.

It is for people who work with AI agents, such as coding assistants, and want those agents to read and add to their notes, preferences and rules.

This repository is the core: the container itself (a database and a folder that hold your items), its command `egzoscore`, and its MCP server (MCP, the Model Context Protocol, is the common way for AI agents to call tools). It is source-available under the PolyForm Strict License 1.0.0, free to read, run and check for noncommercial use, and it is not open source (see [License](https://github.com/Egzos/egzos#license)).

## Quickstart

egzoscore needs Python 3.11 or newer and runs on macOS and Linux. [uv](https://docs.astral.sh/uv/) fetches a suitable Python for you if your system one is older (macOS ships 3.9).

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once (or: brew install uv); then open a new terminal
uv tool install egzoscore                         # or, with Python 3.11+: pipx install egzoscore

egzoscore init                                    # your container at ~/.egzos, and your owner token (the key with every right in it)
printf '# Notes\nCommit messages: imperative mood, under 72 characters.\n' > notes.md
egzoscore add ./notes.md                          # a file; it lands unverified until you promote it
egzoscore add "Prefer imperative commit messages" --kind preference --key commit.style
egzoscore find commit                             # numbered results, newest first
```

`find` numbers what it found, so later commands can name a result by its number until the next `find`:

```text
%1   preference unverified user:self/inbox:inbox/thread:Prefer imperative commit messages  “Prefer imperative commit messages”
%2   artifact   unverified user:self/inbox:inbox/thread:Notes  “Notes”
```

Make a place of your own, move the preference into it, and read the place the way an agent would:

```bash
egzoscore mk project health
egzoscore mv %1 project:health
egzoscore fetch project:health
```

```text
scope user:self/project:health
chain: user:self/project:health [serve-unverified] → user:self [verified-only] → global [verified-only]
  01M8JRSB9A9FFXKVDZRA4GMRJD  preference unverified @user:self/project:health key=commit.style
      “Prefer imperative commit messages”
```

The chain is this place and every place above it, innermost first. A project serves items you have not yet verified (rules excepted: they are served only once verified); your personal root and `global` serve only verified ones.

```bash
egzoscore trust pending                           # what waits for you to promote it
egzoscore trust approve %2                        # promote one (mark it verified, a person-only act): a one-time confirm page opens in your browser
egzoscore audit verify                            # walk the record of everything above
```

## Use it from an agent

Agents reach the container over MCP. Run this in a terminal (it will not print its secret into a pipe or a script):

```bash
egzoscore connect                                 # mints a client token for Claude Code, prints the line that registers it
egzoscore connect --apply                         # or registers it for you
```

`connect` mints a client token for Claude Code, its default client, with the role contributor unless you pass `--role` (a contributor may read and write new items, nothing more), and prints the `claude mcp add` line that registers `egzoscore serve --mcp` as an MCP server. The server refuses to run on your owner token, so an agent never holds yours. Any other MCP client that can start a local command works the same way: `egzoscore token create --client my-agent --role contributor` prints a token, and `egzoscore serve --mcp` reads it from `EGZOS_TOKEN`.

The agent then has these tools. Version 0.2.0, the current release, serves three:

- `egzos_fetch` reads your context for a place: the chain of places above it and the items the token may see.
- `egzos_remember` writes a new item. It lands unverified, in the inbox or a place you name, until you promote it.
- `egzos_inbox` lists what was captured and not yet placed or promoted.

On the main branch, in the next release, eight more:

- Read: `egzos_places` lists the places the agent may use, `egzos_get` reads one item by its id, and `egzos_limits` reports the limits in force.
- Write: `egzos_add_file` saves a file of up to 128 KiB carried in the call.
- Large files: `egzos_upload_open`, `egzos_upload_address`, `egzos_upload_finish` and `egzos_upload_discard` move a file of up to 100 MiB through a one-time upload address. They work only when the container names a public address (`identity.origin`); a fresh local container names none, so through `egzoscore connect` the agent saves files with `egzos_add_file`, up to 128 KiB.

## What is inside

<p align="center">
  <img alt="Inside the core: the container, six capabilities, one door, the ledger, the confirm." src="https://raw.githubusercontent.com/Egzos/egzos/main/docs/assets/inside.svg" width="100%">
</p>

**The container.** Everything lives in places: threads, projects, teams, orgs and exos (a branch beside your org tree that inherits nothing from it), which you make when you need them (`egzoscore mk`); your personal root, the inbox and `global` come with every container. A place holds items of seven kinds: memories, preferences, rules, skills, files (kind `artifact`), integrations and aliases, stored in a SQLite file and a folder under `~/.egzos`. A container can instead keep its state in Postgres (`EGZOS_DATABASE_URL`, extra `egzoscore[postgres]`) and, beside Postgres, its files in an S3-compatible store (extra `egzoscore[objects]`).

**Six capabilities.** A token carries capabilities, not a role name: `fetch` (read), `remember` (write new items), `organize` (move and structure), `publish` (ask to widen who can see), `curate` (quarantine) and `admin` (tokens, settings and making the higher places). Promoting an item and saying yes to a widening are for a person only: no token can do them, an admin token included.

**One door.** The command `egzoscore`, MCP over stdio (`egzoscore serve --mcp`) and over HTTP at `/mcp`, the REST door (an HTTP interface) at `/v1/` (`egzoscore serve --http`), and the lifeboat, a local web page for search, items and the pending queue (`egzoscore web`) served on 127.0.0.1 only, all reach the same container and check the same capabilities. `egzoscore serve --mcp` refuses your owner token, and the lifeboat takes only yours. At the REST door, a place that does not exist, one the token does not cover and one it may not act on all get the same answer, `404 {"error":"not_found"}`, so a refusal does not reveal what exists.

**The ledger.** Every read, write, move, approval and denial is an entry in a hash chain, and `egzoscore audit tail` shows the latest ones. `egzoscore audit verify` walks the chain from its first entry and fails at the first break; the chain is hashed, not signed.

**The confirm.** Anything that would let someone new see an item waits for your yes. On your own machine, such a move is parked as a proposal, and `egzoscore trust approve` opens a one-time page on 127.0.0.1 with a two-step confirm button. At the HTTP door the yes is Face ID, Touch ID or Windows Hello, from a passkey registered there; a plain button is offered only to a person who has registered none, and only while the setting `confirm.allow_button` is on.

## The core and egzos.io

In this repository:

- The container: the store, the trust rules and the ledger.
- The command `egzoscore`, the MCP server, the REST door and the lifeboat.
- The contracts in [spec/contracts](https://github.com/Egzos/egzos/tree/main/spec/contracts): written specifications of how the container behaves, which the code is checked against.

[egzos.io](https://egzos.io) is the hosted product: the app and hosted containers. It is kept in a private repository.

The command line for your egzos cloud (an egzos container hosted for you) is a separate program, `egzos`, under the MIT licence. Install it with `npm install -g egzos` ([npm page](https://www.npmjs.com/package/egzos)); it signs you in with `egzos login` and works against a cloud, as in `egzos ls cloud:`. (`egzos` on PyPI is this package's old name; install `egzoscore` from PyPI and `egzos` from npm.)

## Status

egzos is early software. The latest release is [0.2.0 on PyPI](https://pypi.org/project/egzoscore/). The main branch is ahead of the release; the [changelog](https://github.com/Egzos/egzos/blob/main/CHANGELOG.md) lists what is new there. Not built yet: export and import of a container, sync between places, and semantic search (search today matches the text you type anywhere in an item, not its meaning).

## How it is built

egzos is written with AI agents, under one maintainer. A change can merge only when five required checks pass: the test suite, a path-ownership check, a review against the contracts, a design review of changes to the interface, and an adversarial security review of changes marked as touching security, which also sweeps main every night. The contracts in [spec/contracts](https://github.com/Egzos/egzos/tree/main/spec/contracts) are what the code is checked against. See [CONTRIBUTING.md](https://github.com/Egzos/egzos/blob/main/CONTRIBUTING.md).

## Security

Report a vulnerability privately at https://github.com/Egzos/egzos/security/advisories/new, never in a public issue. See [SECURITY.md](https://github.com/Egzos/egzos/blob/main/SECURITY.md).

## License

The core is licensed under the [PolyForm Strict License 1.0.0](https://github.com/Egzos/egzos/blob/main/LICENSE).

In short: you may use egzos for any noncommercial purpose (personal use, research, hobby projects, noncommercial organizations), but not distribute it, change it or build on it, and not use it commercially without a separate licence from the copyright holder. For a commercial licence, [open an issue](https://github.com/Egzos/egzos/issues/new/choose). Versions up to and including 0.1.0 were released under Apache-2.0.

The egzos name and marks are not part of any licence grant; see [TRADEMARKS.md](https://github.com/Egzos/egzos/blob/main/TRADEMARKS.md).
