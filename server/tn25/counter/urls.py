from django.urls import path

from tn25.counter import billing_views as billing
from tn25.counter import views

urlpatterns = [
    path("", views.home, name="counter-home"),
    path("pair/", views.pair, name="counter-pair"),
    path("status/", views.status, name="counter-status"),
    path("sync-now/", views.sync_now, name="counter-sync-now"),
    path("login/", billing.login, name="counter-login"),
    path("lock/", billing.lock, name="counter-lock"),
    path("shift/open/", billing.shift_open, name="counter-shift-open"),
    path("bill/", billing.billing, name="counter-billing"),
    path("bill/add/", billing.add, name="counter-add"),
    path("bill/code/", billing.code, name="counter-code"),
    path("bill/line/<uuid:pk>/", billing.line, name="counter-line"),
    path("bill/type/", billing.bill_type, name="counter-bill-type"),
    path("bill/clear/", billing.clear, name="counter-clear"),
    path("bill/pay/", billing.pay, name="counter-pay"),
    path("bill/send/", billing.send, name="counter-send"),
    path("bill/print-table/", billing.print_table_bill, name="counter-print-table"),
    path("bill/table-cash/", billing.table_cash, name="counter-table-cash"),
    path("bill/line/<uuid:pk>/remove-sent/", billing.remove_sent, name="counter-remove-sent"),
    path("bill/move/", billing.move, name="counter-move"),
    path("tables/", billing.tables, name="counter-tables"),
    path("tables/<uuid:pk>/open/", billing.table_open, name="counter-table-open"),
    path("kitchen/<uuid:pk>/print/", billing.kitchen_print, name="counter-kitchen-print"),
    path("bills/<uuid:pk>/print/", billing.bill_print, name="counter-bill-print"),
    path("bills/", billing.recent, name="counter-recent"),
    path("sold-out/", billing.sold_out, name="counter-sold-out"),
]
