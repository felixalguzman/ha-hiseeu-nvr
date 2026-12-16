"""Browse on-recorder clips in the Home Assistant time zone."""

from datetime import date, timedelta
from time import time

from homeassistant.components import websocket_api
from homeassistant.components.media_player import BrowseError, MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt

from . import DOMAIN
from .api import RecorderError
from .archive import FILTERS, clip_args, spans
from .people import person_clips
from .playback import BASE, recorder


async def local_clips(hass, r, n, start, end):
    """Map recorded local HA event timestamps to NVR playback windows."""
    if "recorder" not in hass.config.components:
        return []
    from homeassistant.components.recorder import get_instance, history

    entity_id = er.async_get(hass).async_get_entity_id(
        "event", DOMAIN, f"{r.info['uid']}_{n}_person_detected"
    )
    if not entity_id:
        return []

    def query():
        states = history.get_significant_states(
            hass,
            dt.utc_from_timestamp(start),
            dt.utc_from_timestamp(end + 1),
            [entity_id],
            include_start_time_state=False,
            significant_changes_only=False,
        )
        times = set()
        for state in states.get(entity_id, []):
            if state.attributes.get("detection_source") != "local":
                continue
            stamp = dt.parse_datetime(state.state)
            if stamp and start <= stamp.timestamp() <= end:
                times.add(int(stamp.timestamp()))
        return [(max(start, t - 5), min(end, t + 15)) for t in sorted(times)]

    return await get_instance(hass).async_add_executor_job(query)


async def async_get_media_source(hass):
    return Archive(hass)


def node(path, title, play=False):
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=path,
        title=title,
        media_class=MediaClass.VIDEO if play else MediaClass.DIRECTORY,
        media_content_type="video/mp4" if play else MediaType.VIDEO,
        can_play=play,
        can_expand=not play,
        children=None if play else [],
    )


def local(t):
    return dt.as_local(dt.utc_from_timestamp(t))


def allowed():
    connection = websocket_api.current_connection.get()
    return connection is not None and connection.user.is_admin


class Archive(MediaSource):
    name = "Hiseeu recordings"

    def __init__(self, hass):
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_resolve_media(self, item):
        try:
            if not allowed():
                raise ValueError
            entry, path = item.identifier.split("/", 1)
            n, a, b = clip_args(path)
            recorder(self.hass, entry, n)
        except (ValueError, AttributeError):
            raise Unresolvable(
                "Invalid recording or administrator access required"
            ) from None
        return PlayMedia(f"{BASE}/{entry}/{n}/{a}/{b}.mp4", "video/mp4")

    async def async_browse_media(self, item):
        path = item.identifier or ""
        if not allowed():
            return node(path, "Hiseeu recordings (admin only)")
        try:
            return await self.browse(path)
        except (
            ValueError,
            TypeError,
            KeyError,
            RecorderError,
            OverflowError,
            AttributeError,
        ):
            raise BrowseError(
                "Cannot read the recorder index for this selection"
            ) from None

    async def browse(self, path):
        root = node(path, self.name)
        if not path:
            for e in self.hass.config_entries.async_entries(DOMAIN):
                if e.state == ConfigEntryState.LOADED:
                    for n in e.runtime_data.ids:
                        root.children.append(
                            node(
                                f"{e.entry_id}/{n}",
                                f"{e.title} · {e.runtime_data.channel_label(n)}",
                            )
                        )
            return root
        entry, channel, *parts = path.split("/")
        n = int(channel)
        r = recorder(self.hass, entry, n)
        root.title = r.channel_label(n)
        today = dt.now().date()
        if not parts:
            for i in range(90):
                day = today - timedelta(days=i)
                root.children.append(node(f"{path}/{day}", day.strftime("%a %d %b %Y")))
            return root
        day = date.fromisoformat(parts[0])
        if not 0 <= (today - day).days < 90 or len(parts) > 3:
            raise ValueError
        start = int(dt.start_of_local_day(day).timestamp())
        end = min(
            int(time()),
            int(dt.start_of_local_day(day + timedelta(days=1)).timestamp()) - 1,
        )
        root.title += f" · {day}"

        async def read(a, b, mask):
            if mask == "people" and str(n) in r.config_entry.options.get(
                "local_people", []
            ):
                return await local_clips(self.hass, r, n, a, b)
            async with r.lock:
                if mask == "people":
                    return await self.hass.async_add_executor_job(
                        person_clips, r.client, n, a, b
                    )
                return await self.hass.async_add_executor_job(
                    spans, r.client, n, a, b, mask
                )

        if len(parts) == 1:
            for mask, label in {**FILTERS, "people": "People"}.items():
                root.children.append(node(f"{path}/{mask}", label))
            return root
        mask = "people" if parts[1] == "people" else int(parts[1])
        root.title += " · People" if mask == "people" else f" · {FILTERS[mask]}"
        if len(parts) == 2:
            intervals = await read(start, end, mask)
            for a in reversed(range(start, end, 3600)):
                if any(x < a + 3600 and y > a for x, y in intervals):
                    root.children.append(
                        node(f"{path}/{a}", local(a).strftime("%H:%M %Z"))
                    )
            if not root.children:
                root.title += " · No matching footage"
            return root
        hour = int(parts[2])
        if hour not in range(start, end, 3600):
            raise ValueError
        intervals = await read(hour, min(hour + 3599, end), mask)
        for x, y in intervals:
            for a in range(x, y, 60):
                b = min(a + 60, y)
                title = f"{local(a):%H:%M:%S} – {local(b):%H:%M:%S}"
                root.children.append(node(f"{entry}/{n}/{a}/{b}", title, True))
        return root
