# Security Policy

## Reporting a vulnerability

Report it privately, through a GitHub security advisory:
https://github.com/Egzos/egzos/security/advisories/new

Never open a public issue, pull request or discussion about a weakness that is not yet fixed. This repository is public, so anything posted there can be read by everyone before a fix exists.

A useful report says which version or commit you tested, what you did, what happened, and what an attacker gains. A short script or list of steps that shows the problem helps most.

## What happens next

1. The maintainer reviews every report and answers you in the advisory itself. Questions and discussion stay there, in private.
2. If the report is confirmed, a fix is prepared in private. You may be asked to check it.
3. When the fix is released, the advisory is published, with credit to you unless you ask not to be named.

## Supported versions

Fixes go into the latest release. Today that is 0.2.x, published on PyPI as `egzoscore`. Older releases get no fixes.

The `main` branch may hold fixes that are not yet in a release. If you install from PyPI, upgrade when a new release comes out.

## Scope

In scope:

- The container: the store for items and files, the trust rules that decide who may see what, and the audit chain.
- The `egzoscore` command and all of its subcommands.
- The MCP server (the Model Context Protocol server that agents connect to), over stdio and over HTTP at `/mcp`.
- The REST door: the HTTP interface under `/v1/` that `egzoscore serve --http` opens.
- Sign-in: how the container checks sign-in tokens from the identity provider it is linked to, the grants that say who may do what there, and the confirm step (a Face ID, Touch ID or Windows Hello check) that guards changes such as granting access.
- The local web page that `egzoscore web` opens on your own machine.

Weaknesses in the `egzos` command line, the separate program for an egzos cloud, will go to its own repository once that repository is public. Until then, report them here.

## No bounty

There is no bug bounty program. Findings cannot be paid for, but reporters are credited in the published advisory.
