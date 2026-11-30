from django.urls import path

from tn25.sync.api import CaView, PairView, PullView

urlpatterns = [
    path("ca", CaView.as_view(), name="sync-ca"),
    path("pair", PairView.as_view(), name="sync-pair"),
    path("pull", PullView.as_view(), name="sync-pull"),
]
