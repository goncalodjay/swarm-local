# Lane general-PR CI

The lane design gives the general `feature/<plan>` pull request two separate kinds of CI feedback:

- The project's existing CI runs its full test suite and remains blocking.
- `Advisory feature review` sends the complete diff to a configured model and comments on integration between slices, duplication, architecture, and security. It never merges, commits, executes the pull request code, or supplies a required merge decision. The 400-line slice estimate is advisory, not a review gate.

The reviewer runs only for same-repository pull requests whose **head** branch starts with `feature/` and whose **base** is `master`. It does not run for slice PRs, whose head branches start with `swarm/`, or for forks. It uses `pull_request`, not `pull_request_target`, performs no checkout, and obtains only diff data through the GitHub API. Its token has only `contents: read` and `pull-requests: write` permissions. See GitHub's [secure use guidance](https://docs.github.com/en/actions/reference/security/secure-use).

## Install in an initialized project

The canonical distributable asset is `template/ci/feature-review.yml`; the copy in this repository's `.github/workflows/feature-review.yml` applies the same asset here. The tests require the two files to stay byte-for-byte identical.

From a SwarmForge installation, copy the asset into the target project:

```bash
mkdir -p .github/workflows
cp /path/to/swarmforge/template/ci/feature-review.yml .github/workflows/feature-review.yml
```

If the general PR targets `main` rather than `master`, change the reviewer's `pull_request.branches` filter accordingly. Keep the same-repository and `feature/` head-branch conditions.

In the target repository's **Settings → Secrets and variables → Actions**, configure:

- Secret `SWARMFORGE_REVIEW_API_KEY`: the API credential for the selected model provider.
- Variable `SWARMFORGE_REVIEW_MODEL`: the exact model identifier accepted by that provider.
- Optional variable `SWARMFORGE_REVIEW_API_URL`: an OpenAI-compatible chat-completions endpoint. The default is `https://api.openai.com/v1/chat/completions`.

The workflow uses the GitHub-hosted runner's Python standard library and GitHub CLI; it adds no project dependencies. With no key or model configured, it skips cleanly. The unified diff, truncated at 120,000 characters when necessary, is sent to the selected provider as untrusted data. Account for that provider's data-retention and privacy terms before enabling it.

A successful call creates one advisory PR comment on the first review and updates that same comment on subsequent pushes (matched by both its HTML marker and a bot author, so human comments are never edited). An API or comment failure produces no blocking decision: the reviewer job exits non-zero without posting and has `continue-on-error: true`. Do not make it a required check.

## Run project tests on slice PRs

The existing CI workflow remains independent and must run the full suite on **all** relevant PRs. In this repository, `.github/workflows/ci.yml` already has an unfiltered `pull_request` trigger, so it covers both slice PRs and the general PR without modification.

A target project that restricts CI by base branch must add `feature/**` to its **test workflow's** filter so that PRs from `swarm/<plan>/<slice>` into `feature/<plan>` are tested:

```yaml
on:
  pull_request:
    branches:
      - master
      - main
      - 'feature/**'
```

GitHub branch filters match the PR base branch, not its head branch. Do not add this filter to the advisory reviewer: its purpose is the general `feature/*` PR into its final target, not each slice PR.

## Required checks

In branch protection for the final target (`master` here), require the existing CI test checks that prove the full suite. Apply the equivalent test requirements to protected `feature/<plan>` integration branches when the project protects them. The reviewer is supplemental and must never appear in the required-check list.

For this repository, require the applicable checks from the existing `CI` workflow, including its Linux Python test matrix, rather than `Advisory feature review`. Keep the workflows separate so a model outage cannot weaken or bypass test enforcement.

Findings are addressed by a new slice based on `feature/<plan>`, as specified by D8. The reviewer itself never pushes a fix.

## Verification limits

The deterministic tests exercise the workflow security contract and the real model-request code against an isolated local mock API. They make no external requests and publish no comments. A live trial still requires the target project's GitHub settings, a provider account and credential, and explicit permission to create the PR comment; those external effects are not covered by the local tests.
