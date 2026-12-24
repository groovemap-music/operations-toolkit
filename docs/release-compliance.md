# Release compliance

The repository gate is credential-free and does not contact a deployment. `just check` verifies
formatting, linting, types, tests and coverage, both promoted producer contracts, the public-content
boundary, immutable automation, package construction and installation, MIT metadata, complete
Git and worktree secret scans, and version consistency. `just audit` is deliberately outside
that credential-free gate because it adds the current network-backed Python vulnerability audit.
The root [recipe reference](../README.md#development) distinguishes validation, local mutation,
operator observation, and the stateful broker peek.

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
