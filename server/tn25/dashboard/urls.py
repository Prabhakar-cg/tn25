from django.urls import path

from tn25.dashboard import views

urlpatterns = [
    path("", views.home, name="owner-home"),
    path("setup/", views.setup, name="owner-setup"),
    path("business/", views.business_edit, name="owner-business"),
    path("menu/", views.items, name="owner-items"),
    path("menu/import/", views.menu_import, name="owner-menu-import"),
    path("menu/import/sample.csv", views.menu_import_sample, name="owner-menu-sample"),
    path("menu/categories/<uuid:pk>/", views.category_edit, name="owner-category"),
    path("menu/items/add/", views.item_edit, name="owner-item-add"),
    path("menu/items/<uuid:pk>/", views.item_edit, name="owner-item"),
    path("tables/", views.tables, name="owner-tables"),
    path("tables/areas/<uuid:pk>/", views.area_edit, name="owner-area"),
    path("tables/<uuid:pk>/", views.table_edit, name="owner-table"),
    path("staff/", views.staff, name="owner-staff"),
    path("staff/add/", views.staff_edit, name="owner-staff-add"),
    path("staff/<uuid:pk>/", views.staff_edit, name="owner-staff-edit"),
    path("counters/", views.counters, name="owner-counters"),
    path("bills/", views.bills, name="owner-bills"),
    path("bills/<uuid:pk>/", views.bill_detail, name="owner-bill"),
    path("shifts/", views.shifts, name="owner-shifts"),
    path("audit/", views.audit_events, name="owner-audit"),
    path("export/", views.export, name="owner-export"),
    path("export/<str:kind>.csv", views.export_download, name="owner-export-file"),
    path("counters/<uuid:pk>/settings/", views.counter_settings, name="owner-counter-settings"),
    path("counters/<uuid:pk>/pair/", views.pair_counter, name="owner-counter-pair"),
    path("counters/tokens/<uuid:pk>/revoke/", views.revoke_token, name="owner-token-revoke"),
    path("hide/<str:kind>/<uuid:pk>/", views.toggle_hidden, name="owner-toggle-hidden"),
]
