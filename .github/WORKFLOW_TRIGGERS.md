# GitHub Actions Workflow Triggers

This document explains how workflows are triggered in this repository.

## Validation Workflow Triggers

The `build.yml` workflow (Validate, Build, and Deploy) is triggered by multiple events:

### 1. Pull Request Trigger
```yaml
pull_request:
  branches: ["main"]
```
Runs validation when a PR is opened or updated targeting the `main` branch.

**This includes automated PRs** created by the TTB label finder workflow and GitHub Copilot (when properly configured).

### 2. Push Trigger
```yaml
push:
  branches: ["main"]
```
Runs validation and deployment when code is pushed to `main`.

### 3. Manual Trigger
```yaml
workflow_dispatch:
```
Allows manual triggering from the Actions tab.

## Discovery Source Health

The `check-discovery-sources.yml` workflow runs daily at **08:17 UTC** (before
release discovery at 09:00 UTC) and can also be started with `workflow_dispatch`.
It runs independently, so a broken source does not block release discovery.

The dependency-free checker reads the fallback source links directly from
`.github/prompts/find-new-releases.prompt.md`, avoiding a separate URL list that
could drift. It uses HTTPS GET requests with certificate verification, a
20-second request timeout, and at most three retries for network errors, HTTP
429, and HTTP 5xx. HTTP 4xx errors such as 403/404/410 fail immediately.

Every source must return HTML with whiskey-related text and links. Breaking
Bourbon must also contain press-release article links, so a generic landing page
cannot silently replace its release listing. These are availability/content
smoke checks, not a guarantee that announcements are current or complete.
Bot-protection pages may require manual verification.

Failures produce a failed Actions run, a job summary, and an issue titled
**Discovery source health check failing**. Subsequent failures update the
existing open issue rather than creating daily duplicates. The issue links to
the latest failing run and lists source errors. GitHub's usual issue and Actions
notification settings control email/web notifications; no external alerting
credentials are needed.

To investigate, open the linked run, verify the source in a browser, update the
discovery prompt if the URL moved, and manually rerun **Discovery Source Health**.
Close the alert issue after a successful rerun. The monitor does not rewrite
source URLs or whiskey data automatically.

Local checks (from the repository root):

```bash
python3 -m unittest discover -s .github/scripts -p 'test_check_discovery_sources.py'
python3 .github/scripts/check_discovery_sources.py --report /tmp/source-health.md
```

## Agentic Workflows (gh-aw)

Release discovery and URL repair are
[GitHub Agentic Workflows](https://github.github.com/gh-aw/). Edit the Markdown
source (`.github/workflows/*.md`), then regenerate and commit the compiled
`.lock.yml` with the [gh-aw CLI](https://github.github.com/gh-aw/setup/cli/):

```bash
gh extension install github/gh-aw
gh aw compile          # rewrites .github/workflows/*.lock.yml
```

Never edit `.lock.yml` files by hand. `gh aw compile` flags new secrets for
review; pass `--approve` once you have checked them.

| Workflow | Schedule | Agent prompt | Output |
|---|---|---|---|
| `find-new-releases.md` | Daily 09:00 UTC + manual | `.github/prompts/find-new-releases.prompt.md` | PR labelled `release-updates` |
| `fix-broken-urls.md` | Mondays 10:00 UTC + manual | `.github/prompts/fix-broken-urls.prompt.md` | PR labelled `url-repair` |

### Write boundaries

- The agent job has read-only permissions and runs behind the gh-aw firewall.
  It commits locally; it cannot push or call write APIs.
- After the agent, a trusted post-step runs
  `.github/scripts/check_agent_csv_changes.py` **from the pre-agent commit**
  (not the agent-writable tree). It checks every local branch with new commits:
  only `_data/whiskeyindex.csv` changed, `validate_whiskey_data.py` passes, newly
  added URLs are reachable, and (release discovery) newly added TTB IDs pass
  `validate_ttb_urls.py --ids`. TTB exit code 3 (registry unavailable) is a
  warning, never a failure. URL repair may change only the `url` column, and
  only for URLs the pre-agent scan reported as broken.
- `safe-outputs.require-agent-success: true` means a failed gate publishes
  nothing. The separate `safe_outputs` job additionally enforces
  `allowed-files: [_data/whiskeyindex.csv]` before creating the PR.
- PRs are created with the `automation` GitHub App, so `pull_request` checks
  (`validate-and-build`) run, and auto-merge (squash) is enabled. The required
  approving review still applies.

### Branch and PR recovery

Each workflow publishes to one fixed bot branch (`automated/find-new-releases`,
`automated/fix-broken-urls`), enforced with `allowed-branches`. Every run starts
from current `main`, and `preserve-branch-name` + `recreate-ref` replace the
remote branch, which supersedes the previous run's open PR. Bot branches are
therefore always refreshed against `main`, and a run whose PR creation or
auto-merge setup failed is repaired by the next run instead of leaving a
stranded branch. Before release discovery starts, a pre-agent step applies the
diff of the open `release-updates` PR (opened by the `whiskey-automation` App)
to the working tree, so pending entries carry into the replacement PR. If that
diff no longer applies, the agent re-applies the entries by hand and refreshes
the PR even without new findings. There is no fallback issue
(`fallback-as-issue: false`) because the App has no Issues permission; failures
are visible in the run and the next run retries. Each workflow has its own
concurrency group with queued (not cancelled) runs.

URL repair is a separate weekly workflow rather than a second agent in the
daily discovery run: it needs a full live scan of ~1,500 URLs, which should not
delay or fail discovery, and its deterministic scan job skips the agent entirely
when nothing is broken.

### Network allowlist

Both agents share `.github/workflows/shared/whiskey-research-network.md`:
discovery sources, `ttbonline.gov`, press wires, and official distillery sites
cited in the index. Requests to other domains are blocked; the agent reports
blocked candidates in its PR body or `noop` message, and blocked requests appear
in the run's firewall logs (`gh aw logs find-new-releases` or
`gh aw audit <run-url>`). To allow a site, add its domain to that file, run
`gh aw compile`, and commit the shared file and both lock files. The
deterministic URL scan and the publication gate run outside the firewall.

### Checkout size (open limitation)

Neither workflow downloads or commits new label images; that belongs to the TTB
label workflow. However, `labels/` holds ~4.8 GB of image blobs at `HEAD`, and
gh-aw v1.4.8 still fetches them (tracked upstream in
[github/gh-aw#89182](https://github.com/github/gh-aw/issues/89182)):

| Job | Checkout generated by gh-aw | Image blobs |
|---|---|---|
| activation | sparse `.github` (because `checkout.pull-request: false`) | not fetched |
| agent | sparse `.github`, `_data` with forced `filter: blob:limit=1073741824` | fetched, not checked out |
| detection (only when a patch exists) | full checkout, no sparse/filter | fetched and written to disk |
| safe_outputs (only when a PR is created) | same as agent | fetched, not checked out |

gh-aw forces the 1 GiB blob limit so that git works offline behind the
firewall, and its `checkout:` schema has no `filter` option. `checkout: false`
does not help either, because the safe_outputs job then does a full checkout.
gh-aw `main` appears to make the detection checkout reuse the agent's sparse
settings, which should arrive with a later release. We keep `create-pull-request`
for its `allowed-files`, protected-file, and threat-detection safeguards rather
than writing a custom publish job, so expect the extra download time until
gh-aw#89182 adds a `filter` option. Then set it in both workflows' `checkout:`
and recompile.

Gate tests (from the repository root):

```bash
python3 -m unittest discover -s .github/scripts -p 'test_check_agent_csv_changes.py'
```

## Automated PR Setup

To enable automatic workflow triggering for PRs created by automated workflows (TTB label finder) and GitHub Copilot, **see the detailed setup guide:**

📖 **[GitHub App Setup Guide](./GITHUB_APP_SETUP.md)**

This guide covers:
- Creating a GitHub App for automated tokens
- Configuring app permissions
- Adding secrets to the repository
- Zero-maintenance token rotation

**Summary:** Automated workflows use a GitHub App to generate short-lived tokens for creating PRs, which allows those PRs to trigger the `pull_request` workflow naturally.


## Workflow Permissions

The validation workflow uses minimal permissions:

```yaml
permissions:
  contents: read
```

The deployment job has additional permissions for GitHub Pages:

```yaml
permissions:
  contents: read
  pages: write
  id-token: write
```

## Testing Workflows

### Test Automated PR Workflow
1. Ensure GitHub App is configured (see [GitHub App Setup Guide](./GITHUB_APP_SETUP.md))
2. Manually trigger "Find New TTB Labels" workflow from Actions tab
3. It will create a PR with new labels
4. The validation workflow should automatically run via `pull_request` trigger
5. Check the PR to see validation results as status checks

### Test Copilot PR Workflow
1. Create a PR using Copilot (ask it to make a change)
2. Workflows should run automatically
3. If they don't, check repository settings (Settings → Actions → General)
