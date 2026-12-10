from django.contrib import admin

from .models import ContactLead


@admin.register(ContactLead)
class ContactLeadAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "full_name",
        "email",
        "clinic_name",
        "doctor_count",
        "status",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("full_name", "email", "phone", "clinic_name")
    readonly_fields = (
        "uuid",
        "auto_reply_sent_at",
        "notified_at",
        "ip_address",
        "user_agent",
        "created_at",
        "updated_at",
    )
