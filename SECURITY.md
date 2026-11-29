# Security Policy

## Reporting a vulnerability

Report it privately, through a GitHub security advisory:
https://github.com/Egzos/egzos/security/advisories/new

Never open a public issue or pull request about a weakness that is not yet fixed. This repository is public, so anything posted there can be read by everyone before a fix exists.

A useful report says which version or commit you tested, what you did, what happened, and what an attacker gains. A short script or list of steps that shows the problem helps most.

## What happens next

1. The maintainer reviews every report and answers you in the advisory itself. Questions and discussion stay there, in private.
2. If the report is confirmed, the maintainer fixes it. You may be asked to check the fix.
3. The maintainer decides when to publish the advisory. When it is published, you are credited unless you ask not to be named.

## Supported versions

Only the latest release is supported: the newest version of `egzoscore` on [PyPI](https://pypi.org/project/egzoscore/). Fixes are made on the `main` branch and ship in the next release; older releases get no fixes. If you install from PyPI, upgrade when a new release comes out.

## Scope

In scope:

- The container: the store for items and files, the trust rules that decide who may see what, and the audit chain.
- The `egzoscore` command and all of its subcommands.
- The MCP server (the Model Context Protocol server that agents connect to), over stdio and over HTTP at `/mcp`.
- The REST door: the HTTP interface under `/v1/` that `egzoscore serve --http` opens.
- Sign-in: how the container checks sign-in tokens from the identity provider it is linked to, the grants that say who may do what there, and the confirm step that guards changes such as granting access: a Face ID, Touch ID or Windows Hello check, or, for a person with no registered key and only where the container's settings allow it, a confirm button.
- The local web page that `egzoscore web` opens on your own machine.

The `egzos` command line, published on npm, is a separate program with its own repository, which is not public yet. Until it is, report its weaknesses here.

## No bounty

There is no bug bounty program. Findings cannot be paid for, but reporters are credited when the advisory is published.
