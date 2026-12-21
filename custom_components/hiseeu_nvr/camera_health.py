"""Camera diagnostics. Firmware discovery never invokes an upgrade."""

import math
from hashlib import sha256

from .api import RecorderError
from .features import ERRORS, verify

ROTATIONS = {
    0: "Normal",
    1: "Vertical flip",
    2: "Horizontal flip",
    3: "Both axes (180°)",
    4: "90° clockwise",
    5: "90° counterclockwise",
}
SLIDERS = ("Brightness", "Contrast", "Saturation", "Sharpness")


def hardware(client):
    out = {}
    try:
        for d in client.request("Channels/System/Private/IPCAdvanced")[
            "IPCDeviceInfos"
        ]:
            if d.get("DevStatus") != 1:
                continue
            hw = d.get("HardwareID") or d.get("HardewareID")
            boot = d.get("UbootVersion")
            out[d["ID"]] = {
                "hardware_fingerprint": sha256(hw.strip().encode()).hexdigest()[:12]
                if isinstance(hw, str) and hw.strip()
                else None,
                "bootloader": boot.strip()[:128] or None
                if isinstance(boot, str)
                else None,
                "check_supported": d.get("AccessProtocol") == 2,
            }
    except ERRORS:
        return {}
    return out


def updates(client, expected):
    """Only submit online, recognized camera IDs. Match responses by ID."""
    rows = client.channels()
    ids = [
        n
        for n, token in expected.items()
        if token and rows.get(n, {}).get("_identity") == token and rows[n].get("online")
    ]
    if not ids:
        return {}
    result = client.request("Channels/System/UpgradeInfos", {"Channels": ids})
    out = {}
    for row in result["UpgradeInfos"]:
        n = row.get("ID")
        if type(n) is not int or n not in ids:
            continue
        if n in out:
            raise RecorderError("Duplicate channel in firmware response")
        flag = row.get("HasNewVersion")
        if type(flag) is not int or flag not in (0, 1):
            continue
        version = row.get("NewFirmwareVersion")
        out[n] = {
            "available": bool(flag),
            "version": version.strip()[:128]
            if flag and isinstance(version, str)
            else None,
        }
    return out


def resolution(row):
    w, h = row.get("width"), row.get("height")
    if row.get("recording") and all(type(i) is int and i > 0 for i in (w, h)):
        return f"{w}×{h}"
    return None


def mismatch(a, b):
    return a != b if a and b else None


def set_image(client, n, token, key, value, baseline):
    if (
        key not in SLIDERS
        or not math.isfinite(value)
        or not 0 <= value <= 255
        or int(value) != value
    ):
        raise RecorderError("Invalid image value")
    verify(client, n, token)
    path = f"Channels/{n}/Image/Enhance"
    current = client.request(path)
    if (
        not isinstance(current, dict)
        or any(current.get(k) != v for k, v in baseline.items())
        or key not in baseline
    ):
        raise RecorderError("Image settings changed")
    if (
        any(
            type(current.get(k)) is not int or not 0 <= current[k] <= 255
            for k in SLIDERS
        )
        or current.get("ImageRotation") not in ROTATIONS
    ):
        raise RecorderError("Unsupported image settings")
    if current[key] == value:
        return
    changed = {**current, key: int(value)}
    client.request(path, changed)
    if client.request(path) != changed:
        raise RecorderError("Image change not confirmed")
