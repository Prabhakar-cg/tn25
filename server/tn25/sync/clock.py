"""Version numbers for master data (pull cursor).

The clock row is locked until the saving transaction commits. Two saves for the same business
therefore get numbers in commit order, so a counter that has seen version N can never later
miss a row that commits with a smaller number.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from tn25.sync.models import SyncClock


def next_version(business_id: Any) -> int:
    with transaction.atomic():
        clock, _ = SyncClock.objects.select_for_update().get_or_create(business_id=business_id)
        clock.value += 1
        clock.save(update_fields=["value"])
        return clock.value


def current_version(business_id: Any) -> int:
    clock = SyncClock.objects.filter(business_id=business_id).first()
    return clock.value if clock else 0
