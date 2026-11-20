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
    path("api/patient/", include("patients.urls")),
    path("api/whatsapp/", include("whatsapp.urls")),
    path("api/assistant/", include("assistant.urls")),
    path("api/vendor/", include("assistant.vendor.urls")),
    path("api/superadmin/", include((superadmin_urlpatterns, "superadmin"))),
    path("api/clinic/", include((clinic_urlpatterns, "clinic"))),
    path(
        "api/media/protected/<path:path>",
        ProtectedMediaView.as_view(),
        name="protected-media",
    ),
]

if settings.DEBUG:
    # Serve non-PHI media in DEBUG; PHI must use /api/media/protected/.
    def _debug_public_media(request, path):
        if path.startswith(("visit_attachments/", "payment_slips/")):
            from django.http import HttpResponseForbidden

            return HttpResponseForbidden("Use /api/media/protected/ for PHI media.")
        return serve(request, path, document_root=settings.MEDIA_ROOT)

    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", _debug_public_media),
    ]
