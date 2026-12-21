"""On-demand site checks. No configuration writes, video retention or captures."""

import asyncio
from time import time

from homeassistant.components import persistent_notification
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt

from .api import RecorderError
from .archive import spans
from .camera_health import mismatch


def indexed_seconds(client, n, start, end):
    try:
        return end - start - sum(b - a for a, b in spans(client, n, start, end))
    except (RecorderError, KeyError, TypeError, ValueError, AttributeError):
        return None


def summarize(samples):
    if not samples:
        return {"samples": 0}
    return {
        "samples": len(samples),
        "min_w": min(samples),
        "max_w": max(samples),
        "zeros": samples.count(0),
    }


async def sample(r, samples):
    loop = asyncio.get_running_loop()
    end = loop.time() + 65
    while loop.time() < end:
        tick = loop.time()
        async with r.power_lock:
            if r._shutdown_requested:
                return
            power = await r.hass.async_add_executor_job(r.meter.read)
        if power is None:
            return
        for n, values in samples.items():
            w = power["ports"].get(n)
            if w is not None:
                values.append(w)
        await asyncio.sleep(max(0, 1 - (loop.time() - tick)))


async def run_checks(r):
    samples = {n: [] for n in r.ports}
    run = r.hass.async_add_executor_job
    await r.async_refresh()
    if not r.last_update_success:
        raise RecorderError("Recorder unavailable")
    data = r.data
    ids = sorted(set(r.ids) | set(r.ports))
    rows = {}
    registry = er.async_get(r.hass)
    end = int(time()) - 20
    async with asyncio.TaskGroup() as group:
        if samples:
            group.create_task(sample(r, samples))
        for n in ids:
            online = data["channels"].get(n, {}).get("online", False)
            row = rows[str(n)] = {
                "name": r.channel_label(n),
                "online": online,
                "extended": data.get("extended", {}).get(n),
                "recording": data["activity"].get(n, {}).get("recording"),
                "kbps": data["activity"].get(n, {}).get("record_rate"),
                "schedule": data["plans"].get(n, {}).get("schedule"),
            }
            if not online:
                continue
            event = registry.async_get_entity_id(
                "event", "hiseeu_nvr", f"{r.info['uid']}_{n}_person_detected"
            )
            state = r.hass.states.get(event) if event else None
            row["detector"] = (
                "local"
                if str(n) in r.config_entry.options.get("local_people", [])
                else "nvr"
            )
            row["identity_changed"] = r.data["identity"].get(n, {}).get("changed")
            row["tracking"] = r.data["features"].get(n, {}).get("tracking")
            row["detector_ready"] = bool(state and state.state != "unavailable")
            async with r.probe_lock:
                metrics = {}
                row["startup_s"] = await run(r.client.probe, n, metrics)
            row.update(metrics)
            video = data["video"].get(n, {})
            row.update(
                firmware=data["firmware"].get(n),
                image_rotation=data["features"]
                .get(n, {})
                .get("image", {})
                .get("ImageRotation"),
                configured_codec=video.get("main_codec"),
                configured_resolution=video.get("main_resolution"),
                codec_mismatch=mismatch(
                    metrics.get("decoded_codec"), video.get("main_codec")
                ),
                record_resolution=data["activity"][n].get("record_resolution"),
                resolution_mismatch=data["activity"][n].get("resolution_mismatch"),
            )
            async with r.lock:
                row["missing_s"] = await run(
                    indexed_seconds, r.client, n, end - 300, end
                )
    for n, values in samples.items():
        rows[str(n)].update(summarize(values))
    return rows


def describe(n, row):
    name = f"{n} · {row['name']}"
    watts = f"{row['min_w']}–{row['max_w']} W" if row.get("samples") else "PoE unknown"
    if not row["online"]:
        return f"{name} — offline or unused, {watts}"
    stream = (
        "decode failed" if row["startup_s"] is None else f"video {row['startup_s']} s"
    )
    if row.get("decoded_codec"):
        stream += f" {row['decoded_codec']} {row['decoded_resolution']}"
    if row.get("codec_mismatch"):
        stream += " (codec mismatch)"
    if row.get("resolution_mismatch"):
        stream += " (recording resolution mismatch)"
    gap = (
        "index unavailable"
        if row["missing_s"] is None
        else f"{row['missing_s']} s missing"
    )
    detector = row["detector"] if row["detector_ready"] else "unavailable"
    return f"{name} — {stream}, {gap}, {watts}, person detector {detector}"


async def diagnose(r):
    r.diagnostic_status = "Running"
    r.report = {}
    r.async_update_listeners()
    try:
        rows = await run_checks(r)
        r.report = {"completed": dt.utcnow().isoformat(), "channels": rows}
        r.diagnostic_status = "Complete"
        message = (
            "Recording index covers five minutes ending 20 seconds before the test. Offline ports may be unused.\n\n"
            + "\n\n".join(describe(n, row) for n, row in rows.items())
        )
    except (
        RecorderError,
        ExceptionGroup,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
    ):
        r.diagnostic_status = "Failed"
        message = "Diagnostics could not finish. Check recorder connectivity and retry."
    finally:
        r.async_update_listeners()
    persistent_notification.async_create(
        r.hass,
        message,
        title="Hiseeu NVR diagnostics",
        notification_id=f"hiseeu_checks_{r.info['uid']}",
    )
