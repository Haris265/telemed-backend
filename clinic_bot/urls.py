from django.urls import path

from . import views

app_name = "clinic_bot"

urlpatterns = [
    path("chat/", views.ClinicBotChatView.as_view(), name="chat"),
    path("book-slot/", views.ClinicBotBookSlotView.as_view(), name="book-slot"),
    path("reset/", views.ClinicBotResetView.as_view(), name="reset"),
]
