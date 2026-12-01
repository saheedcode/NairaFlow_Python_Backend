from django.urls import path
from django.http import JsonResponse

from . import views

def home(request):
    return JsonResponse({
        "message": "NairaFlow API is running successfully"
    })

urlpatterns = [
    path("", home, name="home"),
    path("healthz/", views.healthz, name="healthz"),
    path("readyz/", views.readyz, name="readyz"),
]
