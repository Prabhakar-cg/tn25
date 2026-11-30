"""Cashier screen (counter mode): pairing, offline menu and sync status (US2).

Billing arrives in M2. Nothing here waits for the network except the pairing steps, which
the owner runs once.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django import forms
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from tn25.business.models import Business, Counter
from tn25.counter.client import SyncError, fetch_ca
from tn25.counter.models import CounterConfig
from tn25.counter.sync import complete_pairing, pull
from tn25.menu.models import Category
from tn25.sync.api import ca_fingerprint


def counter_view(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not settings.IS_COUNTER:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper


class ServerForm(forms.Form):
    server_url = forms.URLField(
        label=gettext_lazy("Server address"),
        help_text=gettext_lazy(
            "Shown on the owner's pairing page, for example https://raspian.local"
        ),
        assume_scheme="https",
    )


class CodeForm(forms.Form):
    fingerprint_ok = forms.BooleanField(
        label=gettext_lazy("The fingerprint matches the owner's pairing page"), required=False
    )
    code = forms.CharField(label=gettext_lazy("Pairing code"), max_length=20)


@counter_view
def home(request: HttpRequest) -> HttpResponse:
    config = CounterConfig.load()
    business_id, counter_id = config.business_id, config.counter_id
    if business_id is None or counter_id is None or not config.first_pull_done:
        return redirect("counter-pair")
    business = Business.objects.filter(pk=business_id).first()
    counter = Counter.objects.filter(pk=counter_id).first()
    categories = list(
        Category.objects.filter(business_id=business_id, hidden=False).prefetch_related(
            "items__variants"
        )
    )
    selected = request.GET.get("category")
    current = next((c for c in categories if str(c.pk) == selected), None) or (
        categories[0] if categories else None
    )
    buttons: list[dict[str, Any]] = []
    if current is not None:
        for item in current.items.all():
            if item.hidden:
                continue
            variants = [v for v in item.variants.all() if not v.hidden]
            if variants:
                buttons.extend(
                    {"name": f"{item.name} · {v.name}", "code": v.code, "price": v.price}
                    for v in variants
                )
            else:
                buttons.append({"name": item.name, "code": item.code, "price": item.price})
    return render(
        request,
        "counter/home.html",
        {
            "config": config,
            "business": business,
            "counter": counter,
            "categories": categories,
            "current": current,
            "buttons": buttons,
        },
    )


@counter_view
def pair(request: HttpRequest) -> HttpResponse:
    """Step 1: server address. Step 2: compare the fingerprint, then enter the code."""
    config = CounterConfig.load()
    if config.is_paired and config.first_pull_done:
        return redirect("counter-home")
    if config.is_paired:
        # Paired, but the first full download did not finish: try again.
        try:
            pull(config)
        except SyncError as exc:
            return render(request, "counter/pair_retry.html", {"error": str(exc)})
        return redirect("counter-home")

    pending: dict[str, str] | None = request.session.get("pairing")
    if "restart" in request.POST:
        request.session.pop("pairing", None)
        return redirect("counter-pair")

    if pending is None:
        server_form = ServerForm(request.POST or None)
        if request.method == "POST" and server_form.is_valid():
            url = server_form.cleaned_data["server_url"].rstrip("/")
            try:
                ca = fetch_ca(url)
            except SyncError as exc:
                server_form.add_error("server_url", str(exc))
            else:
                pem = ca["pem"] if ca else ""
                request.session["pairing"] = {
                    "server_url": url,
                    "ca_pem": pem,
                    "fingerprint": ca_fingerprint(pem) if pem else "",
                }
                return redirect("counter-pair")
        return render(request, "counter/pair.html", {"server_form": server_form})

    code_form = CodeForm(request.POST or None)
    if request.method == "POST" and code_form.is_valid():
        if pending["fingerprint"] and not code_form.cleaned_data["fingerprint_ok"]:
            code_form.add_error(
                "fingerprint_ok",
                _(
                    "Only continue if the fingerprint matches. "
                    "If it does not, stop and call the owner."
                ),
            )
        else:
            try:
                config = complete_pairing(
                    pending["server_url"],
                    pending["ca_pem"],
                    pending["fingerprint"],
                    code_form.cleaned_data["code"],
                )
                pull(config)
            except SyncError as exc:
                code_form.add_error("code", str(exc))
            else:
                request.session.pop("pairing", None)
                return redirect("counter-home")
    return render(request, "counter/pair.html", {"pending": pending, "code_form": code_form})


@counter_view
def status(request: HttpRequest) -> HttpResponse:
    """The status bar, refreshed by htmx every few seconds."""
    return render(request, "counter/_status.html", {"config": CounterConfig.load()})


@require_POST
@counter_view
def sync_now(request: HttpRequest) -> HttpResponse:
    config = CounterConfig.load()
    config.sync_requested = True
    config.save(update_fields=["sync_requested"])
    return render(request, "counter/_status.html", {"config": config})
