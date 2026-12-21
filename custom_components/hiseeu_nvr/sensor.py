from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)

from .controls import Diagnostics
from .entity import Entity

DRIVE_STATES = {
    0: "Free",
    1: "Unformatted",
    2: "Formatting",
    3: "Running",
    4: "Hibernating",
    5: "Abnormal",
    6: "Changing group",
    7: "Unmounted",
}


def drive_state(statuses):
    if not statuses:
        return "No disk"
    states = set(statuses.values())
    if 5 in states:
        return "Abnormal"
    if len(states) > 1:
        return "Mixed"
    return DRIVE_STATES.get(next(iter(states)), "Unrecognized")


SUMMARY = [
    ("retention", "Estimated retention", "calendar-clock", "d"),
    ("cloud_code", "Cloud registration code", "cloud-outline", None),
    ("cloud_error", "Cloud error code", "cloud-alert", None),
    ("storage_policy", "Storage policy code", "database-cog", None),
    ("drive", "HDD status", "harddisk", None),
    ("total", "HDD capacity", "database", "MiB"),
    ("remaining", "HDD available", "database-outline", "MiB"),
    ("used", "HDD used", "database-check", "MiB"),
    ("online", "Cameras online", "cctv", None),
    ("free", "Disk free", "harddisk", "%"),
    ("disks", "Disk count", "database", None),
    ("clock", "Clock offset", "clock-outline", "s"),
    ("zone", "Time zone", "earth-clock", None),
]
CAMERA = [
    ("record_fps", "Recording frame rate", "filmstrip", "fps"),
    ("record_rate", "Recording bitrate", "speedometer", "kbit/s"),
    ("schedule", "Recording schedule", "calendar-clock", None),
    ("quota", "Recording quota", "database", None),
    ("alarm_code", "Alarm status code", "alarm-light", None),
    ("preview_codec", "Preview codec", "video-outline", None),
    ("poe", "PoE status code", "ethernet", None),
    ("latency", "Main stream startup", "timer-outline", "s"),
    ("tested", "Last stream check", "clock-check", None),
    ("misses", "Consecutive failures", "alert-outline", None),
    ("main_bitrate", "Main bitrate limit", "speedometer", "kbit/s"),
    ("preview_bitrate", "Preview bitrate limit", "speedometer", "kbit/s"),
    ("main_codec", "Main codec", "video", None),
    ("main_resolution", "Main resolution", "aspect-ratio", None),
    ("main_fps", "Configured frame rate", "filmstrip", "fps"),
]


from .camera_health import ROTATIONS
from .controls import Camera


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [
            CameraDetail(r, n, *spec)
            for n in r.ids
            for spec in (
                ("camera_firmware", "Camera firmware", "chip"),
                ("camera_model", "Camera model", "cctv"),
                ("image_rotation", "Image rotation", "rotate-right"),
                ("record_resolution", "Recording resolution", "filmstrip"),
                ("decoded_codec", "Decoded main codec", "video-check"),
                ("decoded_resolution", "Decoded main resolution", "aspect-ratio"),
            )
        ]
    )
    add(
        [
            Diagnostics(
                r, n, "detection_config", "Detection configuration", "account-search"
            )
            for n in r.ids
        ]
    )
    add(
        [
            Report(
                r, None, "check_report", "Diagnostic report", "clipboard-check-outline"
            )
        ]
    )
    if r.ports:
        add(
            [
                PowerReading(r, key, label)
                for key, label in (
                    ("budget", "PoE budget"),
                    ("used", "PoE power used"),
                    ("remaining", "PoE power remaining"),
                )
            ]
            + [PowerReading(r, "ports", f"PoE port {n} power", n) for n in r.ports]
        )
    add(
        [Reading(r, None, *spec) for spec in SUMMARY]
        + [Reading(r, n, *spec) for n in r.ids for spec in CAMERA]
    )


class Reading(Entity, SensorEntity):
    def __init__(self, r, n, key, label, icon, unit):
        super().__init__(r, n, key, label, icon)
        self._attr_native_unit_of_measurement = unit
        if key == "tested":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if key in {"latency", "free", "clock", "online"}:
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        data = self.coordinator.data
        if self.key == "drive":
            return drive_state(data["drive_status"])
        if self.key == "used":
            return data["total"] - data["remaining"]
        if self.key == "online":
            return sum(d["online"] for d in data["channels"].values())
        if self.n is None:
            return data[self.key]
        for section in ("activity", "plans"):
            metrics = data[section].get(self.n, {})
            if self.key in metrics:
                return metrics[self.key]
        if self.key == "poe":
            return self.channel.get("poe")
        if self.key in ("tested", "latency", "misses"):
            return self.result.get(self.key)
        if self.channel.get("online"):
            return data["video"].get(self.n, {}).get(self.key)
        return None

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        if self.key == "schedule":
            return {"days": d["plans"][self.n].get("periods", {})}
        if self.key == "quota":
            return {"picture_quota": d["plans"][self.n].get("picture_quota")}
        if self.key == "record_rate":
            return {
                k: d["activity"][self.n].get(k)
                for k in ("diagnosis", "record_type", "width", "height")
            }
        if self.key == "drive":
            return {
                "slots": {
                    k: DRIVE_STATES.get(v, "Unrecognized")
                    for k, v in d["drive_status"].items()
                }
            }
        if self.key == "free":
            return {k: d[k] for k in ("drive_status", "remaining", "total")}
        if self.key == "main_codec" and self.channel.get("online"):
            return d["video"].get(self.n, {})
        return None


class PowerReading(Entity, SensorEntity):
    """History belongs to a physical port even when its camera changes."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "W"
    _attr_suggested_display_precision = 2

    def __init__(self, recorder, key, label, port=None):
        self.port = port
        super().__init__(
            recorder, port if port in recorder.ids else None, key, label, "flash"
        )
        suffix = key if port is None else f"port_{port}"
        self._attr_unique_id = f"{recorder.info['uid']}_poe_{suffix}"

    @property
    def available(self):
        return super().available and self.native_value is not None

    @property
    def native_value(self):
        power = self.coordinator.data.get("power") or {}
        if self.port is None:
            return power.get(self.key)
        return power.get("ports", {}).get(self.port)


class Report(Entity, SensorEntity):
    _unrecorded_attributes = frozenset({"channels"})

    @property
    def native_value(self):
        return self.coordinator.diagnostic_status

    @property
    def extra_state_attributes(self):
        return self.coordinator.report


class CameraDetail(Camera, SensorEntity):
    @property
    def native_value(self):
        data = self.coordinator.data
        if self.key == "camera_firmware":
            return data["firmware"].get(self.n) or None
        if self.key == "image_rotation":
            mode = self.info.get("image", {}).get("ImageRotation")
            return ROTATIONS.get(mode)
        if self.key == "record_resolution":
            return data["activity"][self.n].get(self.key)
        if self.key == "camera_model":
            return self.channel.get("model") or None
        return self.result.get(self.key)

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        if self.key == "camera_firmware":
            return data.get("hardware", {}).get(self.n, {})
        if self.key == "image_rotation":
            return {"mode": self.info.get("image", {}).get("ImageRotation")}
        if self.key.startswith("decoded_"):
            return {
                "last_test": self.result.get("tested"),
                "configured": data["video"]
                .get(self.n, {})
                .get(self.key.replace("decoded_", "main_")),
            }
        return None
