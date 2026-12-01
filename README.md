# Tn25

<!-- Pipeline badges. CI, PR checks and Security follow develop; Nightly and Release run on main. -->
**Build:** [![CI](https://github.com/Prabhakar-cg/tn25/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/Prabhakar-cg/tn25/actions/workflows/ci.yml?query=branch%3Adevelop) [![PR checks](https://github.com/Prabhakar-cg/tn25/actions/workflows/pr-checks.yml/badge.svg?branch=develop)](https://github.com/Prabhakar-cg/tn25/actions/workflows/pr-checks.yml?query=branch%3Adevelop) [![Nightly](https://github.com/Prabhakar-cg/tn25/actions/workflows/nightly.yml/badge.svg?branch=main)](https://github.com/Prabhakar-cg/tn25/actions/workflows/nightly.yml?query=branch%3Amain) [![Release](https://github.com/Prabhakar-cg/tn25/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/Prabhakar-cg/tn25/actions/workflows/release.yml?query=branch%3Amain)

**Code quality:** [![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Coverage](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=coverage)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Bugs](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=bugs)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=vulnerabilities)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Code Smells](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=code_smells)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Maintainability](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=sqale_rating)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Security](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![Duplicated Lines](https://sonarcloud.io/api/project_badges/measure?project=Prabhakar-cg_tn25&branch=develop&metric=duplicated_lines_density)](https://sonarcloud.io/summary/new_code?id=Prabhakar-cg_tn25&branch=develop) [![CodeRabbit reviews](https://img.shields.io/coderabbit/prs/github/Prabhakar-cg/tn25?utm_source=oss&utm_medium=github&utm_campaign=Prabhakar-cg%2Ftn25&labelColor=171717&color=FF570A&label=CodeRabbit+Reviews)](https://coderabbit.ai) [![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff) [![Checked with mypy](https://img.shields.io/badge/types-mypy-2a6db2)](https://mypy-lang.org/)

**Security:** [![Security](https://github.com/Prabhakar-cg/tn25/actions/workflows/security.yml/badge.svg?branch=develop)](https://github.com/Prabhakar-cg/tn25/actions/workflows/security.yml?query=branch%3Adevelop) [![CodeQL](https://img.shields.io/badge/CodeQL-enabled-2088FF?logo=github)](https://github.com/Prabhakar-cg/tn25/security/code-scanning) [![Dependabot](https://img.shields.io/badge/Dependabot-enabled-025E8C?logo=dependabot)](https://github.com/Prabhakar-cg/tn25/security/dependabot) [![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/Prabhakar-cg/tn25/badge)](https://securityscorecards.dev/viewer/?uri=github.com/Prabhakar-cg/tn25) [![OSV-Scanner](https://img.shields.io/badge/OSV--Scanner-enabled-4285F4?logo=google)](https://google.github.io/osv-scanner/) [![Gitleaks](https://img.shields.io/badge/protected%20by-gitleaks-blue)](https://github.com/gitleaks/gitleaks) [![Grype](https://img.shields.io/badge/scanned%20by-Grype-0A6EB4)](https://github.com/anchore/grype) [![Sigstore](https://img.shields.io/badge/signed%20with-Sigstore-2F2F6E?logo=sigstore)](https://www.sigstore.dev/)

**Stack and process:** [![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![Django 5.2](https://img.shields.io/badge/django-5.2-092E20?logo=django)](https://www.djangoproject.com/) [![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv) [![Conventional Commits](https://img.shields.io/badge/Conventional%20Commits-1.0.0-FE5196?logo=conventionalcommits&logoColor=white)](https://www.conventionalcommits.org/) [![release-please](https://img.shields.io/badge/releases-release--please-4285F4)](https://github.com/googleapis/release-please) [![Spec Kit](https://img.shields.io/badge/specs-Spec%20Kit-24292F?logo=github)](https://github.com/github/spec-kit)

Billing, stock, analytics and suggestions for hotels and restaurants in Tamil Nadu, from a tea
stall to a chain. Bills keep printing when the internet is down, GST is built in, and every
morning the owner gets an insight into yesterday's sales and what to buy next.

- **Rules:** [constitution](.specify/memory/constitution.md)
- **Product decisions:** [docs/product.md](docs/product.md)
- **Architecture:** [docs/architecture.md](docs/architecture.md)
- **Roadmap (phases 0–7):** [docs/roadmap.md](docs/roadmap.md)
- **Specs:** [specs/](specs/) (managed with [GitHub Spec Kit](https://github.com/github/spec-kit))

## Quick start for development

Needs [uv](https://docs.astral.sh/uv/).

```bash
cd server
uv sync --all-extras
cp .env.example .env
uv run pytest
uv run python manage.py migrate
```

Then start one of the two modes. Each stays in the foreground, so use a second terminal to run
both at once:

```bash
uv run python manage.py runserver                          # server mode, SQLite unless DATABASE_URL is set
TN25_MODE=counter uv run python -m tn25.counter_service    # counter mode on http://127.0.0.1:8765
```

## Install the server on a Raspberry Pi (MVP)

Raspberry Pi OS 64-bit, 4 GB RAM or more. Put the database on an SSD rather than the SD card.

```bash
git clone https://github.com/Prabhakar-cg/tn25.git && cd tn25
sudo ./deploy/setup.sh
```

The script installs PostgreSQL, Redis, Caddy and Python, starts the web app, worker and scheduler
as services, and serves `https://<pi-name>.local/` with Caddy's own local certificate. Run it
again after `git pull` to update. Nightly backups go to `/var/backups/tn25`. To use a USB
drive instead, run the script with the new folder, for example
`sudo TN25_BACKUP_DIR=/media/usb/tn25 ./deploy/setup.sh`. This works on a first install and on a
re-run, and later runs keep the folder you chose.

To trust the Pi's certificate on your laptop, copy
`/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt` from the Pi and import it into
the laptop's trusted root certificates.

## Install the counter on Windows

From a clone of the repository, in PowerShell opened with **Run as administrator**:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\counter\install.ps1
```

This installs the `Tn25Counter` Windows service and a **Tn25 Counter** desktop shortcut that opens
the counter full screen. The cashier screen arrives in phase 1; until then the shortcut shows a
not-found page, and `http://127.0.0.1:8765/healthz` shows that the counter is running. Use
`-DryRun` to see the steps without changing anything.

## Contributing

Feature branch → pull request into `develop` → release pull request into `main`. PR titles follow
[Conventional Commits](https://www.conventionalcommits.org/) and every PR links its spec. CI,
security checks, SonarCloud and CodeRabbit must pass before merging.
