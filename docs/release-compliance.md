# Release compliance

The repository gate is credential-free and does not contact a deployment. `just check` verifies
formatting, linting, types, tests and coverage, both promoted producer contracts, the public-content
boundary, immutable automation, package construction and installation, MIT metadata, complete
Git and worktree secret scans, and version consistency. `just audit` is deliberately outside
that credential-free gate because it adds the current network-backed Python vulnerability audit.
The root [recipe reference](../README.md#development) distinguishes validation, local mutation,
operator observation, and the stateful broker peek.

Before it builds, `just release-dry-run` scans every reachable commit with `just hygiene --history`;
the one reviewed exception is listed in `.publication-hygiene-allowlist`.

`just release-dry-run` creates the wheel and source distribution plus SHA-256 checksums, a
CycloneDX SBOM, third-party notices, and provenance containing the exact source revision. It does
not upload a package, create a tag, or change repository settings.

The first-party package is MIT licensed. The release gate verifies the tracked license and package
metadata, then inventories runtime and development dependency licenses with `pip-licenses`.
Dependency vulnerabilities are evaluated from the locked graph with `pip-audit` before a release
is approved.

The CI caller pins the public `groovemap-music/automation` workflow to an immutable commit and runs
one `required` job graph for every author, including Dependabot. It runs on pull requests, pushes
to `main`, a weekly schedule, and manual dispatch. Dependabot updates both the locked Python graph
and workflow action pins; no Renovate workflow is active. Pushing a `v*` tag starts the separate
`Release` workflow, which pins its own reusable workflow and is configured with `just check` and
`just release-dry-run` as its validation and release commands.

Publication remains a separate infrastructure decision. A reviewed green commit, successful
hosted CI, a backed-up source-history rehearsal, and explicit operator approval are required before
any history cutover or visibility change. Release tags and packages require their own approval.

## First release and the changelog start

The repository has no tag, so Commitizen would otherwise build the first changelog from the whole
inherited monorepo history. `changelog_start_rev` in `pyproject.toml` bounds it to the extraction
commit, `15be6ff42338d0895ef2f4b6c55b661a6da2f0e8` (`feat: establish operations toolkit
repository`): `just bump-preview` and `just bump` list only changes made after it, and
`tests/test_changelog_start.py` fails if an older commit appears.

At the first release, the operator tags that commit `v0.1.0`, which records the version the
project files already declare:

```sh
git tag -a v0.1.0 15be6ff42338d0895ef2f4b6c55b661a6da2f0e8
```

Tagging is a release step and needs operator approval; no tool here creates the tag. After that
tag exists, remove `changelog_start_rev` (Commitizen then starts from the latest tag). If the
history cutover rewrites commits, update the SHA here and in `pyproject.toml` to the rewritten
extraction commit before tagging.
