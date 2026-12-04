"""Settings for both run modes.

TN25_MODE=server  -> PostgreSQL, Redis/Celery, Gunicorn (Raspberry Pi or cloud)
TN25_MODE=counter -> SQLite, no broker, Waitress on localhost (Windows counter PC)

Everything that differs between machines comes from environment variables (Principle IV).
"""

from pathlib import Path
from typing import Literal

import django_stubs_ext
import environ

# Lets forms and querysets be written as ModelForm[Model] for type checking.
django_stubs_ext.monkeypatch()

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
# Optional env file: TN25_ENV_FILE (the Windows counter keeps its secret key in ProgramData),
# otherwise server/.env for local development.
environ.Env.read_env(env.str("TN25_ENV_FILE", default=str(BASE_DIR / ".env")), overwrite=False)

Mode = Literal["server", "counter"]
_mode = env.str("TN25_MODE", default="server")
if _mode not in ("server", "counter"):
    raise ValueError(f"TN25_MODE must be 'server' or 'counter', got {_mode!r}")
TN25_MODE: Mode = "counter" if _mode == "counter" else "server"
IS_COUNTER = TN25_MODE == "counter"

DEBUG = env.bool("DJANGO_DEBUG", default=False)
SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="insecure-dev-key-change-me" if DEBUG else "")
if not SECRET_KEY:
    raise ValueError("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is false")

ALLOWED_HOSTS = env.list(
    "DJANGO_ALLOWED_HOSTS",
    default=["127.0.0.1", "localhost"] if IS_COUNTER else ["localhost", "127.0.0.1"],
)
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "django_htmx",
    "allauth",
    "allauth.account",
    "tn25.core",
    "tn25.business",
    "tn25.menu",
    "tn25.seating",
    "tn25.audit",
    "tn25.billing",
    "tn25.sync",
    "tn25.dashboard",
    "tn25.counter",
    "tn25.printing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    # After authentication: limits every database query to the owner's business (Principle V).
    "tn25.core.rls.BusinessScopeMiddleware",
]
if IS_COUNTER:
    # No web server in front of the counter, so WhiteNoise serves the admin's CSS and JS from
    # STATIC_ROOT (filled by collectstatic at service start). The server uses Caddy instead.
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "tn25.urls"
WSGI_APPLICATION = "tn25.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "tn25" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "tn25.core.context.site",
            ],
        },
    },
]

# Counter: SQLite in the data folder. Server: DATABASE_URL (PostgreSQL); SQLite fallback for
# quick local runs and unit tests.
DATA_DIR = Path(env.str("TN25_DATA_DIR", default=str(BASE_DIR / "var")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
# Counter safety copies and nightly backups (FR-041): C:\ProgramData\Tn25\backups on Windows.
TN25_BACKUP_DIR = Path(env.str("TN25_BACKUP_DIR", default=str(DATA_DIR / "backups")))
if IS_COUNTER:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA_DIR / "counter.sqlite3",
            # Two processes share this file (web screen and sync worker): wait for each other's
            # writes instead of failing, and take the write lock at the start of a transaction.
            # synchronous=FULL: a committed bill survives a power cut, so a printed number is
            # never handed out again (SC-006).
            "OPTIONS": {
                "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;",
                "timeout": 20,
                "transaction_mode": "IMMEDIATE",
            },
        }
    }
else:
    DATABASES = {
        "default": env.db("DATABASE_URL", default=f"sqlite:///{DATA_DIR / 'server.sqlite3'}")
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

# Owner login (FR-034): email and password, rate limited by allauth. No email is sent in
# phase 1, so verification is off. New owners sign up only when TN25_ALLOW_SIGNUP is true;
# otherwise Prabha creates them (manage.py createsuperuser or the back office).
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "none"
ACCOUNT_ADAPTER = "tn25.dashboard.adapter.OwnerAccountAdapter"
TN25_ALLOW_SIGNUP = env.bool("TN25_ALLOW_SIGNUP", default=False)
LOGIN_REDIRECT_URL = "/owner/"
LOGIN_URL = "/accounts/login/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/accounts/login/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Principle IX: Tamil Nadu defaults.
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

LOCALE_PATHS = [BASE_DIR / "tn25" / "locale"]

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "tn25" / "static"]
STATIC_ROOT = Path(env.str("TN25_STATIC_ROOT", default=str(DATA_DIR / "static")))

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {"pairing": "10/min"},
    # The server sits behind Caddy, which appends the caller's address to X-Forwarded-For, so
    # throttles count each client rather than Caddy itself (T203). Counters have no proxy.
    "NUM_PROXIES": env.int("TN25_NUM_PROXIES", default=0 if IS_COUNTER else 1),
}

# Throttle and login-limit counts must be shared by every Gunicorn worker (T203). A file cache
# in the data folder does that with no extra service; the counter keeps a per-process cache.
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
        if IS_COUNTER
        else {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
            "LOCATION": str(DATA_DIR / "cache"),
        }
    )
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Tn25 API",
    "DESCRIPTION": "API used by Tn25 counters and the owner dashboard.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# Celery (server mode only). The counter never talks to a broker (Principle I).
CELERY_BROKER_URL = None if IS_COUNTER else env.str("REDIS_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = None
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)

# Server mode: the Caddy root certificate that counters pin when they pair (plan decision 3).
# setup.sh copies it here. Empty when the server uses a public certificate (cloud).
TN25_SERVER_CA_FILE = env.str("TN25_SERVER_CA_FILE", default="")

# Behind Caddy on the server.
if not IS_COUNTER and not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env.str("TN25_LOG_LEVEL", default="INFO")},
}
