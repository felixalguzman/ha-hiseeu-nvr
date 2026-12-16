from unittest.mock import Mock, patch

import pytest

from custom_components.hiseeu_nvr.api import RecorderError
from custom_components.hiseeu_nvr.archive import clip_args, gap, spans


def test_index():
    client = Mock()
    client.request.return_value = {
        "Nums": 3,
        "RecordInfos": [
            {"Begin": 0, "End": 40, "RecordType": 128},
            {"Begin": 40, "End": 100, "RecordType": 640},
            {"Begin": 95, "End": 150, "RecordType": 1664},
        ],
    }
    assert spans(client, 8, 5, 140) == [(5, 140)]
    assert spans(client, 8, 5, 140, 512) == [(40, 140)]
    assert spans(client, 8, 5, 140, 1024) == [(95, 140)]
    assert spans(client, 8, 5, 140, 4) == []
    client.request.return_value = {}
    with pytest.raises(RecorderError):
        spans(client, 8, 5, 140)


def test_gap():
    assert gap([], 0, 300)
    assert gap([(0, 100), (180, 300)], 0, 300)
    assert gap([(0, 219)], 0, 300)
    assert not gap([(0, 95), (97, 298)], 0, 300)


@pytest.mark.parametrize("url", ["1/2/0", "1/-1/100", "1/10/450", "1/1/2/3", "../2/3"])
def test_clip_bounds(url):
    with pytest.raises(ValueError):
        clip_args(url)


def test_audit_unknown_and_missing(monkeypatch):
    from custom_components.hiseeu_nvr import archive

    monkeypatch.setattr(archive, "time", lambda: 1000)
    c = Mock()
    c.request.side_effect = [
        {"Nums": 1, "RecordInfos": [{"Begin": 680, "End": 978}]},
        {"Nums": 0},
        RecorderError(),
    ]
    assert archive.audit(c, [1, 2, 3]) == {1: False, 2: True, 3: None}


def test_media():
    import asyncio
    from types import SimpleNamespace as NS

    from custom_components.hiseeu_nvr import media_source as media

    entry = NS(
        domain=media.DOMAIN,
        state=media.ConfigEntryState.LOADED,
        runtime_data=NS(ids=[8]),
    )
    hass = NS(config_entries=NS(async_get_entry=lambda i: entry))
    src = media.Archive(hass)

    async def run():
        item = NS(identifier="entry/8/100/140")
        with pytest.raises(media.Unresolvable):
            await src.async_resolve_media(item)
        with patch.object(media, "allowed", return_value=True):
            result = await src.async_resolve_media(item)
            assert result.url == "/api/hiseeu_nvr/playback/entry/8/100/140.mp4"
            item.identifier = "entry/7/100/140"
            with pytest.raises(media.Unresolvable):
                await src.async_resolve_media(item)

    asyncio.run(run())


def test_playback(monkeypatch):
    import io
    from fractions import Fraction
    from unittest.mock import MagicMock

    import av

    from custom_components.hiseeu_nvr import playback

    client = Mock()
    src = MagicMock()
    src.streams.video[0].average_rate = Fraction(15, 1)
    frames = []
    for i in range(16):
        frame = av.VideoFrame(640, 360, "yuv420p")
        frame.pts = i
        frame.time_base = Fraction(1, 15)
        frames.append(frame)
    src.decode.return_value = iter(frames)
    original = av.open

    def fake(url, *args, **kwargs):
        if url == client.replay_url.return_value:
            return MagicMock(__enter__=Mock(return_value=src))
        return original(url, *args, **kwargs)

    monkeypatch.setattr(av, "open", fake)
    buf = io.BytesIO()
    assert playback.transcode(client, 1, 100, 101, buf.write)
    buf.seek(0)
    with original(buf) as result:
        assert result.streams.video[0].name == "h264"
        assert len(list(result.decode(video=0))) == 15
