"""Hiseeu diagnostics alongside the existing ONVIF camera entities."""

import asyncio
import logging
from collections import defaultdict
from datetime import timedelta

from homeassistant.components import persistent_notification
from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt

from .api import AuthenticationError, Client, RecorderError
from .archive import audit
from .features import inventory, update_identity
from .monitoring import recording_problem, telemetry
from .power import PowerMeter
from .transmission import read_modes

DOMAIN = "hiseeu_nvr"
PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.SWITCH,
]
_LOGGER = logging.getLogger(__name__)


class Recorder(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=60),
        )
        self.client = Client(**entry.data)
        self.meter = PowerMeter(**entry.data)
        self.powered = set()
        self.power_lock = asyncio.Lock()
        self.lock = asyncio.Lock()
        self.probe_lock = asyncio.Lock()
        self.diagnostic_status = "Ready"
        self.report = {}
        self.diagnostic_task = None
        self.results = {}
        self.gaps = {}
        self.playback_lock = asyncio.Lock()
        self.failures = defaultdict(int)
        self._cleared = set()
        self.cursor = 0
        self.cycle = 0

    async def _async_setup(self):
        run = self.hass.async_add_executor_job
        try:
            self.info = await run(self.client.identify)
            if self.info["uid"] != self.config_entry.unique_id:
                raise ConfigEntryNotReady("Recorder identity changed")
            rows = await run(self.client.channels)
        except AuthenticationError as e:
            raise ConfigEntryAuthFailed from e
        except (RecorderError, KeyError, TypeError) as e:
            raise ConfigEntryNotReady("Unable to read recorder") from e
        known = self.config_entry.options.get("channels", [])
        self.ids = sorted(
            set(known) | {n for n, d in rows.items() if d["online"] or d["model"]}
        )
        self.ports = sorted(n for n, row in rows.items() if row["physical_port"])
        if self.ids != known:
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                options={**self.config_entry.options, "channels": self.ids},
            )

    def channel_label(self, n):
        """Use the user's HA device name without changing stable identifiers."""
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, f"{self.info['uid']}_{n}"), self.config_entry.entry_id
        )
        if device and device.name_by_user:
            return device.name_by_user
        return f"Channel {n}"

    def check(self, key, good, message):
        before = self.failures[key]
        self.failures[key] = 0 if good else before + 1
        nid = f"{DOMAIN}_{self.info['uid']}_{key}"
        if self.failures[key] == 2:
            persistent_notification.async_create(
                self.hass, message, title="Hiseeu NVR", notification_id=nid
            )
        elif good and (before >= 2 or key not in self._cleared):
            persistent_notification.async_dismiss(self.hass, nid)
            self._cleared.add(key)

    async def _async_update_data(self):
        async with self.lock:
            try:
                full = self.cycle % 5 == 0
                values = await self.hass.async_add_executor_job(
                    self.client.snapshot, self.ids, full
                )
                values.update(
                    await self.hass.async_add_executor_job(
                        telemetry, self.client, self.ids, full
                    )
                )
                update_identity(self, values)
                if full:
                    values.update(
                        await self.hass.async_add_executor_job(
                            inventory,
                            self.client,
                            [
                                n
                                for n in self.ids
                                if values["channels"].get(n, {}).get("online")
                            ],
                        )
                    )
                    values["extended"] = await self.hass.async_add_executor_job(
                        read_modes, self.client, self.ports
                    )
            except AuthenticationError as e:
                raise ConfigEntryAuthFailed from e
            except (RecorderError, KeyError, ValueError, TypeError) as e:
                self.check(
                    "connection",
                    False,
                    "Recorder polling failed twice. Check power and network access.",
                )
                raise UpdateFailed("Unable to poll the recorder") from e
            self.check("connection", True, "")
            self.cycle += 1
            merged = {**(self.data or {}), **values}
            for n, state in values["identity"].items():
                self.check(
                    f"identity_{n}",
                    not state["changed"],
                    f"Camera on channel {n} changed. Check the view and detection source before accepting the camera.",
                )
                if state["changed"]:
                    merged["features"].pop(n, None)
            if self.cycle % 2 == 1:
                watched = [
                    n
                    for n in self.ids
                    if merged["plans"][n].get("schedule") == "Continuous"
                ]
                self.gaps = (
                    await self.hass.async_add_executor_job(audit, self.client, watched)
                    if watched
                    else {}
                )
                for n in self.ids:
                    missing = self.gaps.get(n)
                    if missing is not None or n not in watched:
                        self.check(
                            f"gap_{n}",
                            not missing,
                            f"{self.channel_label(n)} has at least a minute of missing indexed footage in the last five minutes. Check the NVR archive.",
                        )
                    elif self.failures[f"gap_{n}"] < 2:
                        self.failures[f"gap_{n}"] = 0
            for n in self.ids:
                row = values["activity"][n]
                row["recording_gap"] = (
                    self.gaps.get(n)
                    if merged["plans"][n].get("schedule") == "Continuous"
                    else None
                )
                issue = recording_problem(row, merged["plans"][n].get("schedule"))
                row["record_problem"] = issue
                if issue is None:
                    if self.failures[f"record_{n}"] < 2:
                        self.failures[f"record_{n}"] = 0
                else:
                    self.check(
                        f"record_{n}",
                        not issue,
                        f"{self.channel_label(n)} reported stopped continuous recording or zero recording bitrate on two consecutive polls. Check playback on the recorder.",
                    )
                online = values["channels"].get(n, {}).get("online", False)
                self.check(
                    f"offline_{n}",
                    online,
                    f"{self.channel_label(n)} has been offline for two consecutive polls.",
                )
                if not online:
                    self.results.pop(n, None)
            merged["power"] = (self.data or {}).get("power")
            return merged

    async def poll_power(self, now):
        """Keep the short-lived web session active without delaying the main poll."""
        if self.power_lock.locked() or self._shutdown_requested:
            return
        async with self.power_lock:
            power = await self.hass.async_add_executor_job(self.meter.read)
            if self._shutdown_requested:
                return
            self.data["power"] = power
            for n in self.ports:
                watts = (power or {}).get("ports", {}).get(n)
                key = f"power_{n}"
                if watts is None:
                    if self.failures[key] < 2:
                        self.failures[key] = 0
                    continue
                if watts > 0:
                    self.powered.add(n)
                if n in self.powered:
                    self.check(
                        key,
                        watts > 0,
                        f"PoE port {n} dropped to 0 W for two consecutive polls. Check the cable and camera.",
                    )
            self.async_update_listeners()

    async def test(self, n):
        async with self.probe_lock:
            seconds = await self.hass.async_add_executor_job(self.client.probe, n)
            if self._shutdown_requested:
                return
            self.check(
                f"stream_{n}",
                seconds is not None,
                f"{self.channel_label(n)} failed two main stream checks. Verify live playback and recording.",
            )
            self.results[n] = {
                "latency": seconds,
                "healthy": seconds is not None,
                "tested": dt.utcnow(),
                "misses": self.failures[f"stream_{n}"],
            }
            self.async_update_listeners()

    async def tick(self, now):
        if (
            not self.ids
            or not self.last_update_success
            or self.probe_lock.locked()
            or not self.config_entry.options.get("monitor", True)
        ):
            return
        n = self.ids[self.cursor % len(self.ids)]
        self.cursor += 1
        if self.data["channels"].get(n, {}).get("online"):
            await self.test(n)


async def async_setup(hass, config):
    from .playback import ClipView

    hass.http.register_view(ClipView(hass))
    return True


async def async_setup_entry(hass, entry):
    recorder = Recorder(hass, entry)
    entry.runtime_data = recorder
    await recorder.async_config_entry_first_refresh()
    if recorder.ports:
        entry.async_on_unload(
            async_track_time_interval(hass, recorder.poll_power, timedelta(seconds=20))
        )
    local = entry.options.get("local_people", [])

    async def options_changed(hass, updated):
        if updated.options.get("local_people", []) != local:
            hass.config_entries.async_schedule_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(options_changed))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(
        async_track_time_interval(hass, recorder.tick, timedelta(seconds=60))
    )
    return True


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    async with entry.runtime_data.power_lock:
        await hass.async_add_executor_job(entry.runtime_data.meter.close)
    return True
