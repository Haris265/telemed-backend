"""Production configuration system checks (run with `manage.py check --deploy`)."""

from django.core.checks import Error, Tags, register


@register(Tags.security, deploy=True)
def check_production_secrets(app_configs, **kwargs):
    from django.conf import settings

    errors = []
    if settings.DEBUG:
        return errors

    secret = getattr(settings, "SECRET_KEY", "") or ""
    if secret in ("", "unsafe-dev-secret"):
        errors.append(
            Error(
                "DJANGO_SECRET_KEY must be set to a strong value when DEBUG=False.",
                id="config.E001",
            )
        )

    fernet = (getattr(settings, "META_TOKEN_FERNET_KEY", "") or "").strip()
    if not fernet:
        errors.append(
            Error(
                "META_TOKEN_FERNET_KEY is required when DEBUG=False "
                "(WhatsApp/assistant token encryption).",
                id="config.E002",
            )
        )
    return errors
