"""Owner setup forms (US1). Owners type rupees and percent; we store paise and basis points."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django import forms
from django.db import models
from django.utils.translation import gettext_lazy as _

from tn25.business import gstin
from tn25.business.models import Business, Counter, Staff
from tn25.business.pins import is_valid_pin
from tn25.core.money import rupees_to_paise
from tn25.menu.models import Category, MenuItem, Variant
from tn25.seating.models import Area, Table

PIN_HELP = _("4 to 6 digits")


def paise_to_rupees(paise: int) -> Decimal:
    return (Decimal(paise) / 100).quantize(Decimal("0.01"))


class RupeeField(forms.DecimalField):
    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("min_value", Decimal(0))
        kwargs.setdefault("max_digits", 12)
        kwargs.setdefault("decimal_places", 2)
        super().__init__(**kwargs)


class BusinessForm(forms.ModelForm[Business]):
    class Meta:
        model = Business
        fields = [
            "name",
            "address",
            "phone",
            "gstin",
            "fssai",
            "gst_scheme",
            "bill_header",
            "bill_footer",
            "day_cutoff",
            "idle_lock_minutes",
        ]
        widgets = {"day_cutoff": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.warnings: list[str] = []

    def clean_gstin(self) -> str:
        value = gstin.normalise(self.cleaned_data.get("gstin", ""))
        if not value:
            return ""
        if not gstin.is_valid(value):
            raise forms.ValidationError(_("This GSTIN is not valid. Please check each character."))
        if gstin.state_code(value) != gstin.TAMIL_NADU:
            self.warnings.append(
                str(_("This GSTIN is not from Tamil Nadu (state code 33). Please check it."))
            )
        return value


class PinFields(forms.Form):
    pin = forms.CharField(
        label=_("PIN"),
        widget=forms.PasswordInput(attrs={"inputmode": "numeric"}),
        help_text=PIN_HELP,
    )
    pin_again = forms.CharField(
        label=_("PIN again"), widget=forms.PasswordInput(attrs={"inputmode": "numeric"})
    )

    def __init__(self, *args: Any, required: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["pin"].required = required
        self.fields["pin_again"].required = required

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        pin, again = data.get("pin") or "", data.get("pin_again") or ""
        if pin or again:
            if not is_valid_pin(pin):
                self.add_error("pin", _("The PIN must be 4 to 6 digits."))
            elif pin != again:
                self.add_error("pin_again", _("The two PINs do not match."))
        return data


class SetupForm(BusinessForm):
    owner_name = forms.CharField(label=_("Your name (shown at the counter)"), max_length=80)

    class Meta(BusinessForm.Meta):
        fields = ["name", "address", "phone", "gstin", "fssai", "gst_scheme"]


class CategoryForm(forms.ModelForm[Category]):
    class Meta:
        model = Category
        fields = ["name", "position"]


class _CodeCheck:
    """Item codes must be unique within a business, across items and variants."""

    business: Business
    instance: Any

    def check_code(self, code: str) -> str:
        code = code.strip().upper()
        if not code:
            return ""
        items = MenuItem.objects.filter(business=self.business, code=code)
        variants = Variant.objects.filter(business=self.business, code=code)
        if isinstance(self.instance, MenuItem):
            items = items.exclude(pk=self.instance.pk)
        if isinstance(self.instance, Variant):
            variants = variants.exclude(pk=self.instance.pk)
        if items.exists() or variants.exists():
            raise forms.ValidationError(_("Another item already uses this code."))
        return code


class MenuItemForm(_CodeCheck, forms.ModelForm[MenuItem]):
    price_rupees = RupeeField(
        label=_("Price (₹)"), help_text=_("Used when the item has no variants")
    )
    gst_percent = forms.DecimalField(
        label=_("GST rate (%)"),
        min_value=Decimal(0),
        max_value=Decimal(100),
        decimal_places=2,
        help_text=_("Usually 5 for restaurant food"),
    )
    packing_rupees = RupeeField(label=_("Parcel packing charge (₹)"), required=False)

    class Meta:
        model = MenuItem
        fields = [
            "category",
            "name",
            "short_name",
            "code",
            "price_includes_gst",
            "hsn_sac",
            "position",
        ]

    def __init__(self, *args: Any, business: Business, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.business = business
        # Hidden categories are not offered, except the one this item is already in.
        self.fields["category"].queryset = Category.objects.filter(  # type: ignore[attr-defined]
            models.Q(hidden=False) | models.Q(pk=self.instance.category_id), business=business
        )
        item = self.instance
        self.initial.setdefault("price_rupees", paise_to_rupees(item.price))
        self.initial.setdefault("gst_percent", Decimal(item.gst_rate_bp) / 100)
        self.initial.setdefault("packing_rupees", paise_to_rupees(item.packing_charge))

    def clean_code(self) -> str:
        return self.check_code(self.cleaned_data.get("code", ""))

    def save(self, commit: bool = True) -> MenuItem:
        item = super().save(commit=False)
        item.price = rupees_to_paise(str(self.cleaned_data["price_rupees"]))
        item.gst_rate_bp = int(self.cleaned_data["gst_percent"] * 100)
        item.packing_charge = rupees_to_paise(str(self.cleaned_data.get("packing_rupees") or 0))
        if commit:
            item.save()
        return item


class VariantForm(_CodeCheck, forms.ModelForm[Variant]):
    price_rupees = RupeeField(label=_("Price (₹)"))
    packing_rupees = RupeeField(label=_("Packing (₹)"), required=False)

    class Meta:
        model = Variant
        fields = ["name", "code", "position", "hidden"]

    def __init__(self, *args: Any, business: Business, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.business = business
        if not self.instance._state.adding:
            self.initial.setdefault("price_rupees", paise_to_rupees(self.instance.price))
            self.initial.setdefault("packing_rupees", paise_to_rupees(self.instance.packing_charge))

    def clean_code(self) -> str:
        return self.check_code(self.cleaned_data.get("code", ""))

    def save(self, commit: bool = True) -> Variant:
        variant = super().save(commit=False)
        variant.price = rupees_to_paise(str(self.cleaned_data["price_rupees"]))
        variant.packing_charge = rupees_to_paise(str(self.cleaned_data.get("packing_rupees") or 0))
        if commit:
            variant.save()
        return variant


VariantFormSet = forms.inlineformset_factory(
    MenuItem, Variant, form=VariantForm, extra=2, can_delete=False
)


def check_codes_in_one_submission(form: MenuItemForm, formset: Any) -> bool:
    """The item and its variants are checked against saved rows one by one; also refuse the
    same code twice in one submission. Returns True when all codes are distinct."""
    seen: set[str] = set()
    distinct = True
    for each in [form, *formset.forms]:
        code = (getattr(each, "cleaned_data", None) or {}).get("code", "")
        if not code:
            continue
        if code in seen:
            each.add_error("code", _("Another item already uses this code."))
            distinct = False
        seen.add(code)
    return distinct


class AreaForm(forms.ModelForm[Area]):
    class Meta:
        model = Area
        fields = ["name", "position"]


class TableForm(forms.ModelForm[Table]):
    class Meta:
        model = Table
        fields = ["area", "name", "position"]

    def __init__(self, *args: Any, business: Business, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["area"].queryset = Area.objects.filter(  # type: ignore[attr-defined]
            models.Q(hidden=False) | models.Q(pk=self.instance.area_id), business=business
        )


class StaffForm(forms.ModelForm[Staff]):
    class Meta:
        model = Staff
        fields = ["name"]


class CounterSettingsForm(forms.ModelForm[Counter]):
    class Meta:
        model = Counter
        fields = ["kitchen_tickets", "tokens_enabled"]


class CounterForm(forms.ModelForm[Counter]):
    class Meta:
        model = Counter
        fields = ["name", "series"]

    def __init__(self, *args: Any, business: Business, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.business = business

    def clean_series(self) -> str:
        from tn25.core.billno import _SERIES

        series: str = self.cleaned_data["series"].strip().upper()
        if not _SERIES.fullmatch(series):
            raise forms.ValidationError(
                _("Use 1 to 3 capital letters or digits, starting with a letter.")
            )
        clash = Counter.objects.filter(business=self.business, series=series)
        if not self.instance._state.adding:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError(_("Another counter already uses this series."))
        return series
