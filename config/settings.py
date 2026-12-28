import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from celery.schedules import crontab
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env")
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "unsafe-dev-secret")
DEBUG = os.getenv("DJANGO_DEBUG", "True").lower() in ("1", "true", "yes")
ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if h.strip()
]
CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if o.strip()
]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "accounts",
    "catalog",
    "patients",
    "appointments",
    "whatsapp",
    "marketing",
    "leads",
    "notifications",
    "assistant",
    "billing",   
    "clinic_bot",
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

DATABASE_URL = os.getenv("DATABASE_URL", "")
if DATABASE_URL.startswith("postgres"):
    parsed = urlparse(DATABASE_URL)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/") or "telemed",
            "USER": parsed.username or "telemed",
            "PASSWORD": parsed.password or "telemed",
            "HOST": parsed.hostname or "127.0.0.1",
            "PORT": str(parsed.port or 5432),
        }
    }
else:
    sqlite_dir = BASE_DIR / "data"
    sqlite_dir.mkdir(parents=True, exist_ok=True)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_dir / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Karachi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
CORS_ALLOW_CREDENTIALS = True

REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
USE_REDIS = os.getenv("USE_REDIS", "auto")
_use_redis = USE_REDIS.lower()
_redis_forced_off = _use_redis in ("0", "false", "no")
_redis_forced_on = _use_redis in ("1", "true", "yes")
_is_sqlite = DATABASES["default"]["ENGINE"].endswith("sqlite3")
# LocMem: explicit off, or auto+sqlite (safe local default).
# Redis: explicit on (works with sqlite too), or auto+postgres.
if _redis_forced_off or (not _redis_forced_on and _is_sqlite):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "telemed-local",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,
            },
        }
    }

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "config.pagination.StandardPagination",
    "PAGE_SIZE": 10,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=8),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

META_WA_TOKEN = os.getenv("META_WA_TOKEN", "").strip()
META_WA_PHONE_NUMBER_ID = os.getenv("META_WA_PHONE_NUMBER_ID", "").strip()
META_WA_WABA_ID = os.getenv("META_WA_WABA_ID", "").strip()
# Empty default — Meta webhook verify fails closed until env is set.
META_WA_VERIFY_TOKEN = os.getenv("META_WA_VERIFY_TOKEN", "").strip()
META_WA_APP_SECRET = os.getenv("META_WA_APP_SECRET", "").strip()
CLINIC_WHATSAPP_NUMBER = os.getenv("CLINIC_WHATSAPP_NUMBER", "").strip()
# Patient app support/contact number (public GET /api/patient/contact-phone/).
PATIENT_CONTACT_PHONE = os.getenv("PATIENT_CONTACT_PHONE", "+923555343171").strip()
PATIENT_CONTACT_PHONE_DISPLAY = os.getenv(
    "PATIENT_CONTACT_PHONE_DISPLAY", "+92 355 5343171"
).strip()

# Transactional email (contact form auto-reply + sales notification).
EMAIL_HOST = os.getenv("EMAIL_HOST", "").strip()
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "1").lower() in ("1", "true", "yes")
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "0").lower() in ("1", "true", "yes")
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
# Configured SMTP always wins, even with DEBUG=True, so dev sends real mail.
# Console is only the zero-config fallback.
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "").strip()
if not EMAIL_BACKEND:
    EMAIL_BACKEND = (
        "django.core.mail.backends.smtp.EmailBackend"
        if (EMAIL_HOST or not DEBUG)
        else "django.core.mail.backends.console.EmailBackend"
    )
_default_from_email = os.getenv("DEFAULT_FROM_EMAIL", "").strip()
if not _default_from_email:
    # Gmail/SMTP rejects a From it is not authorised for, so default to the
    # authenticated mailbox — replies then land in the business inbox.
    _default_from_email = (
        f"PatientCare <{EMAIL_HOST_USER}>"
        if EMAIL_HOST_USER
        else "PatientCare <no-reply@patientcare.local>"
    )
DEFAULT_FROM_EMAIL = _default_from_email
# Comma-separated inboxes notified on every contact-form submission.
# Empty falls back to EMAIL_HOST_USER (see leads.services).
CONTACT_NOTIFY_EMAILS = [
    e.strip() for e in os.getenv("CONTACT_NOTIFY_EMAILS", "").split(",") if e.strip()
]

# Firebase Cloud Messaging (patient push notifications).
FIREBASE_CREDENTIALS_FILE = os.getenv(
    "FIREBASE_CREDENTIALS_FILE",
    str(BASE_DIR / "PatientCareFirebaseAdminKeys.json"),
).strip()

# Signed URL validity for protected visit/payment media downloads.
PROTECTED_MEDIA_URL_MAX_AGE_SECONDS = int(
    os.getenv("PROTECTED_MEDIA_URL_MAX_AGE_SECONDS", "3600") or "3600"
)

# Per-doctor Embedded Signup (Meta WhatsApp Cloud API)
META_APP_ID = os.getenv("META_APP_ID", "").strip()
META_APP_SECRET = os.getenv("META_APP_SECRET", "").strip() or META_WA_APP_SECRET
META_EMBEDDED_SIGNUP_CONFIG_ID = os.getenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "").strip()
META_EMBEDDED_SIGNUP_REDIRECT_URI = os.getenv(
    "META_EMBEDDED_SIGNUP_REDIRECT_URI", ""
).strip()
META_TOKEN_FERNET_KEY = os.getenv("META_TOKEN_FERNET_KEY", "").strip()
META_GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v21.0").strip() or "v21.0"
# HTTPS callback for doctor-web Embedded Signup (falls back to mobile deep link).
DOCTOR_WEB_WHATSAPP_REDIRECT_URI = os.getenv(
    "DOCTOR_WEB_WHATSAPP_REDIRECT_URI", ""
).strip()
# Comma-separated extra allowlisted redirect URIs for Embedded Signup deep links.
WHATSAPP_REDIRECT_URI_ALLOWLIST = os.getenv(
    "WHATSAPP_REDIRECT_URI_ALLOWLIST", ""
).strip()

# Production hardening (when DEBUG=False)
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = os.getenv("DJANGO_SECURE_SSL_REDIRECT", "1").lower() in (
        "1",
        "true",
        "yes",
    )
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Voice note → Roman Urdu summary / payment slip OCR (Google Gemini)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_SUMMARY_MODEL = (
    os.getenv("GEMINI_SUMMARY_MODEL", "gemini-3.5-flash-lite").strip()
    or "gemini-3.5-flash-lite"
)
GEMINI_OCR_MODEL = (
    os.getenv("GEMINI_OCR_MODEL", "").strip() or GEMINI_SUMMARY_MODEL
)
GEMINI_FAQ_MODEL = (
    os.getenv("GEMINI_FAQ_MODEL", "").strip() or GEMINI_SUMMARY_MODEL
)

# Clinic Assistant (LangChain receptionist)
CHATBOT_LLM_PROVIDER = os.getenv("CHATBOT_LLM_PROVIDER", "nebius").strip() or "nebius"
CHATBOT_LLM_API_KEY = os.getenv("CHATBOT_LLM_API_KEY", "").strip()
CHATBOT_LLM_MODEL = (
    os.getenv("CHATBOT_LLM_MODEL", "MiniMaxAI/MiniMax-M3.1-Flash").strip()
    or "MiniMaxAI/MiniMax-M3.1-Flash"
)
_default_llm_base = (
    "https://api.studio.nebius.ai/v1"
    if CHATBOT_LLM_PROVIDER == "nebius"
    else "https://openrouter.ai/api/v1"
)
CHATBOT_LLM_BASE_URL = (
    os.getenv("CHATBOT_LLM_BASE_URL", _default_llm_base).strip() or _default_llm_base
)
CHATBOT_LLM_TEMPERATURE = float(os.getenv("CHATBOT_LLM_TEMPERATURE", "0.3"))
CHATBOT_LLM_TIMEOUT_SECONDS = float(os.getenv("CHATBOT_LLM_TIMEOUT_SECONDS", "30"))
CHATBOT_LLM_MAX_RETRIES = int(os.getenv("CHATBOT_LLM_MAX_RETRIES", "2"))

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_STT_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3").strip() or "whisper-large-v3"

_default_assistant_redis = REDIS_URL.rsplit("/", 1)[0] + "/1" if REDIS_URL else "redis://127.0.0.1:6379/1"
ASSISTANT_REDIS_URL = os.getenv("ASSISTANT_REDIS_URL", _default_assistant_redis).strip() or _default_assistant_redis
ASSISTANT_SESSION_TTL_SECONDS = int(os.getenv("ASSISTANT_SESSION_TTL_SECONDS", "604800"))
ASSISTANT_MAX_SESSION_MESSAGES = int(os.getenv("ASSISTANT_MAX_SESSION_MESSAGES", "15"))
ASSISTANT_KEEP_AFTER_COMPACT = int(os.getenv("ASSISTANT_KEEP_AFTER_COMPACT", "6"))
ASSISTANT_SUMMARY_MAX_CHARS = int(os.getenv("ASSISTANT_SUMMARY_MAX_CHARS", "1500"))
ASSISTANT_MAX_TOOL_ROUNDS = int(os.getenv("ASSISTANT_MAX_TOOL_ROUNDS", "6"))
ASSISTANT_TURN_TIME_BUDGET_SECONDS = float(
    os.getenv("ASSISTANT_TURN_TIME_BUDGET_SECONDS", "45")
)
ASSISTANT_TOOL_RESULT_MAX_CHARS = int(os.getenv("ASSISTANT_TOOL_RESULT_MAX_CHARS", "4000"))
ASSISTANT_REPLY_MAX_CHARS = int(os.getenv("ASSISTANT_REPLY_MAX_CHARS", "1800"))
ASSISTANT_MAX_DOCTORS_PER_OVERVIEW = int(os.getenv("ASSISTANT_MAX_DOCTORS_PER_OVERVIEW", "5"))
ASSISTANT_OVERVIEW_DATES = int(os.getenv("ASSISTANT_OVERVIEW_DATES", "2"))
ASSISTANT_OVERVIEW_SLOTS_PER_DATE = int(os.getenv("ASSISTANT_OVERVIEW_SLOTS_PER_DATE", "3"))
ASSISTANT_RATE_LIMIT_PER_MINUTE = int(os.getenv("ASSISTANT_RATE_LIMIT_PER_MINUTE", "8"))
ASSISTANT_TRACE_ENABLED = os.getenv("ASSISTANT_TRACE_ENABLED", "0").lower() in (
    "1",
    "true",
    "yes",
)
ASSISTANT_PLAYGROUND_ENABLED = os.getenv("ASSISTANT_PLAYGROUND_ENABLED", "0").lower() in (
    "1",
    "true",
    "yes",
)
ASSISTANT_CANCEL_MIN_LEAD_MINUTES = int(os.getenv("ASSISTANT_CANCEL_MIN_LEAD_MINUTES", "60"))
ASSISTANT_MESSAGE_CONTENT_MAX_CHARS = int(
    os.getenv("ASSISTANT_MESSAGE_CONTENT_MAX_CHARS", "2000")
)
ASSISTANT_USER_INPUT_MAX_CHARS = int(os.getenv("ASSISTANT_USER_INPUT_MAX_CHARS", "1000"))
ASSISTANT_MAX_SESSION_TURNS = int(os.getenv("ASSISTANT_MAX_SESSION_TURNS", "300"))

# Clinic Portal in-app bot (separate from WhatsApp/patient assistant)
# Use Redis DB 3 — DB 0 app cache, DB 1 assistant, DB 2 Celery
_default_clinic_bot_redis = (
    REDIS_URL.rsplit("/", 1)[0] + "/3" if REDIS_URL else "redis://127.0.0.1:6379/3"
)
CLINIC_PORTAL_BOT_REDIS_URL = (
    os.getenv("CLINIC_PORTAL_BOT_REDIS_URL", _default_clinic_bot_redis).strip()
    or _default_clinic_bot_redis
)
CLINIC_PORTAL_BOT_LLM_PROVIDER = os.getenv("CLINIC_PORTAL_BOT_LLM_PROVIDER", "").strip()
CLINIC_PORTAL_BOT_LLM_API_KEY = os.getenv("CLINIC_PORTAL_BOT_LLM_API_KEY", "").strip()
CLINIC_PORTAL_BOT_LLM_MODEL = os.getenv("CLINIC_PORTAL_BOT_LLM_MODEL", "").strip()
CLINIC_PORTAL_BOT_LLM_BASE_URL = os.getenv("CLINIC_PORTAL_BOT_LLM_BASE_URL", "").strip()
CLINIC_PORTAL_BOT_LLM_TEMPERATURE = float(
    os.getenv(
        "CLINIC_PORTAL_BOT_LLM_TEMPERATURE",
        str(CHATBOT_LLM_TEMPERATURE),
    )
)
CLINIC_PORTAL_BOT_LLM_TIMEOUT_SECONDS = float(
    os.getenv(
        "CLINIC_PORTAL_BOT_LLM_TIMEOUT_SECONDS",
        str(CHATBOT_LLM_TIMEOUT_SECONDS),
    )
)
CLINIC_PORTAL_BOT_LLM_MAX_RETRIES = int(
    os.getenv(
        "CLINIC_PORTAL_BOT_LLM_MAX_RETRIES",
        str(CHATBOT_LLM_MAX_RETRIES),
    )
)
CLINIC_PORTAL_BOT_SESSION_TTL_SECONDS = int(
    os.getenv("CLINIC_PORTAL_BOT_SESSION_TTL_SECONDS", "604800")
)
CLINIC_PORTAL_BOT_MAX_SESSION_MESSAGES = int(
    os.getenv("CLINIC_PORTAL_BOT_MAX_SESSION_MESSAGES", "20")
)
CLINIC_PORTAL_BOT_MAX_TOOL_ROUNDS = int(
    os.getenv("CLINIC_PORTAL_BOT_MAX_TOOL_ROUNDS", "6")
)
CLINIC_PORTAL_BOT_TURN_TIME_BUDGET_SECONDS = float(
    os.getenv("CLINIC_PORTAL_BOT_TURN_TIME_BUDGET_SECONDS", "45")
)
CLINIC_PORTAL_BOT_TOOL_RESULT_MAX_CHARS = int(
    os.getenv("CLINIC_PORTAL_BOT_TOOL_RESULT_MAX_CHARS", "4000")
)
CLINIC_PORTAL_BOT_REPLY_MAX_CHARS = int(
    os.getenv("CLINIC_PORTAL_BOT_REPLY_MAX_CHARS", "2500")
)
CLINIC_PORTAL_BOT_USER_INPUT_MAX_CHARS = int(
    os.getenv("CLINIC_PORTAL_BOT_USER_INPUT_MAX_CHARS", "2000")
)

# Vendor gateway — inbound HMAC (bot secrets) + outbound send API keys
VENDOR_PARENT_BOT_SECRET = os.getenv("VENDOR_PARENT_BOT_SECRET", "").strip()
VENDOR_CLINIC_BOT_SECRET = os.getenv("VENDOR_CLINIC_BOT_SECRET", "").strip()
VENDOR_PARENT_BOT_SECRET_OLD = os.getenv("VENDOR_PARENT_BOT_SECRET_OLD", "").strip()
VENDOR_CLINIC_BOT_SECRET_OLD = os.getenv("VENDOR_CLINIC_BOT_SECRET_OLD", "").strip()
VENDOR_GATEWAY_BASE_URL = os.getenv("VENDOR_GATEWAY_BASE_URL", "").strip()
VENDOR_PARENT_API_KEY = os.getenv("VENDOR_PARENT_API_KEY", "").strip()
VENDOR_CLINIC_API_KEY = os.getenv("VENDOR_CLINIC_API_KEY", "").strip()
# Patient login OTP outbound channel: clinic | parent (default parent)
_otp_channel = os.getenv("OTP_VENDOR_CHANNEL", "parent").strip().lower() or "parent"
OTP_VENDOR_CHANNEL = _otp_channel if _otp_channel in ("clinic", "parent") else "parent"
# Comma-separated phones that always receive a fixed OTP (any common PK format).
OTP_TEST_PHONES = os.getenv("OTP_TEST_PHONES", "923355562123").strip()
OTP_TEST_CODE = os.getenv("OTP_TEST_CODE", "123456").strip() or "123456"
OTP_RESEND_COOLDOWN_SECONDS = int(
    os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60") or "60"
)
# Stored for a later phase (status webhook not implemented yet)
VENDOR_PARENT_WEBHOOK_SECRET = os.getenv("VENDOR_PARENT_WEBHOOK_SECRET", "").strip()
VENDOR_CLINIC_WEBHOOK_SECRET = os.getenv("VENDOR_CLINIC_WEBHOOK_SECRET", "").strip()
DATA_UPLOAD_MAX_MEMORY_SIZE = int(
    os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", str(32 * 1024 * 1024))
)

# Celery (Redis broker; beat schedules follow-up reminders + subscription expiry)
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "").strip() or REDIS_URL
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "").strip() or CELERY_BROKER_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BEAT_SCHEDULE = {
    "send-follow-up-reminders": {
        "task": "appointments.send_follow_up_reminders",
        "schedule": crontab(minute=0, hour=8),
    },
    "expire-subscriptions": {
        "task": "billing.expire_subscriptions",
        "schedule": crontab(minute=5, hour=0),
    },
    "auto-cancel-expired-appointments": {
        "task": "appointments.auto_cancel_expired_appointments",
        "schedule": crontab(minute=5, hour=0),
    },
    "send-doctor-notifications": {
        "task": "notifications.send_doctor_notifications",
        "schedule": crontab(minute=0, hour=8),
    },
}

# Load production system checks (config.E001 / config.E002).
import config.checks  # noqa: E402,F401
