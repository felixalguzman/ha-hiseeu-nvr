"""Publish one HA event entity per channel, independent of ONVIF state."""

import logging
from datetime import timedelta
from time import time

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.requirements import RequirementsNotFound, async_process_requirements
from homeassistant.util import dt
from requests import RequestException

from .api import RecorderError
from .entity import Entity
from .local_people import Detector, start_worker
from .people import LOOKBACK, Cursor, pedestrians

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, add):
    r = entry.runtime_data
    entities = [Person(r, n) for n in r.ids]
    add(list(entities))
    local = [e for e in entities if e.local]
    entities = [e for e in entities if not e.local]
    if local:
        entry.async_create_background_task(
            hass, setup_local(hass, entry, local), "Hiseeu local detection"
        )
    if not entities:
        return
    index = 0
    busy = False

    async def poll(now):
        nonlocal index, busy
        if busy or not r.last_update_success or r.lock.locked():
            return
        entity = entities[index]
        index = (index + 1) % len(entities)
        if (
            entity.hass is None
            or not entity.enabled
            or not entity.channel.get("online")
        ):
            return
        busy = True
        try:
            await entity.refresh()
        finally:
            busy = False

    entry.async_on_unload(async_track_time_interval(hass, poll, timedelta(seconds=2)))


async def setup_local(hass, entry, entities):
    try:
        await async_process_requirements(
            hass, "hiseeu_nvr", ["ncnn==1.0.20261020"], is_built_in=False
        )
        model = await hass.async_add_executor_job(
            Detector, hass.config.path(".storage", "hiseeu_models")
        )
    except (
        RequirementsNotFound,
        ImportError,
        OSError,
        ValueError,
        RuntimeError,
        RequestException,
    ) as err:
        _LOGGER.error(
            "Local person detection failed to initialize (%s)", type(err).__name__
        )
        return
    for entity in entities:
        if entity.enabled and not entity.coordinator._shutdown_requested:

            def report(online, trigger, score, e=entity):
                hass.loop.call_soon_threadsafe(e.local_update, online, trigger, score)

            entry.async_on_unload(
                start_worker(entity.coordinator.client, entity.n, model, report)
            )


class Person(Entity, EventEntity):
    _attr_device_class = EventDeviceClass.MOTION

    def __init__(self, r, n):
        super().__init__(r, n, "person_detected", "Person detected", "account-eye")
        self._attr_event_types = ["person_detected"]
        self.local = str(n) in r.config_entry.options.get("local_people", [])
        self.cursor = Cursor(int(time()))
        self.ready = False
        self.retry_at = 0

    @property
    def available(self):
        if self.coordinator.data.get("identity", {}).get(self.n, {}).get("changed"):
            return False
        if not self.local:
            data = self.coordinator.data
            if (
                data.get("plans", {}).get(self.n, {}).get("schedule") == "Continuous"
                and data.get("activity", {}).get(self.n, {}).get("record_problem")
                is True
            ):
                return False
        return self.ready and super().available and bool(self.channel.get("online"))

    @property
    def extra_state_attributes(self):
        return {"detection_source": "local" if self.local else "nvr"}

    @callback
    def local_update(self, online, trigger, score):
        r = self.coordinator
        if r._shutdown_requested or self.hass is None or not self.enabled:
            return
        if self.ready != online:
            self.ready = online
            self.async_write_ha_state()
        if trigger and self.available:
            self._trigger_event(
                "person_detected",
                {
                    "channel": self.n,
                    "camera_name": r.channel_label(self.n),
                    "score": round(score, 3),
                },
            )
            self.async_write_ha_state()

    async def refresh(self):
        now = int(time())
        if now < self.retry_at:
            return
        r = self.coordinator
        async with r.lock:
            try:
                rows = await self.hass.async_add_executor_job(
                    pedestrians, r.client, self.n, now - LOOKBACK, now
                )
            except (RecorderError, ValueError, TypeError, AttributeError):
                self.retry_at = now + 60
                if self.ready and not r._shutdown_requested:
                    self.ready = False
                    self.async_write_ha_state()
                return
        if r._shutdown_requested or not self.channel.get("online"):
            return
        changed = not self.ready
        self.ready = True
        fresh = self.cursor.update(rows, now)
        if changed:
            self.async_write_ha_state()
        if not self.available:
            return
        for a, b in fresh:
            self._trigger_event(
                "person_detected",
                {
                    "channel": self.n,
                    "camera_name": r.channel_label(self.n),
                    "record_start": dt.utc_from_timestamp(a).isoformat(),
                    "record_end": dt.utc_from_timestamp(b).isoformat(),
                },
            )
            self.async_write_ha_state()
