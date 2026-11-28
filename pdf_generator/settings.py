"""
Django settings for the pdf_generator service.

Values come from environment variables (or a local `.env` file, see
`.env.example`). Defaults are tuned for local development.
"""

import logging
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

logger = logging.getLogger(__name__)

# ── Core ────────────────────────────────────────────────────────────────────
SECRET_KEY = env(
    "DJANGO_SECRET_KEY",
    default="django-insecure-igp5q7ciwonsr9*qp+b@vju%livf%1^+hrlo_o8k6s34&v@rj5",
)
DEBUG = env.bool("DJANGO_DEBUG", default=True)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

# Behind a TLS-terminating proxy (ngrok, nginx) so generated links use https.
# Only enable when the proxy always sets X-Forwarded-Proto.
if env.bool("TRUST_X_FORWARDED_PROTO", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # third party
    "rest_framework",
    "corsheaders",
    # local
    "doc_templates",
    "documents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "pdf_generator.urls"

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

WSGI_APPLICATION = "pdf_generator.wsgi.application"

# PostgreSQL when DATABASE_NAME is set (same variable names as the other
# services); otherwise a local SQLite file for quick experiments.
if env("DATABASE_NAME", default=""):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DATABASE_NAME"),
            "USER": env("DATABASE_USER", default="postgres"),
            "PASSWORD": env("DATABASE_PASSWORD", default=""),
            "HOST": env("DATABASE_HOST", default="127.0.0.1"),
            "PORT": env("DATABASE_PORT", default="5432"),
            "CONN_MAX_AGE": env.int("DATABASE_CONN_MAX_AGE", default=60),
            "CONN_HEALTH_CHECKS": True,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# WhiteNoise serves collected static files (Django admin CSS/JS) without nginx.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# Uploaded template assets (logos, backgrounds). Generated documents never
# touch disk; they live in the Redis "documents" cache.
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", default=str(BASE_DIR / "media")))
# Let Django serve /media/ itself (needed on Render, where there is no nginx).
# Set False if a web server or CDN serves MEDIA_ROOT instead.
SERVE_MEDIA = env.bool("SERVE_MEDIA", default=True)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Request body limit: covers base64 images in the generate payload.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

# ── CORS (template designer frontend) ───────────────────────────────────────
CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS", default=["http://localhost:5173", "http://127.0.0.1:5173"]
)
# Regex origins, e.g. every Vercel deployment URL of the frontend project:
#   ^https://pdf-generator-frontend-[a-z0-9-]+\.vercel\.app$
# Separate several patterns with "|" inside one regex (commas split the list).
CORS_ALLOWED_ORIGIN_REGEXES = env.list("CORS_ALLOWED_ORIGIN_REGEXES", default=[])
CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Render-Ms", "X-Warnings"]

# ── Cache ───────────────────────────────────────────────────────────────────
# "documents" holds the generated PDFs/images for DOCUMENT_TTL_SECONDS.
# Point it at a dedicated Redis DB with maxmemory-policy volatile-ttl or
# noeviction so files are not evicted before their link expires.
REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
DOCUMENTS_REDIS_URL = env("DOCUMENTS_REDIS_URL", default="redis://127.0.0.1:6379/5")
DOCUMENT_TTL_SECONDS = env.int("DOCUMENT_TTL_SECONDS", default=300)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    },
    "documents": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": DOCUMENTS_REDIS_URL,
        "TIMEOUT": DOCUMENT_TTL_SECONDS,
        "KEY_PREFIX": "pdfgen",
    },
}

# ── REST framework ──────────────────────────────────────────────────────────
# No authentication yet (it will be added later). Every endpoint is public;
# throttling is per client IP.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.AllowAny",),
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    # "format" is one of our own request fields (pdf/png/jpg); stop DRF from
    # treating ?format= as a renderer override.
    "URL_FORMAT_OVERRIDE": None,
    "DEFAULT_THROTTLE_RATES": {
        "generate": env("GENERATE_THROTTLE_RATE", default="120/min"),
        "preview": env("PREVIEW_THROTTLE_RATE", default="60/min"),
    },
}

# ── PDF rendering ───────────────────────────────────────────────────────────
# Font families the designer may use. They must be installed on the host
# (fc-list : family). In Docker, install them via apt / copy into
# /usr/share/fonts and run fc-cache.
PDF_FONTS = [
    "Noto Sans",
    "Noto Serif",
    "Noto Sans Mono",
    "Noto Sans Devanagari",
    "Noto Serif Devanagari",
    "DejaVu Sans",
    "DejaVu Serif",
    "Liberation Sans",
    "Liberation Serif",
]
PDF_DEFAULT_FONT = "Noto Sans"

ASSET_MAX_BYTES = 5 * 1024 * 1024
ASSET_MAX_PIXELS = 25_000_000  # ~5000x5000
VARIABLE_IMAGE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_OUTPUT_MAX_DPI = 300
IMAGE_OUTPUT_DEFAULT_DPI = 150

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        # WeasyPrint is chatty about unsupported CSS; keep warnings only.
        "weasyprint": {"level": "ERROR"},
        "fontTools": {"level": "WARNING"},
    },
}
