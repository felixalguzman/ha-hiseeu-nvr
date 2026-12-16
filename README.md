# Hiseeu NVR for Home Assistant

Monitor a wired Hiseeu Y-series recorder on your LAN. See whether each channel is connected, whether its main stream actually decodes, and how long playback takes to start. Keep Home Assistant’s ONVIF integration for live video and motion events.

Tested with the **YNVR-P-8-8MP** and Home Assistant Core 2026.12.2. Other recorders must support the same LAPI V1.0 endpoints, Digest authentication, and RTSP paths. Compatibility with other Hiseeu product lines is unverified. This is an independent community integration.

## Install

### HACS custom repository

1. In HACS, open the three-dot menu and select **Custom repositories**.
2. Enter `https://github.com/felixalguzman/ha-hiseeu-nvr` and choose **Integration**.
3. Download **Hiseeu NVR**, then restart Home Assistant.

### Manual installation

Download the [latest release](https://github.com/felixalguzman/ha-hiseeu-nvr/releases/latest). Extract the archive so that `/config/custom_components/hiseeu_nvr/manifest.json` exists. Restart Home Assistant. When upgrading, replace only this integration's folder.

## Connect a recorder

Go to **Settings → Devices & services → Add integration → Hiseeu NVR**. Enter the recorder's local IPv4 address and credentials. A DHCP reservation helps keep the address stable. Use a dedicated recorder account with the minimum permissions supported by your firmware. Reconfigure the entry to change its address or credentials.

Home Assistant must reach the recorder on HTTP port 80 and RTSP port 554. These connections are unencrypted. Use a trusted LAN and keep both ports private. Credentials are saved in Home Assistant's config entry and may be present in backups. Never post config entries, stream URLs or unredacted diagnostic logs in issues.

## What you get

| Device | Entities and behavior |
| --- | --- |
| Recorder | Reachability, connected channel count, clock offset in seconds, time zone, HDD count, operating state, problem indicator, capacity, used and available space |
| Each camera | Online status, raw PoE status, main and preview bitrate limits, main codec, resolution, frame rate and other encoder attributes |
| Stream checks | Last result, first frame latency, consecutive failures, check timestamp and an on-demand test button |

The integration polls the recorder once a minute and refreshes encoder details every fifth poll. Reload it after adding a camera. Previously discovered channels remain visible if they disconnect.

A rotating check opens **one main stream per minute** over RTSP/TCP. With six cameras each gets checked roughly every six minutes. It requires two decoded frames with advancing timestamps, discards the images, and stores only measurements. A passing check cannot guarantee continuous playback or recording integrity. Testing uses an extra stream connection briefly. Disable automatic checks under **Configure** if connection slots are scarce.

Two consecutive failed polls or video checks create a Home Assistant persistent notification. A successful check clears the corresponding alert. These are in-app alerts. For phone alerts, create an automation using the relevant stream or HDD problem entity. History follows your Home Assistant Recorder settings.

### Recording and alarms (1.1)

Each channel reports recording state, recording bitrate, frame rate, recording problem, schedule, audio recording setting, quota and alarm status. The schedule attributes preserve the day numbers and active periods returned by the recorder. The integration only classifies a schedule as continuous when all seven regular days cover the entire day in normal recording mode. It does not change schedules.

Two consecutive polls showing a stopped continuous recording or an active recording with zero bitrate trigger a persistent notification. A positive active bitrate clears it. A stopped custom schedule shows an unknown problem state because the recorder may be intentionally idle. These samples do not verify that playback is intact.

Motion, tamper and video-loss flags indicate **detector settings**. Use ONVIF for live events. Alarm, cloud registration and storage policy codes are raw firmware values. Cloud account details and pairing codes are excluded. Other recorder entities include estimated retention, clock sync, NTP and cloud enablement. Support varies by firmware. Missing optional data appears as unknown.

### Recording gaps and playback (1.2)

Rename a channel device in Home Assistant to use its custom name in the Media Browser, new alerts, and encoder settings. This does not write to the camera or change the on-screen label.

For continuous schedules, **Recording gap** checks the NVR file index every two minutes. The five-minute window ends 20 seconds behind real time to allow indexing. A gap of at least one minute sets the problem sensor. Two consecutive failed coverage checks create a persistent HA notification. A clean window clears it. Unknown means the check could not establish coverage. An index entry does not guarantee every frame is decodable.

As an administrator, open **Media → Hiseeu recordings → channel → date → filter → hour → clip**. The browser offers the last 90 calendar days in HA local time. Actual retention depends on the NVR. Event filters select the recorder’s own tags. A filter can be empty even when detection is enabled. Line crossing and intrusion tags have been observed on the tested firmware.

HA converts one clip per recorder at a time to a silent 720p H.264 video for browser playback. Clips stream in real time for up to a minute without seeking. The archive remains on the recorder. This requires recording search and RTSP playback access, local PyAV with libx264, and CPU capacity during playback. HA signs the playback URL. Keep it private until expiration.

### Storage

HDD status decodes the recorder's operating codes. Running means the recorder reports the disk in use. It does not certify drive health. The problem indicator covers no disk, unformatted, abnormal or unmounted states. Transitional states can be unknown. Capacity is aggregated across local disks, interpreting firmware units as MiB. The HDD status attributes show each slot. SMART attributes, surface tests, disk formatting and recording deletion are outside this integration.

### Change encoder settings

Under **Settings → Devices & services → Hiseeu NVR → Configure**, choose a channel. Edit either stream's codec, configured bitrate limit, frame rate or keyframe interval. Review the changes and tick **Apply**. The integration checks for stale settings before writing and reads the channel back afterward. If verification fails, check the recorder before retrying. There is no automatic rollback.

Use matching codecs on the two streams. Some firmware applies the preview codec to both streams and reports stale settings. Check actual playback after a change. Editing a stream affects all viewers and can briefly interrupt recording. Save your previous values first. Resolution is read-only because some firmware advertises a different resolution from the active stream. Codec changes may require reloading ONVIF.

## Development

Use Python 3.14 in a virtual environment.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
```

Tests use synthetic settings and mocked requests. No recorder or real credentials are needed.
