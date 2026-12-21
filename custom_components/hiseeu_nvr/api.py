"""Local YNVR-P-8 API. All I/O runs in an executor."""

from copy import deepcopy
from hashlib import sha256
from time import monotonic, time
from urllib.parse import quote

import av
import requests
from requests.auth import HTTPDigestAuth


class RecorderError(Exception):
    """Sanitized error safe for HA logs."""


class AuthenticationError(RecorderError):
    pass


class Client:
    def __init__(self, host, username, password):
        self.host = host
        self.auth = HTTPDigestAuth(username, password)
        self._rtsp = f"rtsp://{quote(username, safe='')}:{quote(password, safe='')}@{host}:554/unicast"

    def request(self, path, body=None, *, version="V1.0", empty_put=False):
        try:
            with requests.Session() as session:
                session.trust_env = False
                r = session.request(
                    "GET" if body is None and not empty_put else "PUT",
                    f"http://{self.host}/LAPI/{version}/{path}",
                    auth=self.auth,
                    json=body,
                    allow_redirects=False,
                    timeout=(3, 8),
                )
                if r.status_code in (401, 403):
                    raise AuthenticationError("Recorder refused access")
                r.raise_for_status()
                result = r.json()["Response"]
                if (empty_put or body is not None) and result.get("Data") is None:
                    result["Data"] = {}
                if result["ResponseCode"] != 0 or not isinstance(
                    result.get("Data", {}), dict
                ):
                    raise RecorderError("Recorder rejected request")
                return result.get("Data", {})
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise RecorderError("No valid response from recorder") from None

    def identify(self):
        info = self.request("System/DeviceInfo")
        if not info.get("SerialNumber") or not info.get("DeviceModel"):
            raise RecorderError("Missing recorder identity")
        return {
            "uid": sha256(str(info["SerialNumber"]).encode()).hexdigest()[:20],
            "model": info["DeviceModel"],
            "firmware": info.get("FirmwareVersion", "").strip(),
        }

    def channels(self):
        rows = self.request("Channels/System/ChannelDetailInfos")["DetailInfos"]
        return {
            r["ID"]: {
                "online": r["Status"] == 1,
                "_identity": fingerprint(self.host, r) if r["Status"] == 1 else None,
                "poe": r.get("PoEStatus"),
                "physical_port": r.get("IsPoEPort") == 1,
                "reason": r.get("OffReason"),
                "model": r.get("DeviceModel"),
            }
            for r in rows
            if isinstance(r["ID"], int) and 1 <= r["ID"] <= 16
        }

    def video(self, n):
        return self.request(f"Channels/{n}/Media/Video")

    def snapshot(self, ids, full):
        rows = self.channels()
        clock = self.request("System/Time")
        disks = self.request("Storage/Containers/DetailInfos")["LocalHDDList"]
        total = sum(d["TotalCapacity"] for d in disks)
        free = sum(d["RemainCapacity"] for d in disks)
        result = {
            "channels": rows,
            "clock": round(clock["DeviceTime"] - time()),
            "zone": clock["TimeZone"],
            "free": round(100 * free / total, 1) if total else None,
            "disks": len(disks),
            "drive_status": {str(d["ID"]): d.get("Status") for d in disks},
            "remaining": free,
            "total": total,
        }
        if full:
            result["firmware"] = {
                d["ID"]: d["FirmwareVersion"].strip()
                for d in self.request("Channels/System/DeviceInfos")["DeviceInfos"]
            }
            result["video"] = {}
            for n in ids:
                if rows.get(n, {}).get("online"):
                    try:
                        result["video"][n] = settings(self.video(n))
                    except AuthenticationError:
                        raise
                    except (RecorderError, KeyError, ValueError, TypeError):
                        continue
        return result

    def change(self, n, original, new):
        """Only accept a fresh read, preserve all unrelated fields, never retry writes."""
        current = self.video(n)
        if current.get("ID") != n or settings(current) != original:
            raise RecorderError("Settings changed. Reopen the form")
        if new["main_codec"] != new["preview_codec"]:
            raise RecorderError("Firmware may apply one codec to both streams")
        updated = deepcopy(current)
        for row in updated["VideoStreamInfos"]:
            if row["ID"] not in (0, 1):
                continue
            prefix = "main" if row["ID"] == 0 else "preview"
            info = row["VideoEncodeInfo"]
            info.update(
                EncodeFormat={"H.264": 1, "H.265": 2}[new[prefix + "_codec"]],
                BitRate=new[prefix + "_bitrate"],
                FrameRate=new[prefix + "_fps"],
                IFrameInterval=new[prefix + "_interval"],
            )
        if current != updated:
            self.request(f"Channels/{n}/Media/Video", updated)

    def preview_url(self, n):
        return f"{self._rtsp}/c{n}/s1/live"

    def replay_url(self, n, start, end):
        """Use the configured host, never a destination from the index."""
        return self._rtsp.removesuffix("/unicast") + f"/c{n}/b{start}/e{end}/replay/s0/"

    def probe(self, n, metrics=None):
        """Require two decoded frames with advancing timestamps. Discard all pixels."""
        start = monotonic()
        try:
            with av.open(
                f"{self._rtsp}/c{n}/s0/live",
                options={
                    "rtsp_transport": "tcp",
                    "analyzeduration": "1000000",
                    "probesize": "256000",
                },
                timeout=(6, 6),
            ) as stream:
                first = None
                for frame in stream.decode(video=0):
                    elapsed = monotonic() - start
                    if elapsed > 12:
                        break
                    if frame.pts is None:
                        continue
                    if first is None:
                        first = (frame.pts, round(elapsed, 2))
                    elif frame.pts > first[0]:
                        if metrics is not None:
                            codec = stream.streams.video[0].codec_context.name
                            metrics.update(
                                decoded_codec={"hevc": "H.265", "h264": "H.264"}.get(
                                    codec, codec
                                ),
                                decoded_resolution=f"{frame.width}×{frame.height}",
                            )
                        return first[1]
        except (av.error.FFmpegError, OSError, ValueError, RuntimeError, StopIteration):
            # Libav exceptions can include RTSP credentials.
            return None
        return None


def settings(video):
    out = {}
    for row in video["VideoStreamInfos"]:
        if row["ID"] not in (0, 1):
            continue
        key = "main" if row["ID"] == 0 else "preview"
        info = row["VideoEncodeInfo"]
        out[key + "_codec"] = {1: "H.264", 2: "H.265"}[info["EncodeFormat"]]
        out[key + "_bitrate"] = info["BitRate"]
        out[key + "_fps"] = info["FrameRate"]
        out[key + "_interval"] = info["IFrameInterval"]
        res = info["Resolution"]
        out[key + "_resolution"] = f"{res['Width']}×{res['Height']}"
    if len(out) != 10:
        raise RecorderError("Expected two streams")
    return out


def fingerprint(host, row):
    mac = (
        str((row.get("AddressInfo") or {}).get("MAC", ""))
        .lower()
        .replace(":", "")
        .replace("-", "")
    )
    if (
        len(mac) != 12
        or any(c not in "0123456789abcdef" for c in mac)
        or mac in {"0" * 12, "f" * 12}
    ):
        return None
    return sha256(f"{host}/{mac}".encode()).hexdigest()
