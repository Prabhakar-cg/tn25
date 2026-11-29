"""Settings for both run modes.

TN25_MODE=server  -> PostgreSQL, Redis/Celery, Gunicorn (Raspberry Pi or cloud)
TN25_MODE=counter -> SQLite, no broker, Waitress on localhost (Windows counter PC)

Everything that differs between machines comes from environment variables (Principle IV).
"""

from pathlib import Path
from typing import Literal

import environ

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
    "tn25.core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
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
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Counter: SQLite in the data folder. Server: DATABASE_URL (PostgreSQL); SQLite fallback for
# quick local runs and unit tests.
DATA_DIR = Path(env.str("TN25_DATA_DIR", default=str(BASE_DIR / "var")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
if IS_COUNTER:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA_DIR / "counter.sqlite3",
            "OPTIONS": {"init_command": "PRAGMA journal_mode=WAL;"},
        }
    }
else:
    DATABASES = {
        "default": env.db("DATABASE_URL", default=f"sqlite:///{DATA_DIR / 'server.sqlite3'}")
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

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

STATIC_URL = "static/"
STATIC_ROOT = Path(env.str("TN25_STATIC_ROOT", default=str(DATA_DIR / "static")))

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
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
