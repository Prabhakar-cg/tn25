# Tasks: Phase 0 — Foundations

**Input**: [spec.md](./spec.md), [plan.md](./plan.md)

## Phase 1: Setup

- [x] T001 Initialise Spec Kit and ratify constitution v1.0.0 (`.specify/`, `.claude/skills/`)
- [x] T002 Record product, architecture and roadmap in `docs/`
- [x] T003 Write spec, plan and tasks for `001-phase-0-foundations`

## Phase 2: Django skeleton (US2, US3)

- [x] T010 [P] Create uv project `server/pyproject.toml` with pinned dependencies and tool config
- [x] T011 Create Django project `server/tn25/` with mode-aware `settings.py`
- [x] T012 [P] Write tests for `money.py` (unit + hypothesis) in `server/tests/test_money.py`
- [x] T013 Implement `server/tn25/core/money.py`
- [x] T014 [P] Write tests for `billno.py` in `server/tests/test_billno.py`
- [x] T015 Implement `server/tn25/core/billno.py`
- [x] T016 Write tests for `/healthz` in both modes; implement `server/tn25/core/views.py`
- [x] T017 Add Celery app and `ping` task (server mode only) with eager-mode test
- [x] T018 Expose OpenAPI schema at `/api/schema/` with test

## Phase 3: Install scripts (US2, US3)

- [x] T020 [P] `deploy/setup.sh` (writes the Caddyfile), `deploy/backup.sh`, `deploy/systemd/*` (idempotent, SHA-pinned uv)
- [x] T021 [P] `counter/install.ps1` with `-DryRun`, `counter/tn25-counter.xml`, `server/tn25/counter_service.py`

## Phase 4: GitHub automation (US1, US4)

- [x] T030 Composite action `.github/actions/setup-uv`
- [x] T031 `ci.yml` (lint, test-server, test-counter, pi-setup)
- [x] T032 Update `sonarcloud.yml` to consume CI coverage and run on develop
- [x] T033 `security.yml`
- [x] T034 `pr-checks.yml` and `.github/pull_request_template.md`
- [x] T035 `release.yml` with release-please config, SBOM, Grype, gated environment, signing disabled
- [x] T036 `nightly.yml`
- [x] T037 Extend `.github/dependabot.yml` to uv/pip
- [x] T038 `.coderabbit.yaml` with constitution review rules

## Phase 5: Polish

- [x] T040 README with quick start for Pi and Windows
- [x] T041 Owner checklist for GitHub settings (plan.md section) linked from the PR
- [ ] T042 Validate SC-001: record the time from push to the last check result on the phase 0
  PR (GitHub-hosted runners, warm caches) and confirm it is under 15 minutes
- [ ] T043 Validate SC-002: time `sudo ./deploy/setup.sh` on a freshly flashed Raspberry Pi
  (Raspberry Pi OS 64-bit, SSD, home broadband) and confirm it is under 20 minutes; the
  `pi-setup` CI job gives the arm64 baseline
- [ ] T044 Validate SC-003: time `.\counter\install.ps1` on a Windows laptop with nothing
  installed before (home broadband) and confirm it is under 10 minutes; the `test-counter`
  CI job gives the baseline
