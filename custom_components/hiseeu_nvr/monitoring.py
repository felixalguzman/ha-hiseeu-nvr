"""Read optional Y-series recorder telemetry, keeping only whitelisted fields."""

from .api import RecorderError


def flag(value):
    return bool(value) if value in (0, 1) else None


def parse_schedule(data):
    """Keep the recorder's day IDs. Require all seven days before assuming 24/7."""
    days = {}
    for day in data.get("WeekPlan", {}).get("Days", []):
        slots = []
        for part in day["TimeSectionInfos"]:
            start, end = part["Begin"], part["End"]
            if start != end:
                slots.append({"begin": start, "end": end, "type": part["ArmingType"]})
        days[str(day["ID"])] = slots
    continuous = all(
        days.get(str(i)) == [{"begin": "00:00:00", "end": "24:00:00", "type": 0}]
        for i in range(1, 8)
    )
    enabled = flag(data.get("Enabled"))
    label = None
    if enabled is not None:
        label = (
            "Disabled" if not enabled else ("Continuous" if continuous else "Custom")
        )
    return {
        "schedule": label,
        "periods": days,
        "audio": flag(data.get("IsAudioStorage")),
    }


def recording(row):
    return {
        "recording": flag(row.get("RecordStatus")),
        "record_fps": row.get("FrameRate"),
        "record_rate": row.get("BitRate"),
        "diagnosis": row.get("Diagnosis"),
        "record_type": row.get("RecordType"),
        "width": row.get("Width"),
        "height": row.get("Height"),
    }


def recording_problem(row, schedule):
    """Only report a stopped recorder if continuous recording was expected."""
    active = row.get("recording")
    if active is True:
        if row.get("record_rate") is None:
            return None
        return row["record_rate"] == 0
    if active is False and schedule == "Continuous":
        return True
    return None


def telemetry(client, ids, full):
    def read(path):
        try:
            return client.request(path) or {}
        except RecorderError:
            return {}

    def by_channel(path, key):
        return {
            r["ID"]: r
            for r in read(path).get(key) or []
            if isinstance(r, dict) and r.get("ID") in ids
        }

    records = by_channel("Channels/System/RecordStatus", "Statuses")
    alarms = by_channel("Channels/System/AlarmStatus", "Statuses")
    data = {"activity": {}}
    for n in ids:
        alarm = alarms.get(n, {})
        data["activity"][n] = {
            **recording(records.get(n, {})),
            "motion_enabled": flag(alarm.get("MotionDetectionStatus")),
            "tamper_enabled": flag(alarm.get("TemperDetectionStatus")),
            "loss_enabled": flag(alarm.get("VideoLossDetectionStatus")),
            "alarm_code": alarm.get("Status"),
        }
    if not full:
        return data
    days = read("Channels/Media/Record/EstimatedDays")
    cloud = read("Network/Cloud")
    ntp = read("System/TimeNTP").get("NTPServerInfo") or {}
    quotas = {
        row["ChannelID"]: row
        for row in read("Channels/Storage/Quota").get("Quotas") or []
        if isinstance(row, dict) and row.get("ChannelID") in ids
    }
    data.update(
        retention=days.get("EstimatedDays") if days.get("IsComplete") == 1 else None,
        cloud_enabled=flag(cloud.get("Enabled")),
        cloud_code=cloud.get("RegisterStatus"),
        cloud_error=cloud.get("ErrorCode"),
        ntp=flag(ntp.get("Enabled")),
        sync=flag(read("Channels/System/Time/Synchronization").get("Enabled")),
        storage_policy=read("Storage/StoreStrategy").get("StoreStrategy"),
        plans={},
    )
    for n in ids:
        try:
            plan = parse_schedule(
                read(f"Channels/{n}/Storage/Private/Schedule/Record/")
            )
        except (TypeError, ValueError, KeyError, AttributeError):
            plan = {}
        plan.update(
            quota=quotas.get(n, {}).get("RecordQuota"),
            picture_quota=quotas.get(n, {}).get("PictureQuota"),
        )
        data["plans"][n] = plan
    return data
