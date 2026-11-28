from django.contrib import admin
from django.urls import path
from drf_spectacular.views import SpectacularAPIView

from tn25.core.views import healthz

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("admin/", admin.site.urls),
]
