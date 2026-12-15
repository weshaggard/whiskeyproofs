# Automated PR Setup

**✅ Your setup is complete!** This repository uses a GitHub App for automated pull request creation with zero-maintenance workflow automation.

The GitHub App approach with environment secrets provides excellent security and is production-ready.

## Current Setup

- ✅ **Zero Maintenance** - Set up once, works forever
- ✅ **Automatic Token Rotation** - Fresh 1-hour tokens on each run
- ✅ **Better Security** - Short-lived, repository-scoped tokens
- ✅ **Environment Secrets** - Stored in 'automation' environment
- ✅ **Never Expires** - No token expiration to manage

## How It Works

1. Workflow runs (scheduled or manual)
2. GitHub App token is auto-generated (1-hour lifetime)
3. PR is created using app token
4. PR triggers validation workflows automatically
5. Token expires (no cleanup needed)
6. Next run generates fresh token

## Setup Guide

**👉 [Complete GitHub App Setup Instructions](./GITHUB_APP_SETUP.md)**

Your secrets are configured in: **Settings → Environments → automation**
- `APP_ID`
- `APP_PRIVATE_KEY`
- `COPILOT_GITHUB_TOKEN` — fine-grained PAT with the **Copilot Requests** account
  permission, used for Copilot inference by the agentic workflows (gh-aw rejects
  OAuth `gho_` tokens)

## Agentic Workflows (gh-aw)

`find-new-releases.md` and `fix-broken-urls.md` use the same App through
`safe-outputs.create-pull-request.github-app`. The agent job never receives an
App token; only the separate `safe_outputs` job mints one (contents and pull
requests write) to replace the bot branch, open the PR, and enable auto-merge.
Requirements:

- The `automation` environment holds the three secrets above. Both workflows set
  `environment: { name: automation, deployment: false }`, so no deployment
  records are created.
- **Settings → General → Allow auto-merge** stays enabled.
- The App keeps **Contents** and **Pull requests** read/write permissions.
  Do not enable gh-aw options that need **Issues** (`close-older-pull-requests`,
  fallback issues) unless that permission is added to the App first.
- After editing a workflow `.md` file, run `gh aw compile` and commit the
  regenerated `.lock.yml` (see [Workflow Triggers](./WORKFLOW_TRIGGERS.md#agentic-workflows-gh-aw)).

**Setup Time:** ~15 minutes one-time  
**Maintenance Required:** None

## Optional Future Enhancement

**Want maximum security?** You can optionally upgrade to OIDC + Key Vault later:

📖 [OIDC + Key Vault Setup Guide](./OIDC_KEYVAULT_SETUP.md) (Optional)

This stores the private key in Azure Key Vault or AWS Secrets Manager instead of GitHub, with remote signing that never downloads the key.

**When to consider:**
- Enhanced security/compliance requirements
- Already using Azure/AWS
- Want to eliminate all credential storage in GitHub

**Current setup is fine for now** - you can always upgrade later if needed.

## Need Help?

See the [Complete Setup Guide](./GITHUB_APP_SETUP.md) for detailed instructions and troubleshooting.

