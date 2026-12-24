from rest_framework import serializers

from .models import DeviceToken, PatientNotification


class DeviceTokenSerializer(serializers.ModelSerializer):
    token = serializers.CharField(max_length=255)

    class Meta:
        model = DeviceToken
        fields = (
            "id",
            "token",
            "platform",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "is_active", "created_at", "updated_at")

    def validate_token(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("token is required.")
        return value


class PatientNotificationSerializer(serializers.ModelSerializer):
    appointment_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = PatientNotification
        fields = (
            "id",
            "kind",
            "title",
            "body",
            "data",
            "appointment_id",
            "is_read",
            "read_at",
            "created_at",
        )
        read_only_fields = fields
