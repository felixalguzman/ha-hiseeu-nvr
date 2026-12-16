import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.hiseeu_nvr.api import RecorderError
from custom_components.hiseeu_nvr.event import Person
from custom_components.hiseeu_nvr.people import Cursor, pedestrians, person_clips


def test_target_query():
    c = Mock()
    c.request.return_value = {"Nums": 2, "RecordInfos": [{"Begin": 99, "End": 120}] * 2}
    assert pedestrians(c, 4, 100, 160) == [(99, 120)]
    c.request.assert_called_once_with(
        "Channels/4/Media/Private/Record/Target?Begin=100&End=160&Types=8"
    )
    assert person_clips(c, 4, 100, 160) == [(100, 135)]
    c.request.return_value = {"Nums": 0}
    assert pedestrians(c, 4, 100, 160) == []
    c.request.return_value = {
        "Nums": 2,
        "RecordInfos": [{"Begin": 120, "End": 110}, {"Begin": 130, "End": 140}],
    }
    assert pedestrians(c, 4, 100, 160) == [(130, 140)]
    for data in [
        {},
        {"Nums": 1},
        {"Nums": 1, "RecordInfos": [{"Begin": 40, "End": None}]},
    ]:
        c.request.return_value = data
        with pytest.raises(RecorderError):
            pedestrians(c, 4, 100, 160)


def test_cursor():
    cursor = Cursor(500)
    assert cursor.update([(480, 499), (500, 515)], 520) == [(500, 515)]
    assert cursor.update([(500, 522), (491, 504)], 525) == [(491, 504)]
    assert cursor.update([(500, 522)], 526) == []
    assert cursor.update([(500, 522)], 900) == []


def test_person_events():
    async def run():
        r = SimpleNamespace(
            info={"uid": "test"},
            config_entry=SimpleNamespace(options={}),
            data={
                "channels": {n: {"online": True} for n in (1, 2, 4, 6, 7, 8)},
                "firmware": {},
            },
            lock=asyncio.Lock(),
            client=Mock(),
            _shutdown_requested=False,
            channel_label=lambda n: f"Device {n}",
            last_update_success=True,
        )
        for n in r.data["channels"]:
            entity = Person(r, n)
            entity.hass = SimpleNamespace(
                async_add_executor_job=AsyncMock(return_value=[(950, 970), (980, 995)])
            )
            entity.cursor = Cursor(975)
            with (
                patch.object(entity, "async_write_ha_state") as write,
                patch("custom_components.hiseeu_nvr.event.time", return_value=1000),
            ):
                await entity.refresh()
                assert entity.available
                assert entity.state_attributes["event_type"] == "person_detected"
                assert entity.state_attributes["channel"] == n
                assert write.call_count == 2
                await entity.refresh()
                assert write.call_count == 2
                entity.hass.async_add_executor_job.side_effect = RecorderError()
                await entity.refresh()
                assert not entity.available

    asyncio.run(run())


def test_local_person_gate():
    from custom_components.hiseeu_nvr.local_people import Gate

    g = Gate()
    assert not g.accept(0.6, 1)
    assert not g.accept(0.1, 2)
    assert not g.accept(0.8, 6)
    assert g.accept(0.5, 7)
    assert not g.accept(0.7, 8)
    assert not g.accept(0.8, 25)
    assert g.accept(0.9, 26)


def test_local_gate_ignores_empty_scene_and_detects_pedestrians():
    from custom_components.hiseeu_nvr.local_people import Gate

    for scores, expected in [
        ([0.31, 0.415, 0.404, 0.419, 0.4], 0),
        ([0.658, 0.705, 0.691, 0.598, 0.538], 1),
        ([0.744, 0.732, 0.704, 0.728, 0.624], 1),
    ]:
        gate = Gate()
        assert sum(gate.accept(score, i) for i, score in enumerate(scores)) == expected
