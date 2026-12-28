# Recorded narration in Video Studio

The timeline offers a private Voice section for scenes with a narration line.
Upload a WAV, MP3, M4A or OGG file per scene, or one file for the complete script
in timeline order. Leave roughly two seconds between lines: the energy detector
requires exactly the expected number of segments (1.8 seconds of low-energy
audio separates lines). It does not transcribe or recognize words. A mismatch
rejects the entire upload rather than assigning guessed segments.

The server decodes the audio independently of its name, rejects video and invalid
containers, applies a high-pass filter and noise reduction, and normalizes mono
16 kHz PCM without changing its speed. Uploads are limited to 16 MiB and 180 s;
each line must fit a 20 s scene including transitions and narration padding.
The effective render duration grows automatically; the original storyboard is
unchanged, and switching back to generated narration restores its original timing.
Generated audio is used only for spoken lines without an enabled recording.

Only normalized audio is stored, in PostgreSQL under project, organization, and
creator. A project can hold up to 40 recordings, one per scene ID. The owner may
preview, replace, disable, re-enable, or explicitly delete them. A changed script
line detaches its saved recording; removed scenes leave recordings in the private
unused-recordings section until deleted. Deleting a library recording does not
rewrite existing video exports. Recording writes and render starts serialize on
the project row; a stale storyboard revision or active job rejects the write.

No hosted model or paid provider is necessary for this workflow. Uploaded audio
does not drive a mouth/viseme rig: synchronized face animation and phoneme-level
alignment remain separate work. The existing video-export storage constraints
still apply; audio library persistence is independent of the web container disk.

Tests: `tests/test_video_recordings.py`, `tests/test_video_factory_postgres.py`,
`tests/test_video_factory_units.py`, and the Video Studio frontend suite. The
real FFmpeg export test uses synthetic test signals and an original color plate,
not a recording of a real person or a generative video model.
