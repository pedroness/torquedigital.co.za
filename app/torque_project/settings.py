"""
Django settings for torque_project.

All secrets and environment-specific values come from environment variables.
Never hard-code passwords or keys in this file.
"""

from pathlib import Path
import os
import sys

import dj_database_url
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _split_env(name, default=""):
    raw = os.getenv(name, default)
    return [part.strip() for part in raw.split(",") if part.strip()]


SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    raise ValueError(
        "SECRET_KEY environment variable is required. "
        "Set it in your .env file (generate one with: "
        "python3 -c \"import secrets; print(secrets.token_urlsafe(50))\")"
    )

DEBUG = os.getenv("DEBUG", "0").strip().lower() in ("1", "true", "yes")

ALLOWED_HOSTS = _split_env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")

SITE_URL = os.getenv("SITE_URL")
if not SITE_URL:
    raise ValueError(
        "SITE_URL environment variable is required. "
        "Set it in your .env file (e.g., SITE_URL=https://torquedigital.co.za)"
    )


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "channels",
    "torque_project",
    "accounts.apps.AccountsConfig",
    "proposals.apps.ProposalsConfig",
    "whitenoise.runserver_nostatic",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "torque_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.nav",
            ],
        },
    },
]

WSGI_APPLICATION = "torque_project.wsgi.application"
ASGI_APPLICATION = "torque_project.asgi.application"

database_url = os.getenv("DATABASE_URL")
if not database_url:
    raise ValueError(
        "DATABASE_URL environment variable is required. "
        "Set it in your .env file (e.g., postgres://USER:PASSWORD@db:5432/DBNAME)"
    )

DATABASES = {
    "default": dj_database_url.config(
        default=database_url,
        conn_max_age=600,
    )
}

# Enquiry website / Google Maps lookup after a public enquiry is saved
# (accounts/enquiry_lookup.py). Runs in a background thread so the thank-you is not held up.
ENQUIRY_LOOKUP_ENABLED = os.getenv("ENQUIRY_LOOKUP_ENABLED", "1").strip().lower() in ("1", "true", "yes")
ENQUIRY_LOOKUP_ASYNC = True

if "test" in sys.argv:
    # No live network in the test suite; lookup tests enable it with mocked HTTP.
    ENQUIRY_LOOKUP_ENABLED = False
    ENQUIRY_LOOKUP_ASYNC = False
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Johannesburg"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

if DEBUG:
    STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"
    # Serve files from STATICFILES_DIRS without collectstatic (app/ is bind-mounted in Compose).
    WHITENOISE_USE_FINDERS = True
    WHITENOISE_AUTOREFRESH = True
else:
    STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

LOGIN_URL = "login"

def _env_int(name, default):
    raw = os.getenv(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    return int(str(raw).strip())


# Console email in local/DEBUG so reset links print in the web logs.
# When DEBUG is off, accounts.mail_backend.DbSmtpEmailBackend sends mail with the
# SMTP settings saved through the webhook (/api/config/smtp/), falling back to
# the EMAIL_* environment variables below when none are saved.
EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend"
    if DEBUG
    else "accounts.mail_backend.DbSmtpEmailBackend",
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = _env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "").strip().lower() in ("1", "true", "yes")
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "").strip().lower() in ("1", "true", "yes")
EMAIL_TIMEOUT = _env_int("EMAIL_TIMEOUT", 10)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Torque Digital <noreply@torquedigital.co.za>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
APPLICATION_NOTIFY_EMAIL = (
    os.getenv("APPLICATION_NOTIFY_EMAIL", "hello@torquedigital.co.za").strip()
    or "hello@torquedigital.co.za"
)

LOGIN_REDIRECT_URL = "rollouts"
LOGOUT_REDIRECT_URL = "login"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [(os.getenv("REDIS_HOST", "redis"), int(os.getenv("REDIS_PORT", "6379")))],
        },
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "torque_project": {
            "handlers": ["console"],
            "level": "DEBUG" if DEBUG else "INFO",
            "propagate": False,
        },
    },
}

CSRF_TRUSTED_ORIGINS = _split_env("CSRF_TRUSTED_ORIGINS")
site_origin = SITE_URL.rstrip("/")
if site_origin and site_origin not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.insert(0, site_origin)

CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SAMESITE = "Lax"
