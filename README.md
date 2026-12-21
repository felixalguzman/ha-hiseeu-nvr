# Hiseeu NVR for Home Assistant

Monitor a wired Hiseeu Y-series recorder on your LAN. See whether each channel is connected, whether its main stream actually decodes, and how long playback takes to start. Keep Home Assistant’s ONVIF integration for live video and motion events.

Tested with the **YNVR-P-8-8MP** and Home Assistant Core 2026.12.2. Other recorders must support the same LAPI V1.0 endpoints, Digest authentication, and RTSP paths. Compatibility with other Hiseeu product lines is unverified. This is an independent community integration.

## Camera diagnostics and controls in 1.7.0

After upgrading, open **Settings → Devices & services → Hiseeu NVR**. Existing entries keep their channel IDs. No camera reconfiguration or direct route to the PoE network is required.

| Where | How to use it |
| --- | --- |
| Recorder | Press **Check camera firmware** to ask the NVR to check eligible online cameras in one request. **Weekly camera firmware checks** defaults to off. Turning it on allows the recorder to contact its vendor for version information. The first check runs on the next monitoring tick if due. Manual checks reset the weekly timer. HA never starts a firmware installation. |
| Camera | **Firmware update available** shows the most recent successful result with the check time and offered version when provided. An offer creates a persistent notification. Unknown covers missing, failed or expired checks. Off means the recorder offered no update. The camera firmware sensor includes bootloader and a shortened hardware fingerprint when reported. Blank fields are common. |
| Camera | **Image rotation** is the recorder's mode label and code. A change from the stored per-camera baseline produces a persistent notification at the next full poll, usually within five minutes. An unchanged setting cannot reveal a physical or firmware-induced reversal. [Observed rotation behavior](https://github.com/felixalguzman/hiseeu-nvr-research/blob/main/docs/hd985-forum-leads.md#centre-flip-equivalent-and-the-two-numbering-systems) |
| Camera | **Brightness**, **Contrast**, **Saturation** and **Sharpness** accept integer values 0–255 on the tested recorder family. Each edit affects the source image, including recordings. HA checks the accepted camera identity and current settings, preserves unrelated fields, and reads back the result. Verify live video after edits. A failed confirmation can mean the write succeeded. There is no automatic retry or rollback. |
| Camera | **PTZ calibration supported** only reports an explicit SupportRectify flag. Unknown means the recorder did not advertise a definitive value. This release never starts calibration or adjusts orientation. |
| Camera | Press **Test main stream** for a fresh decoded codec and resolution. Automatic tests reuse the existing rotating probe. **Main codec mismatch** compares the last decoded main stream with the NVR encoder setting. **Recording resolution mismatch** compares the NVR recording status with the configured main resolution. Two consecutive mismatches generate a persistent alert for recording resolution. This checks reported dimensions without downloading footage. |
| Recorder | **Run diagnostics** includes decoded video details and mismatches in the report. This local check never initiates a cloud firmware query. |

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
| PoE power | Budget, used and remaining watts on the recorder and measured watts per physical port on supported firmware |
| Each camera | Online status, raw PoE status, main and preview bitrate limits, main codec, resolution, frame rate and other encoder attributes |
| Stream checks | Last result, first frame latency, consecutive failures, check timestamp and an on-demand test button |

The integration polls the recorder once a minute and refreshes encoder details every fifth poll. Reload it after adding a camera. Previously discovered channels remain visible if they disconnect.

A rotating check opens **one main stream per minute** over RTSP/TCP. With six cameras each gets checked roughly every six minutes. It requires two decoded frames with advancing timestamps, discards the images, and stores only measurements. A passing check cannot guarantee continuous playback or recording integrity. Testing uses an extra stream connection briefly. Disable automatic checks under **Configure** if connection slots are scarce.

Two consecutive failed polls or video checks create a Home Assistant persistent notification. A successful check clears the corresponding alert. These are in-app alerts. For phone alerts, create an automation using the relevant stream or HDD problem entity. History follows your Home Assistant Recorder settings.

### Camera controls and detection diagnostics (1.6)

Installation reads the recorder without moving cameras, enabling tracking or changing alarm rules. Optional controls depend on firmware and account permissions. Allow about five minutes for external setting changes to appear.

| Entity | How to use it |
| --- | --- |
| Automatic tracking | Turning this on can move the camera. The integration preserves schedules, alarm actions and the current timeout. If the timeout is zero, enabling tracking requests 30 seconds within the advertised range. HA reads the switch back after each change. |
| Recall preset N | Moves the camera to a saved position. Create presets in the recorder first. The integration checks the saved number and name before sending a single recall command. A successful request cannot prove the motor reached its target. |
| Detection configuration | Shows Local, NVR configured, Check NVR rules or an unknown state. Inspect attributes for line and intrusion rules, person and vehicle targets, sensitivity, saved presets, image settings, lamp configuration and alarm capabilities. A lamp setting describes configuration only. |
| Camera identity changed | Compares each online camera with the original channel assignment every minute. A known move may show a previous channel. Offline or unidentified cameras have unknown identity status. |
| Alarm suppression enabled | Reads the recorder-wide V1.1 ShieldLinkage enable flag and raw mode. Schedules and channel exclusions can affect actual delivery. Unsupported firmware reports unknown. |

**After a cable move or camera replacement**, check the live view and the channel's name, HomeKit pairing and detection source. A mismatch pauses person events and blocks tracking and preset recall. Use **Accept camera identity** on that channel once you confirm the assignment. Repeat for each affected channel. Acceptance updates a local baseline only. The integration stores fingerprints derived from the recorder address and camera MAC in HA options. Changing the recorder address can require accepting the cameras again. Keep backups private.

**To verify person detection**, walk through the configured area and check the Person detected event timestamp. The configuration sensor checks the selected detection source and top-level rule and person target flags. It cannot establish that a schedule is active or a live event arrived. Individual zone flags are shown separately because some firmware reports zero even when the recorder generates person tags. Check the diagnostic report for detector availability.

For device-specific evidence see the [Guard Live research notes](https://github.com/felixalguzman/hiseeu-nvr-research/blob/main/docs/guard-live-android.md). Tracking changes and preset recall were tested with simulated writes. Live validation used read-only queries.

### Run diagnostics and Extended Transmission (1.5)

On the recorder device, press **Run diagnostics** once. Allow about a minute, longer for slow streams. Open **Diagnostic report** for per-channel attributes or read the persistent notification. The report stays in memory until the next run or reload. The check refreshes recorder health, sequentially tests decoding two advancing main-stream frames on each online channel, samples supported PoE meters roughly once per second for 65 seconds, and counts seconds missing from the five-minute recording index ending 20 seconds before the checks. It reports the detection source and HA event entity availability. Verify detection with a walk test. Offline ports can be empty. Check schedules and playback before treating an index gap as missing footage. No packet capture is started.

On supported plug-and-play channel devices **Extended transmission** controls that physical PoE port. This setting follows the port across cable swaps. It can interrupt recording. Confirm the source and channel first, then change one port and verify that live video and indexed recording both return. Each write reads current BasicInfo, changes only LongHaulEnabled, and verifies the value. Other firmware layouts are rejected. Unsupported ports may have no switch. External changes are checked about every five minutes. The setting does not report link speed or voltage. [Test results and limitations](https://github.com/felixalguzman/hiseeu-nvr-research/blob/main/docs/extended-transmission.md)

### PoE power (1.4)

On the YNVR-P-8-8MP, the integration reads **Network Port Status** every 20 seconds using the configured local account. The recorder’s authenticated web command 187 reports milliwatts. HA stores power in watts with the measurement state class. This optional query is separate from the slower channel status poll. Failed reads show unavailable, with a five-minute retry delay after a failed connection attempt.

Readings follow physical sockets. Ports with known channels appear on their channel devices. Unassigned ports appear on the recorder. After moving a cable, verify channel names before interpreting the graph. Once a port has drawn power during this session, two successive zero-watt samples raise a persistent notification. A positive reading clears it. Empty ports that have never drawn power stay quiet.

Add port power, recording bitrate and recording status to an HA History graph to compare outages. A sample can miss brief dips. The NVR reports power at the recorder. Voltage at the camera requires a loaded PoE measurement at the far end. [Field measurements and limits](https://github.com/felixalguzman/hiseeu-nvr-research/blob/main/docs/cabling.md#reading-poe-power-on-the-recorder)

### Recording and alarms (1.1)

Each channel reports recording state, recording bitrate, frame rate, recording problem, schedule, audio recording setting, quota and alarm status. The schedule attributes preserve the day numbers and active periods returned by the recorder. The integration only classifies a schedule as continuous when all seven regular days cover the entire day in normal recording mode. It does not change schedules.

Two consecutive polls showing a stopped continuous recording or an active recording with zero bitrate trigger a persistent notification. A positive active bitrate clears it. A stopped custom schedule shows an unknown problem state because the recorder may be intentionally idle. These samples do not verify that playback is intact.

Motion, tamper and video-loss flags indicate **detector settings**. Use ONVIF for live events. Alarm, cloud registration and storage policy codes are raw firmware values. Cloud account details and pairing codes are excluded. Other recorder entities include estimated retention, clock sync, NTP and cloud enablement. Support varies by firmware. Missing optional data appears as unknown.

### Person detection (1.3)

Each channel has a **Person detected** event entity. Select it in an HA automation and use the event trigger for `person_detected`. The state is the time HA received the event. A new detection updates that timestamp. Avoid triggering on an entity becoming available after startup. No phone notifications are enabled automatically.

By default, HA queries one channel every two seconds for the recorder’s **pedestrian** tags. A six-channel sweep takes at least 12 seconds. The recorder can take additional time to publish a tag. Generic motion, intrusion, and line-crossing flags alone never trigger a person event. The integration checks three minutes of recent history, skips old entries at startup, and deduplicates intervals. Network outages or long indexing delays can result in missed events. An empty index cannot distinguish an inactive detection rule from a quiet camera. Enable pedestrian analytics on the NVR first.

For channels without usable tags, choose **Configure → Local person detection** and select those channels. This reloads the integration. The first use installs the optional ncnn runtime and downloads the [NanoDet-M weights](https://github.com/nihui/ncnn-assets/tree/master/models) with SHA-256 verification. The files are cached under the HA configuration directory. This requires a compatible ncnn wheel and enough CPU, memory, and NVR stream slots. Each selected camera uses one extra RTSP preview connection. Local processing samples about once per second. It requires two scores of at least 0.50 within 2.5 seconds and rearms after 15 seconds without a positive sample. Frames stay on the LAN. Small, distant or briefly visible people may be missed. A model can misclassify objects. Deselect a channel to revert to the recorder index.

**Media → Hiseeu recordings → channel → day → People** links to footage around each detection. Native playback uses the NVR target index. For local detection, HA Recorder must retain the event entity’s history and the NVR must still have the video. Local events do not write tags to the NVR. The detection source is available in the entity’s `detection_source` attribute.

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
