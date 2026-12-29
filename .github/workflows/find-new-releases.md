---
name: Find New Bourbon and Rye Releases
description: >
  Daily agentic discovery of new bourbon and rye releases. The agent researches
  read-only behind the gh-aw firewall; a trusted gate validates its commits and a
  separate safe-outputs job opens an auto-merging PR that only touches the CSV.

on:
  schedule:
    # Daily at 09:00 UTC (after Discovery Source Health at 08:17 UTC)
    - cron: '0 9 * * *'
  workflow_dispatch:

# The agent job only reads; all writes happen in the generated safe_outputs job.
permissions:
  contents: read
  pull-requests: read
  issues: read

# COPILOT_GITHUB_TOKEN, APP_ID and APP_PRIVATE_KEY are environment secrets.
environment:
  name: automation
  deployment: false

# One discovery run at a time; a queued run starts from the result of the
# previous one instead of racing it.
concurrency:
  group: find-new-releases
  cancel-in-progress: false

engine: copilot
timeout-minutes: 90

imports:
  - shared/whiskey-research-network.md

checkout:
  # Schedule/dispatch only: skip the PR-branch checkout so the activation job
  # does a sparse .github checkout instead of a full (~4.8 GB) repo snapshot.
  pull-request: false
  fetch-depth: 1
  # Cone-mode directories only (gh-aw does not expose non-cone mode). Label
  # metadata is added by a pre-agent step, so label images are not checked out.
  # gh-aw still fetches their blobs (it forces filter: blob:limit=1GiB on sparse
  # checkouts); see WORKFLOW_TRIGGERS.md "Checkout size".
  sparse-checkout: |
    .github
    _data

tools:
  edit:
  web-fetch:
  bash: [":*"]

pre-agent-steps:
  - name: Record agent base commit
    id: agent_base
    run: echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"

  - name: Add label OCR metadata to the sparse checkout
    run: |
      # Blobs are already local; this only materializes label Markdown/JSON.
      git sparse-checkout set --no-cone '/*' '!/labels/' '/labels/**/*.md' '/labels/**/*.json'

  - name: Carry forward an open release-update PR
    id: carry_forward
    env:
      GH_TOKEN: ${{ github.token }}
    run: |
      set -euo pipefail
      mkdir -p /tmp/gh-aw/agent
      notes=/tmp/gh-aw/agent/pending-release-pr.md
      # Only PRs opened by the automation App with the release label are carried forward.
      pr=$(gh pr list --repo "$GITHUB_REPOSITORY" --state open --app whiskey-automation \
        --label release-updates --json number --jq 'sort_by(.number) | last | .number // empty')
      if [ -z "$pr" ]; then
        printf 'status: none\n' | tee "$notes"
        exit 0
      fi
      patch=/tmp/gh-aw/agent/pending-release-pr.patch
      gh pr diff "$pr" --repo "$GITHUB_REPOSITORY" > "$patch"
      if git apply --include=_data/whiskeyindex.csv "$patch"; then
        status=applied
      else
        status=conflict
      fi
      printf 'status: %s\npr: #%s\npatch: %s\n' "$status" "$pr" "$patch" | tee "$notes"

post-steps:
  - name: Validate agent commits (trusted publication gate)
    env:
      AGENT_BASE_SHA: ${{ steps.agent_base.outputs.sha }}
    run: |
      set -euo pipefail
      # Run validators from the base commit, not the agent-writable working tree.
      trusted="$RUNNER_TEMP/trusted-scripts"
      rm -rf "$trusted" && mkdir -p "$trusted"
      git --no-replace-objects -c core.hooksPath=/dev/null archive "$AGENT_BASE_SHA" .github/scripts | tar -x -C "$trusted"
      python3 "$trusted/.github/scripts/check_agent_csv_changes.py" \
        --mode release \
        --base "$AGENT_BASE_SHA"

safe-outputs:
  # A failing gate fails the agent job, which blocks every publication path.
  require-agent-success: true
  create-pull-request:
    # The automation App authors the PR so required checks run and auto-merge
    # can be enabled. Scoped to this handler: the App has no Issues permission.
    github-app:
      client-id: ${{ secrets.APP_ID }}
      private-key: ${{ secrets.APP_PRIVATE_KEY }}
    title-prefix: "Bourbon and rye release updates: "
    labels: [automated, release-updates]
    draft: false
    auto-merge: squash
    allowed-files:
      - _data/whiskeyindex.csv
    protected-files: blocked
    # One bot branch, rebuilt from current main every run. Replacing the ref
    # supersedes any open PR from the previous run (no long-lived stale branch).
    preserve-branch-name: true
    recreate-ref: true
    allowed-branches: [automated/find-new-releases]
    # The automation App has no Issues permission, so no fallback issue; the
    # next run rebuilds the branch and PR from main instead.
    fallback-as-issue: false
    expires: false
    if-no-changes: ignore
---

# Release discovery (gh-aw run)

You are running inside a GitHub Agentic Workflow. Follow these run-specific
rules; they override the task below where they differ.

## Environment

- You have read-only repository credentials. You cannot push, open PRs, or call
  write APIs directly. Publish only through the `create_pull_request` safe output.
- Network access is limited to an allowlist (discovery sources, `ttbonline.gov`,
  press wires and known distillery sites). If a site you need is blocked, skip
  that candidate and list the blocked domain in the PR body or `noop` message so
  a maintainer can add it to `.github/workflows/shared/whiskey-research-network.md`.
- No web search engine is available. Start from the listed discovery sources and
  follow links from them.
- Put scratch files under `/tmp/gh-aw/agent/`, never in the repository.
- Label archives under `labels/` are read-only evidence. Do not add or edit label
  files; new label images are downloaded by the separate TTB label workflow.

## Pending release PR

Before you started, the workflow checked for an open release-update PR. Read
`/tmp/gh-aw/agent/pending-release-pr.md` first; its `status` is one of:

- `applied`: its CSV changes are already in your working tree (uncommitted).
  Keep them and add your new findings on top. If you find nothing new, call
  `noop` and leave the existing PR alone.
- `conflict`: its changes no longer apply to `main`. Re-apply its entries from
  `/tmp/gh-aw/agent/pending-release-pr.patch` by hand (re-checking them against
  the current CSV), then add new findings. Create a PR even if you found nothing
  new, so the stale PR is replaced.
- `none`: start from `main`.

Publishing replaces the `automated/find-new-releases` branch from scratch, which
supersedes the previous PR, so always include carried-forward entries.

## Publishing

1. Edit only `_data/whiskeyindex.csv`. Any other changed file blocks publication.
2. Validate before committing:
   ```bash
   python3 .github/scripts/validate_whiskey_data.py
   python3 .github/scripts/validate_ttb_urls.py --changed-since HEAD --apply
   ```
   Run these before committing: `--changed-since HEAD` checks only TTB IDs that
   are new relative to the commit you started from.
   Exit 1 means it removed confirmed-invalid IDs (re-run the structural check);
   exit 3 means the TTB registry is unavailable, so keep the IDs and mention it
   in the PR body. Do not run `validate_urls.py`: it scans every URL in the index,
   most of which are outside the firewall allowlist.
3. Commit everything on the branch `automated/find-new-releases` (any other
   branch name is rejected):
   `git checkout -b automated/find-new-releases && git add _data/whiskeyindex.csv && git commit -m "..."`.
   Leave no other local branches with commits.
4. Call `create_pull_request` once, as your final action, with
   `branch: automated/find-new-releases`, a title describing the update and a body containing the report described in the task.
5. If there is nothing to publish, call `noop` with the report instead.

After you finish, a trusted workflow step re-checks every committed branch:
allowed paths, `validate_whiskey_data.py`, reachability of new URLs, and TTB
validation of new IDs. If it fails, nothing is published.

---

{{#runtime-import .github/prompts/find-new-releases.prompt.md}}
