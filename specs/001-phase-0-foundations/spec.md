# Feature Specification: Phase 0 — Foundations

**Feature Branch**: `claude/project-thread-zs8vcs` (feature `001-phase-0-foundations`)

**Created**: 2026-11-28

**Status**: Draft

**Input**: Project owner: "go ahead with phase 0" — set up the foundations agreed in planning:
Spec Kit and constitution, a Django skeleton that runs as server and as counter, install
scripts for the Raspberry Pi and the Windows counter, and the GitHub Actions suite with SBOM
and security scanning.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every change is checked automatically (Priority: P1)

As the project owner, when I or Claude open a pull request, GitHub runs linting, type checks,
tests, security scans and PR checks, and the PR cannot merge until they pass.

**Why this priority**: every later phase depends on a trustworthy safety net; it enforces the
constitution without manual effort.

**Independent Test**: open a PR with a failing test or a GPL dependency and see the checks fail;
fix it and see them pass.

**Acceptance Scenarios**:

1. **Given** a PR into `develop`, **When** it is opened, **Then** CI (lint, types, tests on
   PostgreSQL, counter tests on Windows), security, PR checks and SonarCloud run.
2. **Given** a PR whose title is not a Conventional Commit, **When** checks run, **Then** PR
   checks fail with a clear message.
3. **Given** a PR that does not link a spec and has no `no-spec` label, **When** checks run,
   **Then** PR checks fail.
4. **Given** a PR adding a dependency with a known vulnerability or a GPL/AGPL licence,
   **When** security checks run, **Then** they fail.

---

### User Story 2 - The server runs on the owner's Raspberry Pi (Priority: P1)

As the project owner, I run one script on my Raspberry Pi and get the Tn25 server running with
PostgreSQL, Redis, Celery and HTTPS on my home network, starting automatically on boot.

**Why this priority**: the MVP is tested on the Pi; without it nothing can be tried end to end.

**Independent Test**: run `deploy/setup.sh` on a fresh 64-bit Raspberry Pi OS (or Ubuntu
arm64) machine and open `https://<pi-name>/healthz` from the laptop.

**Acceptance Scenarios**:

1. **Given** a fresh 64-bit Debian-based arm64 machine, **When** `setup.sh` runs, **Then** the
   health endpoint reports `mode: server`, database `ok`, and broker `ok`.
2. **Given** an installed Pi, **When** `setup.sh` runs again, **Then** it completes without
   errors and without losing data (idempotent).
3. **Given** an installed Pi, **When** it reboots, **Then** web, worker and scheduler start
   automatically.

---

### User Story 3 - The counter runs on the owner's Windows laptop (Priority: P2)

As the project owner, I run one PowerShell script on my Windows laptop and get the Tn25 counter
service running in counter mode, with a desktop shortcut that opens the cashier screen in a
full-screen browser window.

**Why this priority**: proves the "local service + browser screen" design before billing
features are built.

**Independent Test**: run `counter/install.ps1` as administrator; the `Tn25Counter` service is
running and the shortcut opens the health page showing `mode: counter`.

**Acceptance Scenarios**:

1. **Given** a Windows 10/11 PC, **When** `install.ps1` runs as administrator, **Then** a
   `Tn25Counter` Windows service is installed, running, and set to start automatically.
2. **Given** `install.ps1 -DryRun`, **When** it runs, **Then** it prints every action without
   changing the machine (used in CI).
3. **Given** a downloaded tool whose SHA-256 does not match the pinned value, **When** the
   script runs, **Then** it stops with an error.

---

### User Story 4 - Releases carry an SBOM (Priority: P3)

As the project owner, every GitHub release includes CycloneDX SBOMs and a vulnerability scan
report, and releases publish only after my approval.

**Why this priority**: required by Principle XI, but only needed once releases exist.

**Independent Test**: merge a release PR into `main`, approve the `release` environment, and
find the SBOM files attached to the release.

**Acceptance Scenarios**:

1. **Given** a release tag, **When** the release workflow runs, **Then** it waits for approval
   in the `release` environment before publishing.
2. **Given** an approved release, **When** it publishes, **Then** server and counter bundles,
   their SBOMs and the Grype report are attached.

### Edge Cases

- The Pi has no internet during setup: the script fails early with a clear message.
- PostgreSQL already exists with a `tn25` database: setup reuses it and runs migrations only.
- A counter PC already has the service: install updates it in place.
- A Dependabot PR has no spec link: Dependabot PRs are exempt from the spec-link check.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The repository MUST contain the Spec Kit setup and constitution v1.0.0.
- **FR-002**: One Django project MUST run in `server` mode (PostgreSQL, Redis/Celery) and
  `counter` mode (SQLite, no Redis), selected by the `TN25_MODE` environment variable.
- **FR-003**: Both modes MUST expose `/healthz` returning mode, version and component status.
- **FR-004**: Server mode MUST publish an OpenAPI description at `/api/schema/`.
- **FR-005**: A shared money module MUST represent amounts as integer paise and split GST into
  CGST/SGST with documented rounding, covered by property-based tests.
- **FR-006**: A shared bill-number formatter MUST produce `A/26-27/000142` style numbers per
  counter and Indian financial year, never longer than 16 characters.
- **FR-007**: `deploy/setup.sh` MUST install and configure the server on 64-bit Debian-based
  arm64 systems idempotently, with systemd units for web, worker and scheduler, and Caddy
  serving HTTPS with its internal certificate authority.
- **FR-008**: `counter/install.ps1` MUST install the counter as a Windows service using WinSW,
  verify SHA-256 of every downloaded tool, support `-DryRun`, and create a desktop shortcut.
- **FR-009**: GitHub Actions MUST provide the CI, security, PR-check, SonarCloud, release and
  nightly workflows described in the plan, with actions pinned to commit SHAs.
- **FR-010**: Dependabot MUST cover GitHub Actions and Python (uv) dependencies.
- **FR-011**: CodeRabbit MUST be configured with review instructions derived from the
  constitution.

### Key Entities

None in this phase. Business, outlet and counter models arrive with the phase 1 specs.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A pull request receives all automated check results within 15 minutes.
- **SC-002**: `setup.sh` brings a fresh Pi to a healthy server in under 20 minutes on a home
  broadband connection.
- **SC-003**: `install.ps1` brings a Windows laptop to a running counter in under 10 minutes.
- **SC-004**: Money and bill-number modules have 100% line coverage.

## Assumptions

- The repository stays public so GitHub-hosted runners (including arm64 and Windows) and
  GitHub security features are free.
- SonarCloud and CodeRabbit are already connected to the repository by the owner.
- Branch protection rules and the `release` environment are configured by the owner in GitHub
  settings (Claude cannot change repository settings); the plan lists exactly what to set.
- Keyless signing is wired in but switched off until the first release to a real hotel.
