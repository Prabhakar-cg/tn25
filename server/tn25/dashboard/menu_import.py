"""Menu import from a CSV file (T640).

The owner uploads a CSV with one row per item: category, name, code, price, GST rate, variants
and parcel charge. ``plan`` reads it and says, row by row, what would be added or changed and
what is wrong; nothing is saved. ``apply`` saves a plan with no errors in one transaction.

Existing items are matched by code, or by name in the same category when the row has no code,
so importing the same file twice changes nothing. A row with no code keeps the item's code.
Variants are written as ``Half:60; Full:100`` and matched by name; variants missing from the
file are left as they are.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.utils.translation import gettext as _

from tn25.audit import log as audit
from tn25.business.models import Business
from tn25.core.money import rupees_to_paise
from tn25.menu.models import DEFAULT_GST_RATE_BP, Category, MenuItem, Variant

MAX_BYTES = 1_000_000
MAX_ROWS = 2000
COLUMNS = ["category", "name", "code", "price", "gst_rate", "variants", "parcel_charge"]
SAMPLE = (
    "category,name,code,price,gst_rate,variants,parcel_charge\r\n"
    "Tiffin,Idli,1,30,5,,\r\n"
    "Tiffin,Masala Dosa,5,60,5,,\r\n"
    "Tiffin,இட்லி வடை,6,45,5,,\r\n"
    "Meals,Veg Meals,10,120,5,,10\r\n"
    "Biryani,Chicken Biryani,20,,5,Half:120; Full:200,15\r\n"
    "Drinks,Filter Coffee,30,20,5,,\r\n"
)


@dataclass
class Row:
    line: int
    category: str
    name: str
    code: str = ""
    price: int = 0
    gst_rate_bp: int = DEFAULT_GST_RATE_BP
    packing_charge: int = 0
    variants: list[tuple[str, int]] = field(default_factory=list)
    item: MenuItem | None = None
    action: str = "add"  # "add", "change" or "same"
    changes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class Plan:
    rows: list[Row] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # about the whole file

    @property
    def ok(self) -> bool:
        return not self.errors and not any(row.errors for row in self.rows)

    def count(self, action: str) -> int:
        return sum(1 for row in self.rows if row.action == action and not row.errors)

    @property
    def count_add(self) -> int:
        return self.count("add")

    @property
    def count_change(self) -> int:
        return self.count("change")

    @property
    def count_same(self) -> int:
        return self.count("same")


def decode(data: bytes) -> str | None:
    """UTF-8, with or without Excel's byte-order mark; anything else cannot hold Tamil names."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _money(text: str, label: str, errors: list[str]) -> int:
    text = text.strip().replace(",", "").lstrip("₹").strip()
    if not text:
        return 0
    try:
        paise = rupees_to_paise(text)
    except (TypeError, ValueError, InvalidOperation):
        errors.append(_("%(label)s is not an amount: %(text)s") % {"label": label, "text": text})
        return 0
    if paise < 0:
        errors.append(_("%(label)s cannot be below zero.") % {"label": label})
    return paise


def _rate(text: str, errors: list[str]) -> int:
    text = text.strip().rstrip("%").strip()
    if not text:
        return DEFAULT_GST_RATE_BP
    try:
        basis = Decimal(text) * 100
    except InvalidOperation:
        errors.append(_("GST rate is not a number: %(text)s") % {"text": text})
        return DEFAULT_GST_RATE_BP
    if basis != basis.to_integral_value() or not 0 <= basis <= 10_000:
        errors.append(_("GST rate must be between 0 and 100, like 5 or 2.5."))
        return DEFAULT_GST_RATE_BP
    return int(basis)


def _variants(text: str, errors: list[str]) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for part in text.replace("|", ";").split(";"):
        if not part.strip():
            continue
        name, sep, price = part.partition(":")
        if not sep or not name.strip():
            errors.append(_("Write variants as Half:60; Full:100."))
            return []
        if not price.strip():
            errors.append(_("Give a price for variant %(name)s.") % {"name": name.strip()})
            return []
        if len(name.strip()) > 32:
            errors.append(_("Variant name is longer than 32 characters."))
            return []
        found.append((name.strip(), _money(price, _("Variant price"), errors)))
    names = [name.lower() for name, _price in found]
    if len(names) != len(set(names)):
        errors.append(_("The same variant is listed twice."))
    return found


def plan(text: str, business: Business) -> Plan:
    result = Plan()
    reader = csv.reader(io.StringIO(text))
    try:
        header = [cell.strip().lower().replace(" ", "_") for cell in next(reader)]
    except StopIteration:
        result.errors.append(_("The file is empty."))
        return result
    missing = [name for name in ("category", "name") if name not in header]
    if missing:
        result.errors.append(
            _("The first row must name the columns: %(columns)s.") % {"columns": ", ".join(COLUMNS)}
        )
        return result
    where = {name: header.index(name) for name in COLUMNS if name in header}

    items = list(MenuItem.objects.filter(business=business).select_related("category"))
    by_code = {item.code.upper(): item for item in items if item.code}
    by_name = {(item.category.name.lower(), item.name.lower()): item for item in items}
    variant_codes = set(
        Variant.objects.filter(business=business).exclude(code="").values_list("code", flat=True)
    )
    seen_codes: dict[str, int] = {}
    seen_names: dict[tuple[str, str], int] = {}
    seen_items: dict[Any, int] = {}

    for number, cells in enumerate(reader, start=2):
        if not any(cell.strip() for cell in cells):
            continue
        if len(result.rows) >= MAX_ROWS:
            result.errors.append(_("A file can hold up to %(n)d items.") % {"n": MAX_ROWS})
            break

        def cell(name: str, cells: list[str] = cells) -> str:
            index = where.get(name)
            return cells[index].strip() if index is not None and index < len(cells) else ""

        errors: list[str] = []
        row = Row(line=number, category=cell("category"), name=cell("name"))
        if len(row.category) > 60:
            errors.append(_("Category is longer than 60 characters."))
        if len(row.name) > 80:
            errors.append(_("Name is longer than 80 characters."))
        if not row.category:
            errors.append(_("Category is empty."))
        if not row.name:
            errors.append(_("Name is empty."))
        row.code = cell("code").upper()
        if len(row.code) > 8:
            errors.append(_("Code is longer than 8 characters."))
        row.price = _money(cell("price"), _("Price"), errors)
        row.gst_rate_bp = _rate(cell("gst_rate"), errors)
        row.packing_charge = _money(cell("parcel_charge"), _("Parcel charge"), errors)
        row.variants = _variants(cell("variants"), errors)
        if not row.variants and not cell("price"):
            errors.append(_("Give a price, or variants with prices."))

        key = (row.category.lower(), row.name.lower())
        row.item = (by_code.get(row.code) if row.code else None) or by_name.get(key)
        if row.code:
            if row.code in seen_codes:
                errors.append(
                    _("Code %(code)s is also on row %(row)d.")
                    % {"code": row.code, "row": seen_codes[row.code]}
                )
            elif row.code in variant_codes or (
                row.code in by_code and by_code[row.code] is not row.item
            ):
                errors.append(_("Another item already uses code %(code)s.") % {"code": row.code})
            seen_codes[row.code] = number
        if key in seen_names:
            errors.append(_("The same item is also on row %(row)d.") % {"row": seen_names[key]})
        seen_names[key] = number
        if row.item is not None:
            if row.item.pk in seen_items:
                errors.append(
                    _("Row %(row)d already changes the same item.")
                    % {"row": seen_items[row.item.pk]}
                )
            seen_items.setdefault(row.item.pk, number)

        row.errors = errors
        if row.item is not None:
            row.changes = _changes(row, row.item)
            row.action = "change" if row.changes else "same"
        result.rows.append(row)
    if not result.rows and not result.errors:
        result.errors.append(_("The file has no items."))
    return result


def _changes(row: Row, item: MenuItem) -> list[str]:
    found = []
    if item.category.name.lower() != row.category.lower():
        found.append(_("category"))
    if item.name != row.name:
        found.append(_("name"))
    if row.code and (item.code or "") != row.code:
        found.append(_("code"))
    if not row.variants and item.price != row.price:
        found.append(_("price"))
    if item.gst_rate_bp != row.gst_rate_bp:
        found.append(_("GST rate"))
    if item.packing_charge != row.packing_charge:
        found.append(_("parcel charge"))
    if item.hidden:
        found.append(_("shown again"))
    current = {v.name.lower(): (v.price, v.packing_charge) for v in item.variants.all()}
    for name, price in row.variants:
        if current.get(name.lower()) != (price, row.packing_charge):
            found.append(_("variants"))
            break
    return found


def plan_and_apply(text: str, business: Business, user: Any) -> tuple[Plan, dict[str, int] | None]:
    """Check the file again and save it under the business lock, so two presses of "Save all"
    cannot both add the same items. Returns the plan, and the counts when it was saved."""
    with transaction.atomic():
        Business.objects.select_for_update().filter(pk=business.pk).exists()
        result = plan(text, business)
        if not result.ok:
            return result, None
        return result, apply(result, business, user)


def apply(result: Plan, business: Business, user: Any) -> dict[str, int]:
    """Save a plan with no errors in one transaction; returns how many were added and changed."""
    if not result.ok:
        raise ValueError("a plan with errors cannot be saved")
    categories = {c.name.lower(): c for c in Category.objects.filter(business=business)}
    next_position = max([c.position for c in categories.values()], default=0)
    added = changed = 0
    with transaction.atomic():
        Business.objects.select_for_update().filter(pk=business.pk).exists()
        for row in result.rows:
            if row.action == "same":
                continue
            category = categories.get(row.category.lower())
            if category is None:
                next_position += 1
                category = Category.objects.create(
                    business=business, name=row.category, position=next_position
                )
                categories[row.category.lower()] = category
            item = row.item or MenuItem(business=business)
            before = {"price": item.price, "packing_charge": item.packing_charge}
            item.category = category
            item.name = row.name
            if row.code or row.item is None:
                item.code = row.code
            if not row.variants:
                item.price = row.price
            item.gst_rate_bp = row.gst_rate_bp
            item.packing_charge = row.packing_charge
            item.hidden = False
            item.save()
            current = {v.name.lower(): v for v in item.variants.all()} if row.item else {}
            for position, (name, price) in enumerate(row.variants, start=1):
                variant = current.get(name.lower()) or Variant(
                    business=business, item=item, name=name, position=position
                )
                old = {"price": variant.price, "packing_charge": variant.packing_charge}
                new = {"price": price, "packing_charge": row.packing_charge}
                if variant.pk is None or old != new:
                    existed = variant.pk is not None
                    variant.price = price
                    variant.packing_charge = row.packing_charge
                    variant.save()
                    if existed:  # a variant's price is a price too (audit trail)
                        audit.record(
                            business.pk, "price.changed", variant, user=user,
                            before={"variant": name, **old}, after={"variant": name, **new},
                        )  # fmt: skip
            if row.item is None:
                added += 1
            else:
                changed += 1
                after = {"price": item.price, "packing_charge": item.packing_charge}
                if after != before:
                    audit.record(
                        business.pk, "price.changed", item, user=user, before=before, after=after
                    )
        audit.record(
            business.pk,
            "menu.imported",
            None,
            user=user,
            after={"added": added, "changed": changed, "rows": len(result.rows)},
        )
    return {"added": added, "changed": changed}
