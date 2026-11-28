# Implementation Plan: Phase 0 — Foundations

**Branch**: `claude/project-thread-zs8vcs` | **Date**: 2026-11-28 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/001-phase-0-foundations/spec.md`

## Summary

Create the skeleton every later phase builds on: a single Django project that runs in server
and counter modes, shared money and bill-number modules with thorough tests, install scripts for
the Raspberry Pi server and the Windows counter, and a GitHub Actions suite enforcing the
constitution.

## Technical Context

**Language/Version**: Python 3.12 (managed by uv 0.11.32)

**Primary Dependencies**: Django 5.2 LTS, Django REST Framework, drf-spectacular, Celery, redis,
psycopg 3, Gunicorn (server), Waitress (counter), django-environ; dev: pytest, pytest-django,
pytest-cov, hypothesis, ruff, mypy, django-stubs

**Storage**: PostgreSQL 15+ (server), SQLite (counter and default for local tests)

**Testing**: pytest with pytest-django; hypothesis for money properties

**Target Platform**: Server on Raspberry Pi OS 64-bit (Debian bookworm, arm64) and Ubuntu
24.04; counter on Windows 10/11 x64

**Project Type**: web service (server) + local Windows service (counter), one code base

**Performance Goals**: health endpoint < 100 ms locally; CI under 15 minutes

**Constraints**: no Docker for MVP; all workflow actions SHA-pinned; no GPL/AGPL dependencies

**Scale/Scope**: skeleton only; no business models yet

## Constitution Check

| Principle | How phase 0 complies |
| --- | --- |
| I. Offline first | Counter mode has no dependency on Redis or the server; SQLite local database |
| II. Exact money and tax | `tn25.core.money` uses integer paise; GST split tested with hypothesis |
| III. Immutable bills | No bill models yet; CodeRabbit rule added to flag edits/deletes of issued bills |
| IV. Configure, don't hardcode | Mode, database, broker, hosts all from environment |
| V. Tea stall to chain | Business scoping and RLS arrive with phase 1 models (deferred, noted) |
| VI. Printing | Out of scope for phase 0 (phase 1) |
| VII. Fast at the counter | Waitress on localhost; no network on counter path |
| VIII. Owners own data | Backup timer in `setup.sh` (nightly `pg_dump`, 30 days) |
| IX. Built for Tamil Nadu | `TIME_ZONE=Asia/Kolkata`, Indian financial year in bill numbers |
| X. Spec first, tested | This spec; PR spec-link check; 100% coverage target on money modules |
| XI. Secure supply chain | SBOM + Grype on release, OSV/gitleaks/dependency review/CodeQL on PRs, SHA-pinned actions, signing wired but off |

No violations; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/001-phase-0-foundations/
├── spec.md
├── plan.md
└── tasks.md
```

### Source Code (repository root)

```text
server/
├── pyproject.toml          # uv project, tool config (ruff, mypy, pytest)
├── uv.lock
├── manage.py
├── tn25/                   # Django project package
│   ├── settings.py         # one settings module, TN25_MODE switches server/counter
│   ├── urls.py
│   ├── celery.py           # server mode only
│   ├── wsgi.py
│   └── core/               # shared app
│       ├── money.py        # paise, GST split
│       ├── billno.py       # bill number formatter
│       ├── views.py        # /healthz
│       └── tasks.py        # celery ping
└── tests/
counter/
├── install.ps1
├── tn25-counter.xml        # WinSW service definition
└── (entry point: server/tn25/counter_service.py, run by WinSW)
deploy/
├── setup.sh
├── Caddyfile
└── systemd/                # tn25-web, tn25-worker, tn25-beat, tn25-backup (.service/.timer)
.github/
├── workflows/              # ci, sonarcloud, security, pr-checks, release, nightly
├── actions/setup-uv/       # composite action
├── dependabot.yml
└── pull_request_template.md
.coderabbit.yaml
```

**Structure Decision**: one Django project in `server/` shared by both modes; packaging for each
target lives beside it in `counter/` and `deploy/`.

## GitHub Actions suite

| Workflow | Trigger | Jobs |
| --- | --- | --- |
| `ci.yml` | PR, push to develop/main | `lint` (ruff, format, mypy, migrations check); `test-server` (pytest on PostgreSQL 16 + Redis 7 services, coverage artifact); `test-counter` (windows-latest, counter mode, `install.ps1 -DryRun`); `pi-setup` (ubuntu-24.04-arm, shellcheck + full `setup.sh` run + health check) |
| `sonarcloud.yml` | PR, push to main/develop | runs tests with coverage itself (avoids the risky `workflow_run` trigger), then scans; existing OIDC auth kept |
| `security.yml` | PR, push, weekly | dependency-review (fail on high severity, deny GPL/AGPL), licence-check of installed Python packages (LGPL allowed), OSV-Scanner on `uv.lock`, gitleaks, CodeQL (python, actions), actionlint and zizmor |
| `pr-checks.yml` | PR | Conventional Commit title; spec link or `no-spec` label (Dependabot exempt) |
| `.coderabbit.yaml` | PR | CodeRabbit review rules from the constitution; requests changes when rules are broken |
| `release.yml` | push to main | release-please; on release: build bundles, CycloneDX SBOM, Grype, upload; `release` environment gate; signing job present but disabled (`if: false`) until first hotel release |
| `nightly.yml` | daily 02:30 IST | long hypothesis profile, OSV scan of main, OpenSSF Scorecard |

## Owner actions in GitHub settings (Claude cannot change these)

1. Branch protection for `develop` and `main`: require PR, require status checks `lint`,
   `test-server`, `test-counter`, `pi-setup`, `dependency-review`, `licence-check`, `osv-scan`,
   `gitleaks`, `codeql (python)`, `codeql (actions)`, `workflow-lint`, `pr-title`, `spec-link`,
   `Build and analyze` (SonarCloud) and CodeRabbit; require 1 approving review (CodeRabbit's
   approval counts once `request_changes_workflow` is on); block force push.
2. Environment `release`: required reviewer = Prabha; deployment branches = `main` only.
3. Settings → Code security: enable Dependency graph, Dependabot alerts, secret scanning and push
   protection.
4. Settings → Actions → General: workflow permissions "Read repository contents"; allow GitHub
   Actions to create pull requests (needed by release-please). Keep "require actions to be
   pinned to a full-length commit SHA" on, and add every third-party action the workflows use
   to "Allow specified actions" (done 2026-11-28): `gitleaks/gitleaks-action@*`,
   `amannn/action-semantic-pull-request@*`, `google/osv-scanner-action/*`, `anchore/scan-action@*`,
   `googleapis/release-please-action@*`, `ossf/scorecard-action@*`, `sigstore/cosign-installer@*`,
   `astral-sh/setup-uv@*`. A new third-party action needs adding here first, or its workflow ends
   in "startup failure".
5. Optional, before the first release: release PRs opened with the default `GITHUB_TOKEN` need a
   manual "Approve and run" before their checks start. To avoid that, create a GitHub App (or
   fine-grained token) with contents and pull-requests write, store it as a secret, and pass it
   to release-please as `token`. Then add that App's bot login to the release-PR exemption in
   `pr-checks.yml` (it currently accepts only `github-actions[bot]`).
