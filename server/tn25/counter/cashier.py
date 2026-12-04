"""Who is at the counter: PIN login, idle lock and the open shift (T220, T221).

The cashier taps their name and types their PIN, offline, against the synced PIN hash. Five
wrong PINs in a row lock PIN entry on this counter for five minutes. After the business's idle
minutes the screen locks; any cashier's PIN unlocks it and becomes the cashier from then on.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from functools import wraps
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.translation import gettext as _

from tn25.audit import log as audit
from tn25.billing.models import Shift
from tn25.business.models import Business, Counter, Staff
from tn25.counter.models import CounterConfig

MAX_PIN_FAILURES = 5
PIN_LOCK = timedelta(minutes=5)
SESSION_CASHIER = "cashier_id"
SESSION_SEEN = "cashier_seen"


class Desk:
    """What a cashier view needs: config, business, counter, cashier and the open shift."""

    def __init__(
        self, config: CounterConfig, business: Business, counter: Counter, cashier: Staff | None
    ) -> None:
        self.config = config
        self.business = business
        self.counter = counter
        self.cashier = cashier
        self.shift = Shift.objects.filter(counter=self.counter, status=Shift.Status.OPEN).first()
        self._paused: bool | None = None
        self._raw: dict[str, bool] = {}

    @property
    def stale_shift(self) -> bool:
        """The open shift belongs to an earlier business day: it must be closed before billing."""
        if self.shift is None:
            return False
        from tn25.billing.shifts import stale

        return stale(self.shift, timezone.now(), self.business.day_cutoff)

    @property
    def paused(self) -> bool:
        """New orders are stopped by the owner (FR-013c); asked once per request."""
        if self._paused is None:
            from tn25.billing.shifts import paused

            self._paused = paused(self.counter)
        return self._paused

    def _prints_raw(self, role: str) -> bool:
        if role not in self._raw:
            from tn25.printing.queue import is_raw

            self._raw[role] = is_raw(role)
        return self._raw[role]

    @property
    def page_bill(self) -> bool:
        """Bills print from this window (page mode), not through the print queue (M5)."""
        return not self._prints_raw("bill")

    @property
    def page_kitchen(self) -> bool:
        """Kitchen tickets print from this window: no thermal printer takes them."""
        return not self._prints_raw("kitchen")


def paired(config: CounterConfig) -> tuple[Business, Counter] | None:
    """This counter's business and counter rows, or None until pairing and first pull finish."""
    if not (config.is_paired and config.first_pull_done):
        return None
    if config.business_id is None or config.counter_id is None:
        return None
    return (
        Business.objects.get(pk=config.business_id),
        Counter.objects.get(pk=config.counter_id),
    )


def pin_locked(config: CounterConfig) -> bool:
    return config.pin_locked_until is not None and config.pin_locked_until > timezone.now()


def try_pin(config: CounterConfig, counter: Counter, staff: Staff, pin: str) -> bool:
    """Check a PIN, counting failures. Returns False while PIN entry is locked.

    Every change is one conditional UPDATE on the config row, so two tabs typing PINs at the
    same moment can neither lose a failure nor clear a lock the other has just set. The fifth
    failure sets the lock in the same statement that counts it, so a right PIN cannot slip in
    between the count and the lock.
    """
    return _count_pin(config, counter, staff, staff.check_pin(pin))


def _count_pin(config: CounterConfig, counter: Counter, staff: Staff, right: bool) -> bool:
    """``try_pin`` once the PIN has been checked, so a caller that already hashed it can pass the
    answer in instead of hashing it again (each check is a deliberately slow PBKDF2)."""
    rows = CounterConfig.objects.filter(pk=config.pk)
    now = timezone.now()
    unlocked = Q(pin_locked_until__isnull=True) | Q(pin_locked_until__lte=now)
    if right:
        if not rows.filter(unlocked).update(pin_failures=0, pin_locked_until=None):
            config.refresh_from_db(fields=["pin_failures", "pin_locked_until"])
            return False  # locked, by this attempt's neighbour or earlier
        config.pin_failures, config.pin_locked_until = 0, None
        return True
    for _attempt in range(MAX_PIN_FAILURES):  # retried only when another attempt changed the count
        with transaction.atomic():
            locking = rows.filter(unlocked, pin_failures__gte=MAX_PIN_FAILURES - 1)
            if locking.update(pin_failures=0, pin_locked_until=now + PIN_LOCK):
                # Only the request whose UPDATE moves the row to locked records it.
                audit.record(counter.business_id, "pin.locked", staff, staff=staff, counter=counter)
                break
        counting = rows.filter(unlocked, pin_failures__lt=MAX_PIN_FAILURES - 1)
        if counting.update(pin_failures=F("pin_failures") + 1):
            break
        if not rows.filter(unlocked).exists():
            break  # locked meanwhile by another attempt
    config.refresh_from_db(fields=["pin_failures", "pin_locked_until"])
    return False


def owner_approval(config: CounterConfig, counter: Counter, pin: str) -> Staff | None:
    """The owner whose PIN this is, or None (T313). Shares the counter's 5-tries lockout."""
    owners = list(
        Staff.objects.filter(
            business_id=counter.business_id, role=Staff.Role.OWNER, hidden=False
        ).order_by("created_at")
    )
    if not owners:
        return None
    # Hash the PIN once per owner and reuse the answer: hashing it again inside try_pin made
    # every approval pay for two PBKDF2 runs and pushed cancel past 200 ms on slow PCs.
    matched = next((o for o in owners if o.check_pin(pin)), None)
    if _count_pin(config, counter, matched or owners[0], matched is not None):
        return matched
    return None


def approve(desk: Desk, pin: str) -> tuple[Staff | None, str]:
    """``(owner, "")`` when ``pin`` is an owner's, else ``(None, message for the cashier)``."""
    approver = owner_approval(desk.config, desk.counter, pin)
    if approver is not None:
        return approver, ""
    if pin_locked(desk.config):
        return None, _("Too many wrong PINs. Try again in 5 minutes.")
    return None, _("Wrong owner PIN.")


def sign_in(request: HttpRequest, staff: Staff) -> None:
    request.session[SESSION_CASHIER] = str(staff.pk)
    request.session[SESSION_SEEN] = timezone.now().timestamp()


def sign_out(request: HttpRequest) -> None:
    request.session.pop(SESSION_CASHIER, None)
    request.session.pop(SESSION_SEEN, None)


def current_cashier(request: HttpRequest, business: Business) -> Staff | None:
    """The signed-in cashier, or None if nobody is signed in or the screen has idled out."""
    staff_id = request.session.get(SESSION_CASHIER)
    seen = request.session.get(SESSION_SEEN)
    if not staff_id or seen is None:
        return None
    if timezone.now().timestamp() - float(seen) > business.idle_lock_minutes * 60:
        return None
    return Staff.objects.filter(pk=staff_id, business_id=business.pk, hidden=False).first()


def cashier_view(
    *, needs_shift: bool = True
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Paired counter, a signed-in cashier and (unless told otherwise) an open shift."""

    def decorate(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if not settings.IS_COUNTER:
                raise Http404  # never create counter state on an owner server
            config = CounterConfig.load()
            rows = paired(config)
            if rows is None:
                return redirect("counter-pair")
            business, counter = rows
            cashier = current_cashier(request, business)
            if cashier is None:
                return _to(request, "counter-login")
            request.session[SESSION_SEEN] = timezone.now().timestamp()
            desk = Desk(config, business, counter, cashier)
            if needs_shift and desk.shift is None:
                return _to(request, "counter-shift-open")
            return view(request, desk, *args, **kwargs)

        return wrapper

    return decorate


def _to(request: HttpRequest, name: str) -> HttpResponse:
    """Redirect, telling htmx to load the whole page rather than swap a fragment."""
    response = redirect(name)
    if request.headers.get("HX-Request"):
        hx = HttpResponse(status=204)
        hx["HX-Redirect"] = response["Location"]
        return hx
    return response
