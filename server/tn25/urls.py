from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from tn25.core.views import healthz, root

urlpatterns = [
    path("", root, name="root"),
    path("healthz", healthz, name="healthz"),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/sync/", include("tn25.sync.urls")),
    path("accounts/", include("allauth.urls")),
    path("owner/", include("tn25.dashboard.urls")),
    path("counter/", include("tn25.counter.urls")),
    path("admin/", admin.site.urls),
]
