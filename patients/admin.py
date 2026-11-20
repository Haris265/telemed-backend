from django.contrib import admin

from .models import PatientProfile, SymptomCheck


@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "mr_number", "phone", "is_verified", "user", "created_at")
    search_fields = ("name", "phone", "mr_number")
    list_filter = ("is_verified",)
    raw_id_fields = ("user",)
    readonly_fields = ("mr_number", "uuid", "created_at", "updated_at")


@admin.register(SymptomCheck)
class SymptomCheckAdmin(admin.ModelAdmin):
    list_display = ("patient", "urgency", "created_at")
    search_fields = ("patient__name", "patient__phone", "symptoms_text")
    list_filter = ("urgency",)
    raw_id_fields = ("patient",)
    filter_horizontal = ("recommended_specialities",)
