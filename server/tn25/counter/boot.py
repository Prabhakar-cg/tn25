"""Which start of this PC the counter is running in (T300).

The clock check needs to know when the PC has restarted, because the monotonic clock starts
again at each boot. Uptime alone cannot always tell (a worker that starts late can see an
uptime above the last one it noted), so the operating system's own boot counter is used when
there is one. It does not move when someone changes the date and time. Without one, restarts
are told only by uptime (see CounterConfig._restarted and T300).
"""

from __future__ import annotations

import sys
from functools import cache
from pathlib import Path

WINDOWS_KEY = (
    r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"
)
LINUX_FILE = Path("/proc/sys/kernel/random/boot_id")


@cache
def boot_id() -> str:
    """An id that changes at every start of this PC, or "" when the system gives none."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDOWS_KEY) as key:
                value, _ = winreg.QueryValueEx(key, "BootId")
        except OSError:
            return ""
        return f"windows:{value}"
    try:
        return f"linux:{LINUX_FILE.read_text().strip()}"
    except OSError:
        return ""
