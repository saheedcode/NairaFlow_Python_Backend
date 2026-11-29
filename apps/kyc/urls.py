from django.urls import path

from . import views

urlpatterns = [
    path("kyc/status/", views.KYCStatusView.as_view(), name="kyc-status"),
]
