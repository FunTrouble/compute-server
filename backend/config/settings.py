"""Django settings for the compute-server project."""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def _positive_int_setting(name: str, default: int) -> int:
    value = int(os.environ.get(name, default))
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "config",
    "computations",
    "procrastinate.contrib.django",
    "accounts.apps.AccountsConfig",
    "jobs.apps.JobsConfig",
    "ui.apps.UiConfig",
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

ROOT_URLCONF = "config.urls"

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

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ["POSTGRES_HOST"],
        "PORT": os.environ["POSTGRES_PORT"],
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Pages and forms provide Russian copy explicitly; keep Django's default
# validation strings stable for existing API/contract tests.
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"

PASSWORD_RESET_TIMEOUT = 3600
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "compute-server@localhost")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "").strip()
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() in {
        "1", "true", "yes", "on"
    }
    EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "false").lower() in {
        "1", "true", "yes", "on"
    }
else:
    # A local demonstration must not try to connect to an undeclared SMTP
    # server. Tests and the local container can inspect mail.outbox instead.
    EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "loggers": {
        "computations.tasks": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

# The task module is imported explicitly because it lives in the technical
# Django config package and is not a standalone business application yet.
PROCRASTINATE_IMPORT_PATHS = ["computations.tasks"]
PROCRASTINATE_STALLED_WORKER_TIMEOUT = float(
    os.environ.get("PROCRASTINATE_STALLED_WORKER_TIMEOUT", "30")
)
PROCRASTINATE_WORKER_DEFAULTS = {
    "queues": ["default"],
    "concurrency": 1,
    "wait": True,
    "update_heartbeat_interval": 10.0,
    "stalled_worker_timeout": PROCRASTINATE_STALLED_WORKER_TIMEOUT,
}

MAX_UNFINISHED_TASKS = _positive_int_setting("MAX_UNFINISHED_TASKS", 20)
MAX_UNFINISHED_TASKS_PER_USER = _positive_int_setting(
    "MAX_UNFINISHED_TASKS_PER_USER", 5
)
MAX_OVERTAKES = _positive_int_setting("MAX_OVERTAKES", 5)
MAX_TASK_FRAMES = _positive_int_setting("MAX_TASK_FRAMES", 1000)
MAX_TASK_FRAME_BYTES = _positive_int_setting("MAX_TASK_FRAME_BYTES", 262144)
DEFAULT_TASK_FRAME_INTERVAL = _positive_int_setting("DEFAULT_TASK_FRAME_INTERVAL", 1)
MAX_TASK_FRAME_INTERVAL = _positive_int_setting("MAX_TASK_FRAME_INTERVAL", 1000)
