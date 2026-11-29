from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import IsAdminUser

api_v1 = [
    path("", include("apps.accounts.urls")),
    path("", include("apps.wallets.urls")),
    path("", include("apps.kyc.urls")),  # kyc/status/
    path("", include("apps.payouts.urls")),
    # Add each app's urls here as the parts land (wallets, transfers, ...).
]

urlpatterns = [
    path("", include("apps.core.urls")),  # /healthz/ and /readyz/
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1)),
]

if settings.API_DOCS_ENABLED:
    urlpatterns += [
        path(
            "api/schema/",
            SpectacularAPIView.as_view(permission_classes=[IsAdminUser]),
            name="api-schema",
        ),
        path(
            "api/docs/",
            SpectacularSwaggerView.as_view(url_name="api-schema", permission_classes=[IsAdminUser]),
            name="swagger-ui",
        ),
    ]
