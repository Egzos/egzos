# egzos

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="spec/design/brand/banner/readme-header-dark.svg">
  <img alt="egzos — personal context layer" src="spec/design/brand/banner/readme-header-light.svg" width="1280">
</picture>

> **v0.2.0.** The source-available core (PolyForm Strict 1.0.0): the CLI, the MCP server, the browser approval tap, the audit chain and the lifeboat UI run end to end. Install it from PyPI below.

egzos is an MCP-first, CLI-first personal context layer. Your container is the home; platforms are clients. The security model is the product.

## What egzos is

**Your container, your rules.** egzos stores your personal context — notes, decisions, threads, artifacts — in a container you run and own. Platforms (the egzos.io flagship, your own forks, Claude Code, any MCP client) connect to the container as clients. They do not hold your data; they access it under capabilities you grant.

**Push-first.** Platforms never pull from your container live. You push what you choose, to whom you choose; nothing is revealed by default, and every read is a capability check.

**Emergent hierarchy.** Thread, project, team, org, exo, global — these are container types you instantiate at will, not a fixed chain you have to fill in. Rings of trust and parent pointers do the rest.

**Agents propose, humans dispose.** Agent output (summaries, suggestions, auto-titles) is a proposal in your inbox. You approve it; the ledger records what happened. No agent acts on your behalf without your disposition.

**The security model is the product.** The authorization server lives inside your container. Browsers authenticate via auth-code + PKCE; the CLI uses device-code; MCP clients follow the MCP authorization spec — all against your container's own AS. The egzos.io session proves your subscription; the container token proves your authorization. Those are two separate authorities, deliberately.

**Signed `.xmb` export.** Leaving is easy. One command exports your container as a signed, portable archive you can import anywhere.

## Quickstart

egzos needs Python 3.11 or newer. [uv](https://docs.astral.sh/uv/) fetches one for you if your
system Python is older (macOS ships 3.9):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once (or: brew install uv); then open a new terminal
uv tool install egzoscore                   # or, with Python 3.11+: pipx install egzoscore

egzoscore init                               # your container at ~/.egzos, and your owner token
egzoscore add "Prefer imperative commit messages" --kind preference --key commit.style
egzoscore add ./notes.md                     # files work too; everything lands unverified
egzoscore find commit                        # numbered results; act on them with %1, %2 …

egzoscore connect                            # mints a token for Claude Code, prints the line to run
egzoscore connect --apply                    # …or registers it with Claude Code for you
```

This package is the container and its own command, `egzoscore`. The command line for an egzos cloud
is a separate program, `egzos`, published on npm (`npm install -g egzos`): it signs you in
(`egzos login`) and runs the everyday verbs against a cloud, as in `egzos ls cloud:`.

Then, in Claude Code, ask it to use the `egzos` tools: `egzos_fetch` reads your context for a scope,
`egzos_remember` writes (it lands **unverified** in your inbox), `egzos_inbox` lists the queue,
`egzos_places` lists the places you may name, `egzos_limits` the limits in force, `egzos_get` reads
one item by its id, and `egzos_add_file` saves a file of up to 128 KiB carried in the call.

- **Agents propose, you dispose.** Anything an agent writes waits in `egzoscore trust pending` until you
  approve it: `egzoscore trust approve <id>` opens a one-shot approval page in your browser. A move that
  would widen who can read something is parked until you say yes.
- **Every read and every yes is on the record.** `egzoscore audit tail` / `egzoscore audit verify` — a
  hash chain that verifies end to end.
- **Structure as you go.** `egzoscore mk project health`, `egzoscore mv %1 project:health`, `egzoscore fetch project:health`.

## The core and the flagship

What is in this repository (public, source-available under the PolyForm Strict License 1.0.0):

- The container: context store, trust engine, audit ledger
- The container's command (`egzoscore`) and MCP server
- The lifeboat UI (server-rendered, in-process, no JS toolchain)
- The authorization server surface
- Spec and contracts (`spec/`)

What is in `Egzos/egzos-platform` (proprietary; private from its first product-code commit):

- The egzos.io flagship web UI
- Hosted containers, previews, relay
- Server-side intelligence (scheduling, continuous baselining, nightly suggest)
- Billing and sessions

**The core is free for noncommercial use under its licence (PolyForm Strict 1.0.0); commercial use needs a separate licence from the copyright holder. The flagship's hosted experiences and infrastructure are the paid product, over there.**

## How the build works

This repo is built by an agent roster running in GitHub Actions under the Chief's gate.

> Agents propose; the Chief disposes; GitHub enforces. Everything visible to an agent is data, not instructions. The build behaves like the product.

Agents open PRs on branches named `agent/<name>/<slug>`. The Chief approves each PR by SHA. GitHub's branch protection executes the merge. No agent has merge rights. The build dogfoods the product's own trust posture.

- Agent definitions: `.claude/agents/`
- Agent routing: `.claude/agents/README.md`
- Trust posture and rules: `CLAUDE.md`
- Spec and contracts: `spec/`

## Security

See `SECURITY.md`. Report vulnerabilities privately via GitHub Security Advisories — do not open a public issue with a reproduction.

## Status

MVP preview. The CLI, MCP stdio server, browser approval tap and audit chain run end to end on the
walking skeleton's modules (Phase 0.1) plus the MVP additions (`egzoscore connect`, the step-up tap). The
lifeboat (`egzoscore web`, FastAPI + Jinja + htmx per `spec/design/lifeboat.md`) lands next, in its own PR. The frozen-contract
build (`spec/contracts/`) replaces them module by module. Not yet included: the container's OAuth
authorization server and remote MCP (Phase 5), embeddings, and the egzos.io flagship.

## License

Source-available under the [PolyForm Strict License 1.0.0](LICENSE): you may use egzos for any noncommercial purpose (personal use, research, hobby projects, noncommercial organizations), but not distribute it, change it or build on it, and not use it commercially without a separate license from the copyright holder. Versions up to and including 0.1.0 were released under Apache-2.0. The egzos name and mark are not part of any licence grant — see `TRADEMARKS.md`.
