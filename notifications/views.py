from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsDoctor, IsPatient

from .models import DeviceToken, PatientNotification
from .serializers import DeviceTokenSerializer, PatientNotificationSerializer


class DeviceTokenRegisterView(APIView):
    """Register/refresh an FCM device token for the logged-in patient."""

    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request):
        ser = DeviceTokenSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        token = ser.validated_data["token"]
        platform = ser.validated_data.get("platform", DeviceToken.Platform.ANDROID)
        device, created = DeviceToken.objects.update_or_create(
            token=token,
            defaults={
                "user": request.user,
                "platform": platform,
                "is_active": True,
            },
        )
        return Response(
            DeviceTokenSerializer(device).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request):
        token = (request.query_params.get("token") or "").strip()
        if not token:
            return Response(
                {"detail": "token query param is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        updated = DeviceToken.objects.filter(
            user=request.user, token=token
        ).update(is_active=False)
        if not updated:
            return Response(
                {"detail": "Device token not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({"detail": "Device token removed."})


class PatientNotificationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated, IsPatient]
    serializer_class = PatientNotificationSerializer

    def get_queryset(self):
        qs = PatientNotification.objects.filter(user=self.request.user)
        unread = (self.request.query_params.get("unread") or "").lower()
        if unread in ("1", "true", "yes"):
            qs = qs.filter(is_read=False)
        return qs.order_by("-created_at", "-id")


class PatientNotificationUnreadCountView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def get(self, request):
        count = PatientNotification.objects.filter(
            user=request.user, is_read=False
        ).count()
        return Response({"count": count})


class PatientNotificationReadView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request, pk):
        notification = PatientNotification.objects.filter(
            pk=pk, user=request.user
        ).first()
        if notification is None:
            return Response(
                {"detail": "Notification not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = timezone.now()
            notification.save(update_fields=["is_read", "read_at"])
        return Response(PatientNotificationSerializer(notification).data)


class PatientNotificationReadAllView(APIView):
    permission_classes = [IsAuthenticated, IsPatient]

    def post(self, request):
        updated = PatientNotification.objects.filter(
            user=request.user, is_read=False
        ).update(is_read=True, read_at=timezone.now())
        return Response({"updated": updated})


class DoctorDeviceTokenRegisterView(DeviceTokenRegisterView):
    permission_classes = [IsAuthenticated, IsDoctor]


class DoctorNotificationListView(PatientNotificationListView):
    permission_classes = [IsAuthenticated, IsDoctor]


class DoctorNotificationUnreadCountView(PatientNotificationUnreadCountView):
    permission_classes = [IsAuthenticated, IsDoctor]


class DoctorNotificationReadView(PatientNotificationReadView):
    permission_classes = [IsAuthenticated, IsDoctor]


class DoctorNotificationReadAllView(PatientNotificationReadAllView):
    permission_classes = [IsAuthenticated, IsDoctor]
