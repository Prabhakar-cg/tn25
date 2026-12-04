from django.urls import path

from tn25.counter import billing_views as billing
from tn25.counter import control_views as control
from tn25.counter import print_views as printing
from tn25.counter import shift_views as shifts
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
    # M4: owner-approved control (US5) and shifts (US6)
    path("bill/discount/", control.discount, name="counter-discount"),
    path("bill/discount/clear/", control.discount_clear, name="counter-discount-clear"),
    path("bills/find/", control.find, name="counter-find"),
    path("bills/<uuid:pk>/", control.bill, name="counter-bill"),
    path("bills/<uuid:pk>/cancel/", control.cancel, name="counter-cancel"),
    path("bills/<uuid:pk>/reprint/", control.reprint, name="counter-reprint"),
    path("bills/<uuid:pk>/credit/", control.credit, name="counter-credit"),
    path("credit-notes/<uuid:pk>/print/", control.credit_print, name="counter-credit-print"),
    path("shift/", shifts.shift, name="counter-shift"),
    path("shift/cash-out/", shifts.cash_out, name="counter-cash-out"),
    path("shift/close/", shifts.close, name="counter-shift-close"),
    path("shift/<uuid:pk>/report/", shifts.shift_report, name="counter-shift-report"),
    path("day/close/", shifts.close_day, name="counter-day-close"),
    path("day/<uuid:pk>/report/", shifts.day_report, name="counter-day-report"),
    path("pause/", shifts.pause, name="counter-pause"),
    # M5: printers (US7)
    path("print/status/", printing.status, name="counter-print-status"),
    path("print/<uuid:pk>/retry/", printing.retry, name="counter-print-retry"),
    path("print/<uuid:pk>/again/", printing.print_again, name="counter-print-again"),
    path("printers/", printing.printers, name="counter-printers"),
    path("printers/test-page/", printing.test_print, name="counter-printer-test-page"),
    path("printers/<str:role>/", printing.printer, name="counter-printer"),
]
