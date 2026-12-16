"""Read indexed footage independently of the live recording flag."""

from time import time

from .api import RecorderError

FILTERS = {
    0: "All recordings",
    4: "Motion",
    8: "Alarm input",
    16: "Video loss",
    32: "Audio detection",
    256: "Face detection",
    512: "Line crossing",
    1024: "Intrusion",
}


def spans(client, n, start, end, mask=0):
    """Merge adjacent sections, preserving holes. Firmware can ignore Offset."""

    def read(a, b, depth):
        data = client.request(
            f"Channels/{n}/Media/Video/Streams/0/Records?Begin={a}&End={b}&Limit=100&Offset=0"
        )
        rows = data.get("RecordInfos")
        if data.get("Nums") == 0 and not rows:
            return []
        if not isinstance(rows, list) or data.get("Nums") != len(rows):
            raise RecorderError("Incomplete recording index")
        if len(rows) >= 100:
            if depth >= 7 or b - a < 2:
                raise RecorderError("Too many recording fragments")
            mid = (a + b) // 2
            return read(a, mid, depth + 1) + read(mid + 1, b, depth + 1)
        return [
            (max(a, r["Begin"]), min(b, r["End"]))
            for r in rows
            if not mask or r["RecordType"] & mask
        ]

    out = []
    for a, b in sorted(read(start, end, 0)):
        if b < a:
            continue
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def gap(intervals, start, end):
    """Allow short file boundaries and index lag."""
    for a, b in intervals:
        if a - start >= 60:
            return True
        start = max(start, b)
    return end - start >= 60


def audit(client, ids):
    end = int(time()) - 20
    start = end - 300
    result = {}
    for n in ids:
        try:
            result[n] = gap(spans(client, n, start, end), start, end)
        except (RecorderError, KeyError, TypeError, ValueError, AttributeError):
            result[n] = None
            if len(result) == 1:
                # Avoid multiplying a network timeout across all channels.
                return dict.fromkeys(ids)
    return result


def clip_args(path):
    n, a, b = map(int, path.split("/"))
    if not (1 <= n <= 16 and 0 < a < b <= int(time()) and b - a <= 60):
        raise ValueError
    return n, a, b
