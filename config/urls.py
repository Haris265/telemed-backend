from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

from billing.urls import clinic_urlpatterns, superadmin_urlpatterns
from catalog.urls import doctor_urlpatterns
from config.media_views import ProtectedMediaView

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/admin/", include("catalog.urls")),
    path("api/doctor/", include((doctor_urlpatterns, "doctor"))),
    path("api/doctor/", include("notifications.doctor_urls")),
    path("api/patient/", include("patients.urls")),
    path("api/patient/", include("notifications.urls")),
    path("api/public/", include("leads.urls")),
    path("api/whatsapp/", include("whatsapp.urls")),
    path("api/assistant/", include("assistant.urls")),
    path("api/vendor/", include("assistant.vendor.urls")),
    path("api/superadmin/", include((superadmin_urlpatterns, "superadmin"))),
    path("api/clinic/", include((clinic_urlpatterns, "clinic"))),
    path("api/clinic-bot/", include("clinic_bot.urls")),
    path(
        "api/media/protected/<path:path>",
        ProtectedMediaView.as_view(),
        name="protected-media",
    ),
]

def _public_media(request, path):
    # No nginx: serve non-PHI media from Django. PHI stays on /api/media/protected/.
    if path.startswith(("visit_attachments/", "payment_slips/")):
        from django.http import HttpResponseForbidden

        return HttpResponseForbidden("Use /api/media/protected/ for PHI media.")
    return serve(request, path, document_root=settings.MEDIA_ROOT)


urlpatterns += [
    re_path(r"^media/(?P<path>.*)$", _public_media),
]
