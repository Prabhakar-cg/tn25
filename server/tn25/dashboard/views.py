"""Owner pages (US1, US2 pairing). Minimal on purpose for M1 (plan decision 2).

Every view works on the logged-in owner's business only. Row-level security (set by
``BusinessScopeMiddleware``) is the second lock behind these filters.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, time, timedelta
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, models, transaction
from django.http import Http404, HttpRequest, HttpResponse, StreamingHttpResponse
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from tn25.audit import log as audit
from tn25.billing.models import Bill, CreditNote, Shift, sold_out_keys
from tn25.business.models import Business, Counter, Outlet, Staff
from tn25.core import rls
from tn25.core.businessday import business_day
from tn25.dashboard import audit_list, exports, forms, sales
from tn25.dashboard import menu_import as menu_import_
from tn25.menu.models import Category, MenuItem
from tn25.seating.models import Area, Table
from tn25.sync.api import ca_fingerprint, server_ca_pem
from tn25.sync.models import PAIRING_LIFETIME, DeviceToken, Pairing, digest, normalise_code

View = Callable[..., HttpResponseBase]
PAGE_SIZE = 50  # every long owner list is paged (T641)


def owner_view(view: Callable[..., HttpResponseBase]) -> View:
    """Login required, server mode only, and the owner must have set up a business."""

    @wraps(view)
    @login_required
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        if settings.IS_COUNTER:
            raise Http404
        business_id = getattr(request, "business_id", None)
        if business_id is None:
            return redirect("owner-setup")
        business = Business.objects.get(pk=business_id)
        return view(request, business, *args, **kwargs)

    return wrapper


def lock_business(business: Business) -> None:
    """Hold the business row until the transaction ends (PostgreSQL; SQLite writes in turn)."""
    Business.objects.select_for_update().filter(pk=business.pk).exists()


def _snapshot(obj: models.Model, fields: list[str]) -> dict[str, Any]:
    return {name: _plain(getattr(obj, name)) for name in fields}


def _plain(value: Any) -> Any:
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, models.Model):
        return str(value.pk)
    return value


@login_required
def setup(request: HttpRequest) -> HttpResponse:
    """First login: create the business, its main outlet, first counter and owner PIN."""
    if settings.IS_COUNTER:
        raise Http404
    if getattr(request, "business_id", None) is not None:
        return redirect("owner-home")
    form = forms.SetupForm(request.POST or None)
    pin_form = forms.PinFields(request.POST or None)
    if request.method == "POST" and form.is_valid() and pin_form.is_valid():
        try:
            with rls.bypass(), transaction.atomic():
                business = form.save(commit=False)
                business.owner = request.user  # type: ignore[assignment]
                business.save()
                outlet = Outlet.objects.create(business=business, name=business.name)
                Counter.objects.create(business=business, outlet=outlet, name=_("Counter 1"))
                owner = Staff(business=business, name=form.cleaned_data["owner_name"], role="owner")
                owner.set_pin(pin_form.cleaned_data["pin"])
                owner.save()
                audit.record(business.id, "business.created", business, user=request.user)
        except IntegrityError:
            # A second tab or a double click already created this owner's business.
            if not Business.objects.filter(owner=request.user.pk).exists():
                raise
            return redirect("owner-home")
        for warning in form.warnings:
            messages.warning(request, warning)
        messages.success(request, _("Your business is ready. Next, add your menu."))
        return redirect("owner-home")
    return render(request, "owner/setup.html", {"form": form, "pin_form": pin_form})


def _picked_day(request: HttpRequest, today: date) -> date:
    """The ``?day=`` asked for, or today; never a day after today."""
    try:
        day = date.fromisoformat(request.GET["day"])
    except (KeyError, ValueError):
        return today
    return min(day, today)


@owner_view
def home(request: HttpRequest, business: Business) -> HttpResponse:
    """The owner's dashboard: a business day's sales as the counters sync them (US8, T601-T604)."""
    today = business_day(timezone.now(), business.day_cutoff)
    day = _picked_day(request, today)
    counters = list(Counter.objects.filter(business=business).select_related("outlet"))
    counter = next((c for c in counters if str(c.pk) == request.GET.get("counter")), None)
    context = {
        "business": business,
        "sales": sales.day_sales(business, day, counter),
        "today": today,
        "yesterday": today - timedelta(days=1),
        "previous": day - timedelta(days=1),
        "next": day + timedelta(days=1) if day < today else None,
        "counters": counters,
        "picked": counter,
        "by_counter": sales.by_counter(business, day)
        if counter is None and len(counters) > 1
        else [],
    }
    if request.headers.get("HX-Request"):
        return render(request, "owner/_sales.html", context)
    context["counts"] = {
        "categories": Category.objects.filter(business=business, hidden=False).count(),
        "items": MenuItem.objects.filter(business=business, hidden=False).count(),
        "tables": Table.objects.filter(business=business, hidden=False).count(),
        "cashiers": Staff.objects.filter(business=business, hidden=False, role="cashier").count(),
        "counters": len([c for c in counters if not c.hidden]),
    }
    return render(request, "owner/home.html", context)


BUSINESS_FIELDS = forms.BusinessForm.Meta.fields


@owner_view
def business_edit(request: HttpRequest, business: Business) -> HttpResponse:
    before = _snapshot(business, BUSINESS_FIELDS)
    form = forms.BusinessForm(request.POST or None, instance=business)
    if request.method == "POST" and form.is_valid():
        business = form.save()
        old, new = audit.changes(before, _snapshot(business, BUSINESS_FIELDS))
        if new:
            audit.record(
                business.id, "business.changed", business, user=request.user, before=old, after=new
            )
        for warning in form.warnings:
            messages.warning(request, warning)
        messages.success(request, _("Saved."))
        return redirect("owner-business")
    return render(request, "owner/form.html", {"form": form, "title": _("Business and GST")})


# Menu -------------------------------------------------------------------------------------


@owner_view
def items(request: HttpRequest, business: Business) -> HttpResponse:
    categories = list(
        Category.objects.filter(business=business).prefetch_related("items__variants")
    )
    # Sold-out switches pressed at the counter arrive with the push (T223).
    off = sold_out_keys(business.pk, business_day(timezone.now(), business.day_cutoff))
    query = request.GET.get("q", "").strip()
    total = 0
    for category in categories:
        shown = []
        for item in category.items.all():
            total += 1
            if query and not _matches(item, query):
                continue
            item.sold_out = (item.pk, None) in off  # type: ignore[attr-defined]
            for variant in item.variants.all():
                variant.sold_out = (item.pk, variant.pk) in off  # type: ignore[attr-defined]
            shown.append(item)
        category.shown = shown  # type: ignore[attr-defined]
    if query:
        categories = [c for c in categories if c.shown]  # type: ignore[attr-defined]
    form = forms.CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        category = form.save(commit=False)
        category.business = business
        category.save()
        messages.success(request, _("Category added."))
        return redirect("owner-items")
    return render(
        request,
        "owner/items.html",
        {"categories": categories, "form": form, "query": query, "searchable": total > 50 or query},
    )


def _matches(item: MenuItem, query: str) -> bool:
    """Search by name, short name or code, including the item's variants (T641)."""
    needle = query.casefold()
    texts = [item.name, item.short_name, item.code]
    texts += [text for v in item.variants.all() for text in (v.name, v.code)]
    return any(needle in text.casefold() for text in texts if text)


@owner_view
def category_edit(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    category = get_object_or_404(Category, pk=pk, business=business)
    form = forms.CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("owner-items")
    return render(request, "owner/form.html", {"form": form, "title": _("Edit category")})


ITEM_AUDIT_FIELDS = [
    "name",
    "price",
    "price_includes_gst",
    "gst_rate_bp",
    "hsn_sac",
    "packing_charge",
]


@owner_view
def item_edit(request: HttpRequest, business: Business, pk: str | None = None) -> HttpResponse:
    item = (
        get_object_or_404(MenuItem, pk=pk, business=business) if pk else MenuItem(business=business)
    )
    if not pk and not Category.objects.filter(business=business, hidden=False).exists():
        messages.warning(request, _("Add a category first."))
        return redirect("owner-items")
    before: dict[str, Any] = {}
    variant_prices: dict[Any, tuple[int, int]] = {}
    data = request.POST or None
    form = forms.MenuItemForm(data, instance=item, business=business)
    formset = forms.VariantFormSet(
        data, instance=item, form_kwargs={"business": business}, prefix="variants"
    )
    saved = False
    if request.method == "POST":
        with transaction.atomic():
            # T201: one code check and save at a time per business, so two owners saving at
            # once cannot both take the same item code.
            lock_business(business)
            if pk:
                # Read the "before" values under the lock, so the audit shows what this save
                # actually replaced even if another owner saved a moment earlier.
                item.refresh_from_db()
                before = _snapshot(item, ITEM_AUDIT_FIELDS)
                variant_prices = {v.pk: (v.price, v.packing_charge) for v in item.variants.all()}
            if (
                form.is_valid()
                and formset.is_valid()
                and forms.check_codes_in_one_submission(form, formset)
            ):
                item = form.save()
                for variant in formset.save(commit=False):
                    variant.business = business
                    variant.item = item
                    variant.save()
                    old_price = variant_prices.get(variant.pk)
                    if old_price and old_price != (variant.price, variant.packing_charge):
                        audit.record(
                            business.id,
                            "price.changed",
                            variant,
                            user=request.user,
                            before={"price": old_price[0], "packing_charge": old_price[1]},
                            after={
                                "price": variant.price,
                                "packing_charge": variant.packing_charge,
                            },
                        )
                if pk:
                    old, new = audit.changes(before, _snapshot(item, ITEM_AUDIT_FIELDS))
                    if new:
                        audit.record(
                            business.id,
                            "item.changed",
                            item,
                            user=request.user,
                            before=old,
                            after=new,
                        )
                saved = True
    if saved:
        messages.success(request, _("Saved %(name)s.") % {"name": item.name})
        return redirect("owner-items")
    title = _("Edit item") if pk else _("Add item")
    return render(
        request, "owner/item_form.html", {"form": form, "formset": formset, "title": title}
    )


# Seating ----------------------------------------------------------------------------------


@owner_view
def tables(request: HttpRequest, business: Business) -> HttpResponse:
    areas = Area.objects.filter(business=business).prefetch_related("tables")
    area_form = forms.AreaForm(request.POST if "add_area" in request.POST else None, prefix="area")
    table_form = forms.TableForm(
        request.POST if "add_table" in request.POST else None, business=business, prefix="table"
    )
    if request.method == "POST":
        if "add_area" in request.POST and area_form.is_valid():
            area = area_form.save(commit=False)
            area.business = business
            area.save()
            messages.success(request, _("Area added."))
            return redirect("owner-tables")
        if "add_table" in request.POST and table_form.is_valid():
            table = table_form.save(commit=False)
            table.business = business
            table.save()
            messages.success(request, _("Table added."))
            return redirect("owner-tables")
    return render(
        request,
        "owner/tables.html",
        {"areas": areas, "area_form": area_form, "table_form": table_form},
    )


@owner_view
def table_edit(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    table = get_object_or_404(Table, pk=pk, business=business)
    form = forms.TableForm(request.POST or None, instance=table, business=business)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("owner-tables")
    return render(request, "owner/form.html", {"form": form, "title": _("Edit table")})


@owner_view
def area_edit(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    area = get_object_or_404(Area, pk=pk, business=business)
    form = forms.AreaForm(request.POST or None, instance=area)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("owner-tables")
    return render(request, "owner/form.html", {"form": form, "title": _("Edit area")})


# Staff ------------------------------------------------------------------------------------


@owner_view
def staff(request: HttpRequest, business: Business) -> HttpResponse:
    people = Staff.objects.filter(business=business).order_by("role", "name")
    return render(request, "owner/staff.html", {"people": people})


@owner_view
def staff_edit(request: HttpRequest, business: Business, pk: str | None = None) -> HttpResponse:
    person = (
        get_object_or_404(Staff, pk=pk, business=business)
        if pk
        else Staff(business=business, role=Staff.Role.CASHIER)
    )
    form = forms.StaffForm(request.POST or None, instance=person)
    pin_form = forms.PinFields(request.POST or None, required=not pk)
    if request.method == "POST" and form.is_valid() and pin_form.is_valid():
        person = form.save(commit=False)
        new_pin = pin_form.cleaned_data.get("pin")
        if new_pin:
            person.set_pin(new_pin)
        person.save()
        if new_pin and pk:
            audit.record(business.id, "pin.changed", person, user=request.user)
        messages.success(request, _("Saved %(name)s.") % {"name": person.name})
        return redirect("owner-staff")
    title = _("Edit %(name)s") % {"name": person.name} if pk else _("Add cashier")
    return render(
        request,
        "owner/staff_form.html",
        {"form": form, "pin_form": pin_form, "title": title, "editing": bool(pk)},
    )


# Hide / show (never delete, FR-009) -------------------------------------------------------

# What can be hidden, and the list page its Hide button sits on (where the owner returns).
HIDEABLE: dict[str, tuple[type[models.Model], str]] = {
    "category": (Category, "owner-items"),
    "item": (MenuItem, "owner-items"),
    "area": (Area, "owner-tables"),
    "table": (Table, "owner-tables"),
    "staff": (Staff, "owner-staff"),
    "counter": (Counter, "owner-counters"),
}


@require_POST
@owner_view
def toggle_hidden(request: HttpRequest, business: Business, kind: str, pk: str) -> HttpResponse:
    if kind not in HIDEABLE:
        raise Http404
    model, list_page = HIDEABLE[kind]
    obj: Any = get_object_or_404(model, pk=pk, business=business)
    if kind == "staff" and obj.role == Staff.Role.OWNER:
        messages.warning(request, _("The owner cannot be hidden."))
    else:
        obj.hidden = not obj.hidden
        obj.save()
        audit.record(
            business.id, f"{kind}.hidden" if obj.hidden else f"{kind}.shown", obj, user=request.user
        )
    return redirect(list_page)


# Counters and pairing (US2) ---------------------------------------------------------------


@owner_view
def counters(request: HttpRequest, business: Business) -> HttpResponse:
    rows = Counter.objects.filter(business=business).prefetch_related("device_tokens")
    form = forms.CounterForm(request.POST or None, business=business)
    if request.method == "POST" and form.is_valid():
        counter = form.save(commit=False)
        counter.business = business
        counter.outlet = Outlet.objects.filter(business=business).earliest("created_at")
        counter.save()
        messages.success(request, _("Counter added."))
        return redirect("owner-counters")
    settings_forms = [(c, forms.CounterSettingsForm(instance=c, prefix=str(c.pk))) for c in rows]
    return render(
        request,
        "owner/counters.html",
        {"counters": settings_forms, "form": form},
    )


@require_POST
@owner_view
def counter_settings(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    """Kitchen tickets and tokens for one counter (T323). Counters pull the change."""
    counter = get_object_or_404(Counter, pk=pk, business=business)
    old = {"kitchen_tickets": counter.kitchen_tickets, "tokens_enabled": counter.tokens_enabled}
    form = forms.CounterSettingsForm(request.POST, instance=counter, prefix=str(counter.pk))
    if form.is_valid():
        form.save()
        new = {"kitchen_tickets": counter.kitchen_tickets, "tokens_enabled": counter.tokens_enabled}
        before, after = audit.changes(old, new)
        if after:
            audit.record(
                business.id,
                "counter.changed",
                counter,
                user=request.user,
                before=before,
                after=after,
            )
        messages.success(request, _("Counter settings saved."))
    else:
        messages.error(request, _("Check the counter settings."))
    return redirect("owner-counters")


@require_POST
@owner_view
def pair_counter(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    counter = get_object_or_404(Counter, pk=pk, business=business, hidden=False)
    code = Pairing.new_code()
    Pairing.objects.create(
        business=business,
        counter=counter,
        code_hash=digest(normalise_code(code)),
        expires_at=timezone.now() + PAIRING_LIFETIME,
        created_by=request.user if request.user.is_authenticated else None,
    )
    audit.record(business.id, "counter.pairing_code", counter, user=request.user)
    pem = server_ca_pem()
    return render(
        request,
        "owner/pairing.html",
        {
            "counter": counter,
            "code": code,
            "minutes": int(PAIRING_LIFETIME.total_seconds() // 60),
            "fingerprint": ca_fingerprint(pem) if pem else "",
            "server_url": request.build_absolute_uri("/").rstrip("/"),
        },
    )


@require_POST
@owner_view
def revoke_token(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    token = get_object_or_404(DeviceToken, pk=pk, business=business)
    if token.revoked_at is None:
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at", "updated_at"])
        audit.record(business.id, "counter.revoked", token.counter, user=request.user)
        messages.success(request, _("The counter can no longer sync until it is paired again."))
    return redirect("owner-counters")


@owner_view
def bills(request: HttpRequest, business: Business) -> HttpResponse:
    """Bills that counters have sent, one business day at a time (T234). Totals come in M6."""
    today = business_day(timezone.now(), business.day_cutoff)
    try:
        day = date.fromisoformat(request.GET.get("day", "")) if request.GET.get("day") else today
    except ValueError:
        day = today
    day_bills = (
        Bill.objects.filter(business=business, business_day=day)
        .select_related("counter", "cashier", "cancellation")
        .order_by("counter__name", "sequence")
    )
    page = Paginator(day_bills, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "owner/bills.html",
        {
            "bills": page.object_list,
            "page": page,
            "day": day,
            "day_iso": day.isoformat(),
            "today": today,
            "previous": day - timedelta(days=1),
            "next": day + timedelta(days=1) if day < today else None,
        },
    )


@owner_view
def bill_detail(request: HttpRequest, business: Business, pk: str) -> HttpResponse:
    bill = get_object_or_404(
        Bill.objects.select_related("counter", "cashier", "shift"), pk=pk, business=business
    )
    return render(
        request,
        "owner/bill_detail.html",
        {
            "bill": bill,
            "lines": bill.lines.all(),
            "payments": bill.payments.all(),
            "cancel": getattr(bill, "cancellation", None),
            "credit_notes": CreditNote.objects.filter(bill=bill)
            .select_related("approved_by", "staff")
            .prefetch_related("lines"),
        },
    )


@owner_view
def shifts(request: HttpRequest, business: Business) -> HttpResponse:
    """Shifts sent by counters, newest first: expected, counted and the difference (T424)."""
    rows = (
        Shift.objects.filter(business=business)
        .select_related("counter", "opened_by", "closed_by", "count")
        .order_by("-created_at")
    )
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "owner/shifts.html", {"shifts": page.object_list, "page": page})


@owner_view
def audit_events(request: HttpRequest, business: Business) -> HttpResponse:
    """Every sensitive action, newest first, filtered by date, type and counter (FR-037, T610)."""
    today = timezone.localdate()
    filters = audit_list.parse_filters(request.GET, business, today)
    page = Paginator(audit_list.events(business, filters), audit_list.PAGE_SIZE).get_page(
        request.GET.get("page")
    )
    return render(
        request,
        "owner/audit.html",
        {
            "filters": filters,
            "page": page,
            "rows": audit_list.rows(business, list(page.object_list)),
            "types": [(key, label) for key, (label, _actions) in audit_list.TYPES.items()],
            "counters": Counter.objects.filter(business=business).order_by("name"),
        },
    )


def _export_range(request: HttpRequest, business: Business) -> exports.Range | None:
    today = business_day(timezone.now(), business.day_cutoff)
    try:
        start = date.fromisoformat(request.GET.get("start", ""))
        end = date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        return None
    if start > end:
        return None
    counter = audit_list.parse_filters(request.GET, business, today).counter
    return exports.Range(start=start, end=min(end, today), counter=counter)


@owner_view
def export(request: HttpRequest, business: Business) -> HttpResponse:
    """Download bills and a GST summary for the accountant (FR-036, T632)."""
    today = business_day(timezone.now(), business.day_cutoff)
    chosen = _export_range(request, business) or exports.Range(today.replace(day=1), today)
    return render(
        request,
        "owner/export.html",
        {
            "chosen": chosen,
            "today": today,
            "quick": exports.quick_ranges(today),
            "counters": Counter.objects.filter(business=business).order_by("name"),
            "composition": business.gst_scheme == Business.GstScheme.COMPOSITION,
        },
    )


@owner_view
def export_download(request: HttpRequest, business: Business, kind: str) -> HttpResponseBase:
    if kind not in ("bills", "gst"):
        raise Http404
    chosen = _export_range(request, business)
    if chosen is None:
        messages.warning(request, _("Choose a start date on or before the end date."))
        return redirect("owner-export")
    rows = exports.bill_rows if kind == "bills" else exports.gst_rows
    audit.record(
        business.id,
        "export.downloaded",
        None,
        user=request.user,
        counter=chosen.counter,
        after={"file": kind, "from": chosen.start.isoformat(), "to": chosen.end.isoformat()},
    )
    response = StreamingHttpResponse(
        exports.stream(rows(business, chosen)), content_type="text/csv; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="{chosen.filename(kind)}"'
    return response


IMPORT_KEY = "menu_import"


@owner_view
def menu_import(request: HttpRequest, business: Business) -> HttpResponse:
    """Add or change many menu items from a CSV file: preview first, then one save (T640)."""
    plan = None
    error = ""
    if request.method == "POST" and request.POST.get("confirm"):
        text = request.session.get(IMPORT_KEY)
        if not text:
            messages.warning(request, _("Upload the file again."))
            return redirect("owner-menu-import")
        plan = menu_import_.plan(text, business)
        if plan.ok:
            done = menu_import_.apply(plan, business, request.user)
            del request.session[IMPORT_KEY]
            messages.success(
                request,
                _(
                    "Menu imported: %(added)d added, %(changed)d changed. "
                    "Counters get it at the next sync."
                )
                % done,
            )
            return redirect("owner-items")
    elif request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            error = _("Choose a CSV file.")
        elif upload.size and upload.size > menu_import_.MAX_BYTES:
            error = _("The file is larger than 1 MB.")
        else:
            text = menu_import_.decode(upload.read())
            if text is None:
                error = _('Save the file as "CSV UTF-8" in Excel, so Tamil names are kept.')
            else:
                plan = menu_import_.plan(text, business)
                request.session[IMPORT_KEY] = text
    return render(request, "owner/menu_import.html", {"plan": plan, "error": error})


@owner_view
def menu_import_sample(request: HttpRequest, business: Business) -> HttpResponse:
    response = HttpResponse(
        exports.BOM + menu_import_.SAMPLE, content_type="text/csv; charset=utf-8"
    )
    response["Content-Disposition"] = 'attachment; filename="tn25-menu-sample.csv"'
    return response
