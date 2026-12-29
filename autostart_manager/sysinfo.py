# Made with Open Code (AI) for the world
"""Read-only information about the running system."""

import os
import platform
import socket


def os_release():
    data = {}
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    data[key.strip()] = value.strip().strip('"').strip("'")
        except OSError:
            pass
        break
    return data


def distro_name():
    data = os_release()
    return data.get("PRETTY_NAME") or data.get("NAME") or "Unknown Linux"


def distro_id():
    data = os_release()
    return (data.get("ID") or "unknown").lower()


def distro_like():
    data = os_release()
    return (data.get("ID_LIKE") or "").lower()


def init_system(cfg):
    if cfg.has_systemd():
        return "systemd"
    for marker in ("/sbin/openrc", "/sbin/rc-update"):
        if os.path.exists(marker):
            return "openrc"
    if os.path.exists("/etc/init.d"):
        return "sysvinit"
    return "unknown"


def summary(cfg):
    return {
        "host": socket.gethostname(),
        "distro": distro_name(),
        "distro_id": distro_id(),
        "kernel": platform.release(),
        "init": init_system(cfg),
        "desktop": cfg.session_desktop or "none",
        "user": cfg.invoking_user,
        "target_user": cfg.target_user,
        "root": cfg.is_root,
        "python": platform.python_version(),
    }
