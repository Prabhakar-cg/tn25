from django.urls import path

from tn25.counter import views

urlpatterns = [
    path("", views.home, name="counter-home"),
    path("pair/", views.pair, name="counter-pair"),
    path("status/", views.status, name="counter-status"),
    path("sync-now/", views.sync_now, name="counter-sync-now"),
]
