---
name: Fix Broken Whiskey Index URLs
description: >
  Weekly URL repair. A deterministic job scans every URL in the index; only when
  it finds definitively broken URLs does an agent research replacements. A
  trusted gate allows changes to the url column of reported rows only.

on:
  schedule:
    # Mondays at 10:00 UTC, after the daily release discovery run
    - cron: '0 10 * * 1'
  workflow_dispatch:

permissions:
  contents: read
  pull-requests: read
  issues: read

environment:
  name: automation
  deployment: false

concurrency:
  group: fix-broken-urls
  cancel-in-progress: false

engine: copilot
timeout-minutes: 60

imports:
  - shared/whiskey-research-network.md

checkout:
  # Schedule/dispatch only: skip the PR-branch checkout so the activation job
  # does a sparse .github checkout instead of a full (~4.8 GB) repo snapshot.
  pull-request: false
  fetch-depth: 1
  sparse-checkout: |
    .github
    _data

tools:
  edit:
  web-fetch:
  bash: [":*"]

jobs:
  scan_urls:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    outputs:
      broken: ${{ steps.scan.outputs.broken }}
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
          sparse-checkout: |
            .github/scripts
            _data
      - name: Scan index URLs
        id: scan
        run: |
          set -euo pipefail
          mkdir -p url-scan
          python3 - <<'PY'
          import csv, os, sys, time
          sys.path.insert(0, '.github/scripts')
          from validate_urls import validate_url

          with open('_data/whiskeyindex.csv', newline='', encoding='utf-8') as handle:
              urls = sorted({row['url'].strip() for row in csv.DictReader(handle) if row.get('url', '').strip()})
          broken, transient = [], []
          for url in urls:
              ok, message, is_transient = validate_url(url)
              if not ok:
                  (transient if is_transient else broken).append((url, message))
              time.sleep(0.3)
          with open('url-scan/broken-urls.txt', 'w', encoding='utf-8') as out:
              out.writelines(f'{url}\n' for url, _ in broken)
          with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
              summary.write(f'## URL scan\n\n{len(urls)} unique URLs, {len(broken)} broken, '
                            f'{len(transient)} transient (ignored).\n\n')
              summary.writelines(f'- ❌ {url}: {message}\n' for url, message in broken)
          with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
              output.write(f'broken={len(broken)}\n')
          PY
      - uses: actions/upload-artifact@v7
        with:
          name: broken-urls
          path: url-scan/broken-urls.txt

  agent:
    needs: [scan_urls]
    if: needs.scan_urls.outputs.broken != '0'

pre-agent-steps:
  - name: Record agent base commit
    id: agent_base
    run: echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
  - name: Download broken URL list for the agent
    uses: actions/download-artifact@v8
    with:
      name: broken-urls
      path: /tmp/gh-aw/agent/url-scan

post-steps:
  - name: Download trusted broken URL list
    uses: actions/download-artifact@v8
    with:
      name: broken-urls
      path: ${{ runner.temp }}/trusted-url-scan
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
        --mode url-repair \
        --broken-urls "$RUNNER_TEMP/trusted-url-scan/broken-urls.txt" \
        --base "$AGENT_BASE_SHA"

safe-outputs:
  require-agent-success: true
  create-pull-request:
    # The automation App authors the PR so required checks run and auto-merge
    # can be enabled. Scoped to this handler: the App has no Issues permission.
    github-app:
      client-id: ${{ secrets.APP_ID }}
      private-key: ${{ secrets.APP_PRIVATE_KEY }}
    title-prefix: "Fix broken whiskey index URLs: "
    labels: [automated, url-repair]
    draft: false
    auto-merge: squash
    allowed-files:
      - _data/whiskeyindex.csv
    protected-files: blocked
    # One bot branch, rebuilt from current main every run. Replacing the ref
    # supersedes any open PR from the previous run (no long-lived stale branch).
    preserve-branch-name: true
    recreate-ref: true
    allowed-branches: [automated/fix-broken-urls]
    # The automation App has no Issues permission, so no fallback issue; the
    # next run rebuilds the branch and PR from main instead.
    fallback-as-issue: false
    if-no-changes: ignore
---

# Broken URL repair (gh-aw run)

You are running inside a GitHub Agentic Workflow. Follow these run-specific
rules; they override the task below where they differ.

- A deterministic scan already found the broken URLs. They are listed one per line
  in `/tmp/gh-aw/agent/url-scan/broken-urls.txt`. Do not run
  `validate_urls.py`; it scans every URL in the index, most of which are outside
  your network allowlist.
- You have read-only credentials and a network allowlist. If a candidate source
  is blocked, treat it as unavailable and mention the blocked domain in the PR
  body so a maintainer can add it to
  `.github/workflows/shared/whiskey-research-network.md`. Do not clear a URL just
  because the replacement site is blocked; leave it unchanged and report it.
- Change only the `url` column, and only on rows whose current URL is in the
  broken list. Any other change blocks publication.
- Put scratch files under `/tmp/gh-aw/agent/`, never in the repository.
- Run `python3 .github/scripts/validate_whiskey_data.py`, then commit on the branch
  `automated/fix-broken-urls` (`git checkout -b automated/fix-broken-urls`,
  `git add _data/whiskeyindex.csv`, `git commit`; other branch names are rejected)
  and call `create_pull_request` once as your final action with
  `branch: automated/fix-broken-urls` and the report described below. If nothing
  changed, call `noop` with the report.

A trusted workflow step then re-checks your commits (only reported URLs changed,
other columns untouched, data validation, and that new URLs are reachable). If it
fails, nothing is published.

---

{{#runtime-import .github/prompts/fix-broken-urls.prompt.md}}
