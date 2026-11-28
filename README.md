# Tn25

Billing, stock, analytics and suggestions for hotels and restaurants in Tamil Nadu, from a tea
stall to a chain. Bills keep printing when the internet is down, GST is built in, and every
morning the owner gets an insight into yesterday's sales and what to buy next.

- **Rules:** [constitution](.specify/memory/constitution.md)
- **Product decisions:** [docs/product.md](docs/product.md)
- **Architecture:** [docs/architecture.md](docs/architecture.md)
- **Roadmap (phases 0–6):** [docs/roadmap.md](docs/roadmap.md)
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
