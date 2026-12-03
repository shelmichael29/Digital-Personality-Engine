# Recording packages

A package directory contains `recording.json`, one transcript file, and at most one audio file under `audio/`. Make paths relative to the package directory. The manifest requires the keys shown below with the exceptions described after the example. Replace the example SHA-256 with the audio file's actual hash.

```json
{
  "package_version": 1,
  "recording_key": "R0001",
  "subject_id": "FAM-T001",
  "captured_by": "wearable",
  "device": {"model": "Fixture device", "app": "Fixture app", "boot_id": "fixture-boot"},
  "capture_start_utc": "2025-02-03T12:00:00Z",
  "utc_uncertainty_ms": 100,
  "clock_source": "device_rtc_synced",
  "language": "en",
  "audio": [
    {
      "path": "audio/sample.wav",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "format": "wav_pcm16",
      "sample_rate": 8000,
      "channels": 1,
      "offset_ms": 0,
      "duration_ms": 4000,
      "regions": [
        {"start_ms": 0, "end_ms": 4000, "boot_id": null, "mono_start_sample": 12000, "mono_clock_hz": 8000}
      ]
    }
  ],
  "transcript": {"path": "transcript.txt", "format": "bracket", "method": "human"},
  "participants": [{"label": "FINCH", "person_key": "FINCH", "role": "subject"}],
  "audience": {"groups": ["family"], "viewers": []},
  "notes": "Fictional recording fixture"
}
```

Package keys are closed. `notes` is optional. `recording_key` is unique within a subject and follows `[A-Z][A-Z0-9-]{2,47}`. Capture origin is `phone`, `wearable`, or `other`. Clock source is `phone_network`, `device_rtc_synced`, `device_rtc_unsynced`, `manual`, or `unknown`. Capture time can be null. A UTC capture time requires nonnegative uncertainty in milliseconds. Device and region boot IDs and monotonic sample positions can be null. A region with a sample position needs a clock rate and a boot ID, defaulting to the device boot ID.

Audio entries accept PCM16 WAV, M4A, MP3, FLAC, Ogg, and Opus. WAV validation checks sample rate, channels, bit depth, and duration within 50 ms. WAV is playable through the CLI. Other formats preserve hashes and media offsets. The example contains the single supported audio entry. Use an empty audio list for transcript-only packages. A transcript may include its SHA-256. If the method is `asr`, provide `engine` with `name` and `version`. Other methods are `human`, `publisher`, and `unknown`. Keep consent evidence in separate files and register a grant with `dpe consent grant --evidence`.

Participants use uppercase labels. Roles are `subject`, `interviewer`, `participant`, and `unknown`. The subject participant must link to the subject's designated person. Unknown labels have the form `UNKNOWN_1` and a null key. A blank audience is owner-only. Add audience using explicit viewer keys or groups with `dpe recording audience KEY --subject ID --viewer OWNER --groups family --viewers GUEST`.

## Transcripts, quarantine, and timing

- `bracket` uses lines such as `[00:00:00] FINCH: The fictional model compass rotated.` A bracket turn ends at the next timestamp. The final timed turn ends at the audio duration.
- `webvtt` accepts voice tags or a leading label. Consecutive cues by the same speaker merge. NOTE and STYLE blocks are skipped and cue settings are ignored.
- `srt` accepts a leading label and carries the previous cue's speaker forward when the label is omitted. Consecutive cues by the same speaker merge.
- `dpe_json` accepts `{"segments":[{"start_ms":0,"end_ms":1000,"speaker":"FINCH","text":"The fictional dial turned.","confidence":0.91,"words":[{"w":"The","start_ms":0},{"w":"fictional"}]}]}`. Confidence is the minimum of merged input confidences. Word start and end times are optional. A human `dpe_json` segment can carry a nonempty `clean_text` string and an `unscorable` boolean. In `clean_text`, remove repeats and immediately corrected restarts. Leave ambiguous fragments in place. After WER normalization the remaining tokens must occur in order in the verbatim `text`. Set `unscorable: true` for buried speech that cannot be adjudicated by ear. It still counts for diarization. Import uses the original `text` and ignores both scoring annotations.

Every turn in a package with audio needs timing. Stored segment offsets add the audio asset offset to transcript timings. Regions must be nonoverlapping and inside the file. Regions within a boot must have increasing sample positions and a sample gap consistent with the audio timeline, using a minimum 50 ms tolerance. A new boot can restart sample counts. Device clock data is retained in media provenance, export, and backups.

`?` labels, confidence below the import threshold (default 0.6), crosstalk, overlap, inaudibility, and cross-speaker intersections longer than 250 ms are quarantined. Use `dpe quarantine list --subject ID --viewer VIEWER --show-text` to review authorized segments. Resolve with `--confirm`, `--speaker LABEL`, or `--discard`, recording the reviewer with `--by`. Unresolved and discarded turns are excluded from subject evidence.

## Clips, deletion and restore

Use `dpe ask --json` with a viewer to get a segment ref and media offsets. Use `dpe source clip REF --viewer VIEWER --out FILE.wav --pad-ms 500`. The pad clamps to the file. Non-WAV media returns a stored filename and offsets. Use `--include-media` to copy visible, present media into a personal export. Keep exported files and clips in ignored or private paths.

Deletion and restored backups follow the same ledger. For the steps and recovery procedure, see [Vaults](vaults.md).

## Synthetic family walkthrough

From a clean clone with the development extras installed, run the fixture operator below. It prints each CLI command and its result. It generates a deterministic PCM tone and fictional recordings at run time, creates people and permissions, imports five packages, reviews quarantine, exercises two viewers, writes a clip and an export, and verifies backup replay and interrupted deletion repair.

```sh
python tests/fixtures/family/walkthrough.py --root build/m5-family-demo
```

Use a fresh ignored directory for each run. The walkthrough runs offline with `mock` and uses a second database for restore. Its deliberately refused admin command and interrupted deletion are part of the transcript.

## Package v2 and audio-only packages

Version 1 retains the single-file rule and stores transcript time plus the asset offset. Version 2 places transcript and segment times directly on the recording timeline. An asset's offset is the timeline position where its file starts. Clips subtract this offset to find the frame inside the file.

Version 2 requires at least one audio asset. Intervals `[offset_ms, offset_ms + duration_ms)` may have gaps and must not overlap. Every transcript turn must fit wholly within exactly one interval. An optional zero-based `asset` key on a dpe_json segment must agree with that interval. Gaps, boundary crossings and mismatches are refused. Asset regions retain their file-relative clock metadata.

Set `transcript` to null for an audio-only package. Validation reports `needs_transcription`; import requests transcription first. Transcription writes a staged v2 package, including for v1 inputs, preserving their effective timeline by adding the original file offset. Staged v2 manifests retain `declared_participants` alongside initially unknown engine participants. See [Transcription](transcription.md) for mapping and import.

A v2 transcript can contain `{"segments":[{"start_ms":6100,"end_ms":7100,"speaker":"FINCH","text":"The fictional bell rang.","asset":1,"words":[{"w":"The","start_ms":6100,"end_ms":6200,"p":0.9,"speaker":"FINCH"}]}]}`. Null word times and probabilities are accepted and preserved.
