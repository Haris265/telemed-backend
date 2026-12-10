import re

from rest_framework import serializers

from .models import ContactLead


class ContactLeadCreateSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=30)
    clinic_name = serializers.CharField(
        max_length=200, required=False, allow_blank=True
    )
    doctor_count = serializers.CharField(
        max_length=50, required=False, allow_blank=True
    )
    message = serializers.CharField(max_length=5000, required=False, allow_blank=True)
    source = serializers.CharField(max_length=50, required=False, allow_blank=True)
    # Honeypot: hidden on the form, bots fill it. Never persisted.
    website = serializers.CharField(required=False, allow_blank=True, write_only=True)

    def validate_full_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Full name is required.")
        return value

    def validate_email(self, value):
        return (value or "").strip().lower()

    def validate_phone(self, value):
        value = (value or "").strip()
        if len(re.sub(r"\D", "", value)) < 7:
            raise serializers.ValidationError("Enter a valid phone number.")
        return value

    def validate_clinic_name(self, value):
        return (value or "").strip()

    def validate_doctor_count(self, value):
        return (value or "").strip()

    def validate_message(self, value):
        return (value or "").strip()

    def validate_source(self, value):
        return (value or "").strip()


class ContactLeadSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContactLead
        fields = (
            "id",
            "uuid",
            "full_name",
            "email",
            "phone",
            "clinic_name",
            "doctor_count",
            "message",
            "source",
            "status",
            "notes",
            "auto_reply_sent_at",
            "notified_at",
            "ip_address",
            "user_agent",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ContactLeadUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContactLead
        fields = ("id", "status", "notes", "updated_at")
        read_only_fields = ("id", "updated_at")
