"""Short, on-demand video-only MP4 previews. Never expose the RTSP URL."""

import asyncio
from fractions import Fraction
from time import monotonic

import av
from aiohttp import web
from homeassistant.components.http import KEY_HASS_USER, HomeAssistantView
from homeassistant.config_entries import ConfigEntryState

from . import DOMAIN
from .archive import clip_args

BASE = "/api/hiseeu_nvr/playback"


def recorder(hass, entry_id, n):
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        not entry
        or entry.domain != DOMAIN
        or entry.state != ConfigEntryState.LOADED
        or n not in entry.runtime_data.ids
    ):
        raise ValueError
    return entry.runtime_data


class Sink:
    def __init__(self, write):
        self.write = write


def frames(src):
    """The recorder leaves RTSP open at the end of a recording."""
    try:
        yield from src.decode(video=0)
    except (av.error.ExitError, av.error.EOFError):
        return


def transcode(client, n, a, b, write):
    """Run in one worker. Keep credentials and libav errors out of logs."""
    deadline = monotonic() + b - a + 15
    try:
        with av.open(
            client.replay_url(n, a, b + 6),
            options={"rtsp_transport": "tcp", "analyzeduration": "1000000"},
            timeout=(7, 7),
        ) as src:
            fps = max(1, min(30, round(float(src.streams.video[0].average_rate or 15))))
            with av.open(
                Sink(write),
                mode="w",
                format="mp4",
                options={"movflags": "empty_moov+default_base_moof+frag_keyframe"},
            ) as dst:
                out = dst.add_stream("libx264", rate=fps)
                out.width, out.height = 1280, 720
                out.pix_fmt = "yuv420p"
                out.gop_size = fps
                out.codec_context.thread_count = 2
                out.options = {
                    "preset": "ultrafast",
                    "tune": "zerolatency",
                    "crf": "25",
                    "maxrate": "2200k",
                    "bufsize": "2200k",
                }
                first = None
                last = -1
                for i, frame in enumerate(frames(src)):
                    if monotonic() > deadline or i >= 30 * (b - a):
                        break
                    if first is None and frame.pts is not None:
                        first = frame.time - i / fps
                    pts = (
                        round((frame.time - first) * fps)
                        if frame.pts is not None
                        else last + 1
                    )
                    if pts >= (b - a) * fps:
                        break
                    if pts <= last:
                        continue
                    img = frame.reformat(width=1280, height=720, format="yuv420p")
                    img.time_base = Fraction(1, fps)
                    img.pts = last = pts
                    dst.mux(out.encode(img))
                dst.mux(out.encode(None))
                return last >= 0
    except (
        av.error.FFmpegError,
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        OverflowError,
    ):
        return False


class ClipView(HomeAssistantView):
    name = "api:hiseeu_nvr:playback"
    url = BASE + "/{entry_id}/{n}/{start}/{end}.mp4"
    requires_auth = True

    def __init__(self, hass):
        self.hass = hass

    async def get(self, request, entry_id, n, start, end):
        if not request[KEY_HASS_USER].is_admin:
            raise web.HTTPForbidden
        try:
            args = clip_args(f"{n}/{start}/{end}")
            r = recorder(self.hass, entry_id, args[0])
        except ValueError:
            raise web.HTTPNotFound from None
        if r.playback_lock.locked():
            raise web.HTTPTooManyRequests
        response = web.StreamResponse(
            headers={
                "Content-Type": "video/mp4",
                "Cache-Control": "private, no-store",
                "Accept-Ranges": "none",
            }
        )
        if request.method == "HEAD":
            return response
        loop = asyncio.get_running_loop()

        async def send(data):
            if not response.prepared:
                await response.prepare(request)
            await response.write(data)

        def write(data):
            future = asyncio.run_coroutine_threadsafe(send(bytes(data)), loop)
            try:
                future.result(8)
            except (
                av.error.FFmpegError,
                OSError,
                ValueError,
                TypeError,
                RuntimeError,
                OverflowError,
            ):
                future.cancel()
                raise
            return len(data)

        async with r.playback_lock:
            ok = await self.hass.async_add_executor_job(
                transcode, r.client, *args, write
            )
        if not ok and not response.prepared:
            raise web.HTTPBadGateway
        return response
