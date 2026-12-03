# CI, history and release

## Reusing SQLite history

An Actions runner starts with a fresh filesystem. Restore a history artifact by known workflow run ID before ingestion. Keep the job scope consistent across baseline and candidate. Use immutable run and attempt identifiers, and prefer a single downstream writer when test jobs run in parallel. Commit history is never inferred from receipt order. Pass the baseline and candidate revision explicitly.

For a same-repository history restore, use a trusted workflow run ID, grant the job `actions: read`, and specify the repository token and artifact name on `actions/download-artifact@v7`. The example assumes the artifact contains a file named `history.sqlite3`.

```yaml
- uses: actions/download-artifact@v7
  with:
    name: linux-py312-history
    run-id: ${{ inputs.baseline_run_id }}
    github-token: ${{ github.token }}
    path: .fixture-lens
# Ingest the candidate after running its tests. Run compare with the expected
# baseline revision from the same scope. Upload after Fixture Lens exits.
- uses: actions/upload-artifact@v7
  if: ${{ !cancelled() }}
  with:
    name: linux-py312-history
    path: .fixture-lens/history.sqlite3
    include-hidden-files: true
    if-no-files-found: error
```

Upload report artifacts even when a quality gate exits 3, so reviewers can examine the failing comparison. SQLite history is input to the next workflow; only restore artifacts from producers you trust. A workflow with privileged release or write access should not consume artifacts or execute code from an untrusted PR. Artifact retention policy controls how long downloadable history remains available.

## What this repository verifies

The workflow validates Ruff lint and formatting, unit and subprocess CLI integration tests, and branch-aware coverage on Python 3.11–3.14. A separate integration job loads four synthetic JUnit executions through the composite action and verifies selected comparison results. The packaging job builds a wheel and sdist, installs the wheel in a fresh virtual environment, runs the demo outside the source tree, and uploads the exact artifacts with SHA-256 checksums. Runtime dependencies are empty. Build and verification tooling is pinned in `requirements-dev.txt`.

A pushed `v*` tag can publish the exact tested artifacts to GitHub Releases after the verification, integration and packaging jobs succeed. The release job checks the tag against the wheel version and verifies artifact checksums. Publishing needs repository permission to create a GitHub Release. Protect release tags at the repository level and create a tag only after review. If a release smoke issue is discovered after publication, use the prior known-good version and ship a new corrected version. Keep the original tag tied to the artifacts previously tested.

The local checks can be rerun from the README. The remote GitHub workflow and release job require published repository changes and a release tag, respectively.
