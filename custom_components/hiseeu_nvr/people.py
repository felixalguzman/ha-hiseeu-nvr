"""Classified pedestrian records from the Y-series target index."""

from .api import RecorderError

LOOKBACK = 180


def pedestrians(client, channel, start, end):
    """RecordTargetType.PEDESTRIAN=8, distinct from generic RecordType bits."""
    data = client.request(
        f"Channels/{channel}/Media/Private/Record/Target?Begin={start}&End={end}&Types=8"
    )
    rows = data.get("RecordInfos", [])
    if not isinstance(rows, list) or data.get("Nums") != len(rows):
        raise RecorderError("Invalid target index")
    found = set()
    for row in rows:
        if not isinstance(row, dict):
            raise RecorderError("Invalid target")
        a, b = row.get("Begin"), row.get("End")
        if type(a) is not int or type(b) is not int or min(a, b) <= 0:
            raise RecorderError("Invalid target interval")
        # Some firmware returns a reversed span among otherwise valid entries.
        if b < a:
            continue
        if start <= b <= end:
            found.add((a, b))
    return sorted(found, key=lambda pair: pair[1])


class Cursor:
    """One event per indexed interval, including records published late."""

    def __init__(self, started):
        self.started = started
        self.seen = {}

    def update(self, intervals, now):
        self.seen = {a: b for a, b in self.seen.items() if b >= now - LOOKBACK}
        fresh = []
        for a, b in intervals:
            if a not in self.seen and b > self.started and now - LOOKBACK <= b <= now:
                fresh.append((a, b))
            self.seen[a] = max(b, self.seen.get(a, 0))
        return fresh


def person_clips(client, channel, start, end):
    """Include context after the tag because some NVR timestamps precede the crossing."""
    return [
        (max(a, start, b - 40), min(end, b + 15))
        for a, b in pedestrians(client, channel, start, end)
    ]
