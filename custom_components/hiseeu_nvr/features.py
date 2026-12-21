"""Optional recorder features. Keep raw channel details and linkage actions private."""

from time import monotonic

from .api import RecorderError

ERRORS = (RecorderError, AttributeError, KeyError, ValueError, IndexError, TypeError)


def identities(rows, known):
    saved = dict(known)
    result = {}
    for n, row in rows.items():
        key = str(n)
        token = row.get("_identity")
        if not token or not row.get("online"):
            continue
        past = next((int(k) for k, v in known.items() if v == token and k != key), None)
        if key not in saved and past is None:
            saved[key] = token
        changed = saved.get(key) != token
        result[n] = {"changed": changed, "previous_channel": past if changed else None}
    return saved, result


def update_identity(r, data, known=None):
    options = r.config_entry.options
    old = options.get("camera_identities", {})
    saved, data["identity"] = identities(
        data["channels"], old if known is None else known
    )
    if old != saved:
        r.hass.config_entries.async_update_entry(
            r.config_entry, options={**options, "camera_identities": saved}
        )


def verify(client, n, expected):
    row = client.channels().get(n, {})
    if not expected or not row.get("online") or row.get("_identity") != expected:
        raise RecorderError("Camera identity changed")


def rule(data, key):
    zones = []
    for area in data["Areas"][key]:
        targets = {t["Type"]: t["Enabled"] for t in area["DetectTargetList"]}
        zones.append(
            {
                "id": area["ID"],
                "enabled": area.get("Enabled"),
                "sensitivity": area.get("Sensitivity"),
                "people": targets.get(2),
                "vehicles": targets.get(0),
            }
        )
    return {"enabled": data["Rule"]["Enabled"], "zones": zones}


def detector(features, local):
    if local:
        return "Local"
    rules = [features.get(k) for k in ("intrusion", "line")]
    if any(
        r and r["enabled"] == 1 and any(z["people"] == 1 for z in r["zones"])
        for r in rules
    ):
        return "NVR configured"
    if any(
        not r
        or r["enabled"] not in (0, 1)
        or (
            r["enabled"]
            and (not r["zones"] or any(z["people"] is None for z in r["zones"]))
        )
        for r in rules
    ):
        return None
    return "Check NVR rules"


def presets(data):
    rows = data.get("PresetInfos", [])
    if len(rows) != data["Nums"]:
        raise RecorderError("Partial inventory")
    return {
        str(x["ID"]): str(x.get("Name", ""))[:80]
        for x in rows
        if type(x["ID"]) is int and x["ID"] > 0
    }


def tracking(data):
    rule = data["Rule"]["Rule"]
    if rule["Enabled"] not in (0, 1):
        raise RecorderError("Unknown tracking state")
    return {
        "tracking": bool(rule["Enabled"]),
        "timeout_s": rule["OverAll"]["TrackTime"],
    }


def control(client, n, expected, action, value):
    verify(client, n, expected)
    base = f"Channels/{n}/"
    if action == "preset":
        key, name = value
        if presets(client.request(base + "PTZ/Presets")).get(key) != name:
            raise RecorderError("Preset changed")
        client.request(base + f"PTZ/Presets/{key}/Goto", empty_put=True)
        return {}
    if action != "tracking":
        raise RecorderError("Invalid action")
    path = base + "Smart/ObjTrack"
    caps = client.request(base + "Smart/Capabilities")["ObjTrack"]
    if caps["IsSupport"] != 1:
        raise RecorderError("Tracking unsupported")
    raw = client.request(path)
    info = tracking(raw)
    if info["tracking"] == value:
        return info
    obj = raw["Rule"]["Rule"]
    obj["Enabled"] = int(value)
    if value and info["timeout_s"] == 0:
        limits = caps["OverAll"]
        obj["OverAll"]["TrackTime"] = min(
            limits["TrackTimeMax"], max(30, limits["TrackTimeMin"])
        )
    client.request(path, raw)
    new = tracking(client.request(path))
    if new["tracking"] != value:
        raise RecorderError("Tracking unconfirmed")
    return new


def inventory(client, channels):
    end = monotonic() + 18
    result = {}

    def read(path, **kwargs):
        if monotonic() > end:
            return {}
        try:
            return client.request(path, **kwargs)
        except ERRORS:
            return {}

    alarm = read("System/ShieldLinkage", version="V1.1")
    for n in channels:
        f = result[n] = {}

        def fetch(path, n=n):
            return read(f"Channels/{n}/{path}")

        try:
            if fetch("Smart/Capabilities")["ObjTrack"]["IsSupport"] == 1:
                f.update(tracking(fetch("Smart/ObjTrack")))
        except ERRORS:
            pass
        try:
            ptz = fetch("PTZ/Capabilities")
            if ptz.get("SupportRectify") in (0, 1):
                f["rectify"] = bool(ptz["SupportRectify"])
            if ptz.get("SupportPreset") == 1:
                f["presets"] = presets(fetch("PTZ/Presets"))
        except ERRORS:
            pass
        for key, path, field in [
            ("line", "CrossLineDetection", "LineInfoList"),
            ("intrusion", "IntrusionDetection", "PolygonInfoList"),
        ]:
            try:
                f[key] = rule(fetch("Smart/" + path), field)
            except ERRORS:
                pass
        for key, path, fields in [
            (
                "image",
                "Image/Enhance",
                "Brightness Contrast Saturation Sharpness ImageRotation",
            ),
            ("lamp", "Image/LampCtrl", "Enabled Type Mode"),
            (
                "alarms",
                "System/Capabilities",
                "IsSupportedLightAlarm IsSupportedAudioAlarm",
            ),
        ]:
            data = fetch(path)
            f[key] = {
                k: data[k]
                for k in fields.split()
                if isinstance(data.get(k), int) and data[k] != 4294967295
            }
    return {
        "features": result,
        "shield": {
            k: alarm[k] for k in ("Enabled", "Mode") if type(alarm.get(k)) is int
        },
    }
