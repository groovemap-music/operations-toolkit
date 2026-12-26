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

The CI caller pins the public `groovemap-music/automation` workflow to an immutable commit, written
as `@<40 lowercase hex> # vX.Y.Z` so Dependabot can move it release by release, and runs
one `required` job graph for every author, including Dependabot. It runs on pull requests, pushes
to `main`, a weekly schedule, and manual dispatch. Dependabot updates both the locked Python graph
and workflow action pins; no Renovate workflow is active. Pushing a `v*` tag starts the separate
`Release` workflow, which pins its own reusable workflow and is configured with `just check` and
`just release-dry-run` as its validation and release commands.

## Automation pin

The commit comment is only a claim, so a caller-owned `Automation pin` job (a plain `runs-on` job
beside the reusable `required` job, with `contents: read`, no secrets, and only `actions/checkout`)
runs `scripts/verify_automation_pin.py` on every automation pin in `.github/workflows/*.yml`. It asks
`git ls-remote` for the tag in the comment, in the automation repository's own refs only, and requires
the commit the tag peels to (the `^{}` line for an annotated tag) to equal the pinned SHA. It never
resolves the SHA itself, which would also resolve fork commits. Parsing fails closed: any line naming
`groovemap-music/automation` that is not exactly `uses: ...@<40 lowercase hex> # vX.Y.Z`, any backslash
or bare CR in a workflow file, and any quoted, flow, anchored, or block `uses:` is an error.

`just hygiene --fetch` runs the same verification before it fetches or runs any automation code, and
the fetched script is only run once it carries a verified marker. `just check` stays offline and only
checks the pin's shape, so a Dependabot bump does not break it.

**Operator action:** add `Automation pin` to the required status checks in the repository ruleset for
`main`. Repository settings are not changed from this repository. `.github/CODEOWNERS` covers
`.github/workflows/` and the verifier.

Publication remains a separate infrastructure decision. A reviewed green commit, successful
hosted CI, a backed-up source-history rehearsal, and explicit operator approval are required before
any history cutover or visibility change. Release tags and packages require their own approval.

## First release and the changelog start

The repository has no tag, so Commitizen would otherwise build the first changelog from the whole
inherited monorepo history. `changelog_start_rev` in `pyproject.toml` bounds it to the extraction
commit, `15be6ff42338d0895ef2f4b6c55b661a6da2f0e8` (`feat: establish operations toolkit
repository`): `just bump-preview` and `just bump` list only changes made after it, and
`tests/test_changelog_start.py` fails if an older commit appears.

The first tag is `v0.1.0`, on its release commit (`chore(release): prepare v0.1.0`), not on the
extraction commit. That tag exists, but it has **no release artifacts**: its Release workflow run ended
in `startup_failure` before any job started, because the caller did not grant `packages: write`, which
the shared reusable release workflow requires. A tag is never moved, so the fix ships as **`v0.1.1`**.
Use `v0.1.1`, not `v0.1.0`, for release artifacts, checksums, SBOM and attestations. Its release commit
is `chore(release): prepare v0.1.1`, which follows the `fix(release)` commit that grants the permission:

```sh
git tag -a v0.1.1 <release-commit> -m "v0.1.1"
```

The dispatcher creates this tag after operator approval; no tool here creates it. Pushing a `v*` tag
starts the Release workflow, which runs `just check` on the tagged commit.

Until the v0.1.1 tag exists, `just bump-preview` (`scripts/check_bump_preview.py`) accepts the release
commit's own state: the v0.1.1 section is written but has no tag, which Commitizen reports as status 16.
At a tag there is nothing to bump, status 3. After a commit that does not bump, such as a docs-only
change, status 21. Each of these three is accepted only with its exact message; every other status fails
the check, and so does a preview whose new release section has no entries.

`changelog_start_rev` stays after the tag. Bumps start from the latest tag, so the preview is the same
with or without the key (checked in a throwaway clone with a tag and one fix after it). A full changelog
regeneration (`cz changelog`) still needs it: without the key, that run reads the monorepo history before
the extraction commit (in the same clone, 86 lines instead of 56, including entries such as
"comprehensive bug fixes across all services" from before extraction). Remove the key only if no full
regeneration is ever run; then `tests/test_changelog_start.py`, which requires it to be a full SHA, must
be changed in the same commit. If the history cutover rewrites commits, update the SHA here and in
`pyproject.toml` to the rewritten extraction commit before tagging.
