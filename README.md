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

### Storage

HDD status decodes the recorder's operating codes. Running means the recorder reports the disk in use. It does not certify drive health. The problem indicator covers no disk, unformatted, abnormal or unmounted states. Transitional states can be unknown. Capacity is aggregated across local disks, interpreting firmware units as MiB. The HDD status attributes show each slot. SMART attributes, surface tests, disk formatting and recording deletion are outside this integration.

### Change encoder settings

Under **Settings → Devices & services → Hiseeu NVR → Configure**, choose a channel. Edit either stream's codec, configured bitrate limit, frame rate or keyframe interval. Review the changes and tick **Apply**. The integration checks for stale settings before writing and reads the channel back afterward. If verification fails, check the recorder before retrying. There is no automatic rollback.

Editing a stream affects all viewers and can briefly interrupt recording. Save your previous values first. Resolution is read-only because some firmware advertises a different resolution from the active stream. Codec changes may require reloading ONVIF.

## Development

Use Python 3.14 in a virtual environment.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
```

Tests use synthetic settings and mocked requests. No recorder or real credentials are needed.
