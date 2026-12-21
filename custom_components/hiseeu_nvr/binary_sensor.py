from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.util import dt

from .camera_health import mismatch
from .controls import Camera, Changed, Shield
from .entity import Entity


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    add(
        [
            CameraFlag(r, n, *spec)
            for n in r.ids
            for spec in (
                ("firmware_update", "Firmware update available", "update"),
                ("rectify", "PTZ calibration supported", "axis-arrow"),
                (
                    "resolution_mismatch",
                    "Recording resolution mismatch",
                    "alert-circle",
                ),
                ("codec_mismatch", "Main codec mismatch", "video-alert"),
            )
        ]
    )
    add(
        [Shield(r, None, "shield", "Alarm suppression enabled", "bell-off")]
        + [
            Changed(
                r, n, "identity_changed", "Camera identity changed", "camera-switch"
            )
            for n in set(r.ids) | set(r.ports)
        ]
    )
    add(
        [
            Flag(r, None, key, label, icon)
            for key, label, icon in [
                ("ntp", "NTP enabled", "clock"),
                ("sync", "Camera time sync", "clock-check"),
                ("cloud_enabled", "Cloud enabled", "cloud"),
            ]
        ]
        + [
            Flag(r, n, key, label, icon)
            for n in r.ids
            for key, label, icon in [
                ("recording", "Recording", "record-rec"),
                ("audio", "Audio recording enabled", "microphone"),
                ("motion_enabled", "Motion detection enabled", "motion-sensor"),
                ("tamper_enabled", "Tamper detection enabled", "shield"),
                ("loss_enabled", "Video loss detection enabled", "video-off"),
                ("record_problem", "Recording problem", "alert-circle"),
                ("recording_gap", "Recording gap", "timeline-alert"),
            ]
        ]
    )
    add(
        [
            DriveFault(r, None, "disk_fault", "HDD problem", "harddisk"),
            Health(r, None, "connected", "Recorder reachable", "server-network"),
        ]
        + [
            Health(r, n, *spec)
            for n in r.ids
            for spec in (
                ("online", "Online", "lan-connect"),
                ("healthy", "Main stream healthy", "video-check"),
            )
        ]
    )


class Health(Entity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def available(self):
        return self.n is None or super().available

    @property
    def is_on(self):
        if self.n is None:
            return self.coordinator.last_update_success
        if self.key == "online":
            return self.channel.get("online", False)
        if not self.channel.get("online"):
            return False
        return self.result.get("healthy")


class DriveFault(Entity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        codes = set(self.coordinator.data["drive_status"].values())
        if not codes or codes.intersection({1, 5, 7}):
            return True
        if codes.issubset({3, 4}):
            return False
        return None


class Flag(Entity, BinarySensorEntity):
    @property
    def device_class(self):
        if self.key in ("record_problem", "recording_gap"):
            return BinarySensorDeviceClass.PROBLEM
        return None

    @property
    def is_on(self):
        data = self.coordinator.data
        if self.n is None:
            return data.get(self.key)
        if self.key == "audio":
            return data["plans"][self.n].get(self.key)
        return data["activity"][self.n].get(self.key)


class CameraFlag(Camera, BinarySensorEntity):
    @property
    def device_class(self):
        if self.key == "firmware_update":
            return BinarySensorDeviceClass.UPDATE
        if self.key.endswith("mismatch"):
            return BinarySensorDeviceClass.PROBLEM
        return None

    @property
    def firmware(self):
        r = self.coordinator
        result = r.config_entry.options.get("firmware_results", {}).get(
            self.channel.get("_identity"), {}
        )
        if dt.utcnow().timestamp() - result.get("checked", 0) > 604860 or result.get(
            "installed"
        ) != r.data["firmware"].get(self.n):
            return {}
        return result

    @property
    def is_on(self):
        data = self.coordinator.data
        if self.key == "firmware_update":
            return self.firmware.get("available")
        if self.key == "rectify":
            return self.info.get("rectify")
        if self.key == "codec_mismatch":
            return mismatch(
                self.result.get("decoded_codec"),
                data["video"].get(self.n, {}).get("main_codec"),
            )
        return data["activity"][self.n].get(self.key)

    @property
    def extra_state_attributes(self):
        if self.key == "firmware_update":
            result = self.firmware
            checked = result.get("checked")
            return {
                "latest_offered": result.get("version"),
                "last_success": dt.utc_from_timestamp(checked).isoformat()
                if checked
                else None,
            }
        return None
