"""Production configuration system checks (run with `manage.py check --deploy`)."""

from django.core.checks import Error, Tags, Warning, register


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


@register(Tags.security, deploy=True)
def check_email_configuration(app_configs, **kwargs):
    from django.conf import settings

    if settings.DEBUG:
        return []

    warnings = []
    if not (getattr(settings, "EMAIL_HOST", "") or "").strip():
        warnings.append(
            Warning(
                "EMAIL_HOST is empty with DEBUG=False; contact-form emails "
                "will not be delivered.",
                id="config.W001",
            )
        )
    if not getattr(settings, "CONTACT_NOTIFY_EMAILS", []):
        warnings.append(
            Warning(
                "CONTACT_NOTIFY_EMAILS is empty; new leads will not notify "
                "the sales team.",
                id="config.W002",
            )
        )
    return warnings
