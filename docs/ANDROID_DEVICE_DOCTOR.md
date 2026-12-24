# Android Device Doctor (local diagnostic pilot)

Open **Devices → Android Device Doctor** in Flow. It is a diagnostic/import
workspace, not a registered device, authenticated remote agent, or live monitor.
Existing desktop control sessions and their five-device limit are unchanged.

## Preventive review / finite monitoring

The scanner also supports a deliberately bounded local session:

    python device-doctor.py --samples 3 --interval 15 --output phone-monitor.json

Use 2–10 samples and 10–60 seconds **after each completed scan**; each scan
also takes time. A single scan (default) retains the existing v1 JSON schema.
Monitoring creates `flow.android.monitor.v1` containing ordered v1 snapshots
from the same USB device and filesystem capacity. Package names and per-app
sizes are removed from monitor samples; the cache inconsistency flag is
retained. If the device, capacity, clock ordering or a core read fails, the
session aborts rather than publishing mixed results. Ctrl+C cancels collection.
No continuous service, automatic upload or phone-side installation is created.
Choose a fresh output filename; existing reports are not overwritten.

Import the monitor file as Current. Flow shows the latest snapshot, compares
first to last (or to the explicitly selected, comparable older snapshot), and
offers the captured readings as a compact table. Both single and multiple
snapshots are reviewed by deterministic advisory thresholds:

- storage >=80% (review), >=90% (prioritize); available RAM <=15%;
- recent sampled CPU >=80%, distinguished from two consecutive high readings;
- nonzero Android thermal status; battery temperature >=40°C as a review
  threshold; charge <=15% (not battery wear);
- inconsistent cached app-size accounting, and any missing readings.

These are configurable-in-code screening thresholds, not OEM operating limits,
continuous observations, battery-health estimates, or proof of successful repair.
The cache's *actual age* cannot be inferred even when accounting is consistent.
RAM comparison requires identical RAM capacity; missing readings stay unknown.
CPU/charge deltas use percentage points. A difference does not establish cause.
The AI handoff remains optional and editable; it includes only numeric
measurements and capture times for the selected history (at most ten samples),
never model, device key, package names or raw logs. No repair is executed.

## Scan a phone on Windows

1. Connect your own Android phone by USB, unlock it, authorize USB debugging
   for the trusted local PC, and verify ADB and Python are installed.
2. Download the Python scanner from the Devices page. Review its source.
3. In PowerShell, change to the download directory and run:

       python device-doctor.py --output flow-device-report.json

   Connect exactly one authorized USB handset for a scan (the tool uses
   `adb -d` to resolve the device). Use a different output filename for each
   scan; existing reports are not overwritten.
4. Select the new report as Current. For a before/after comparison, select an
   older JSON report from the same handset (matching pseudonymous device key,
   storage capacity and ordered timestamps).
5. Review the findings, verify cloud copies/backups before deleting any data,
   and then scan again. Disable USB debugging when finished.

## Measurement and security boundaries

- Fixed local ADB queries: device model, Android version, `df -k /data`,
  memory, battery, sampled CPU, thermal status and cached Android diskstats.
  No arbitrary commands, deletion, app clearing, root, networking, logcat,
  messages or file-content collection. Android's diskstats service may perform
  its own small diagnostic write, but this tool does not change user data.
- Disk blocks converted to bytes (1024 bytes per block); UI displays GiB.
  Application data is explicitly a cached estimate. If the sum of cached app
  data exceeds actual used bytes it is flagged as inconsistent. Do not add
  cache sizes again or interpret the app-size snapshot as current.
- Missing optional readings remain null and listed as unavailable; a failed
  core storage measurement aborts the scan. CPU percentage describes Android's
  recent sampled window, not load average. Battery percentage is charge, not
  battery health or remaining lifetime.
- Scanner binds each operation to the selected device, rechecks identity,
  uses bounded command timeouts and exports only a hashed device identifier,
  model/version, numeric readings, package names/sizes and capture timestamp.
  Treat the report as private (package names may reveal installed apps).
- No report is sent to Flow's API, persisted in browser storage, or associated
  with a cloud account by default. Reports are explicitly selected, held in component
  state, and can be cleared; the scanner's local file remains on the PC. The optional
  **Prepare AI report analysis** button creates an editable draft of numeric metrics
  and capture time only, excluding model, device key and package names. A user must
  choose Send in My AI Assistant to transmit that draft; normal AI access/quota rules apply.
  A report is user-provided evidence, not cryptographic proof of a live device.
- No backend schema/permission changes. This pilot doesn't enroll or control
  Android, automate cleanup, provide continuous/background monitoring or change the
  existing agent protocol. Test on a physical phone before claiming that
  scanner compatibility has been verified on that device.

## Regression evidence

The regression fixtures reconstruct the supplied filesystem free/total block
counts (5,577,212 → 117,572,000, total 233,918,464), yielding 98% → 50%
used, and reproduce a delayed application estimate of 173.011 GB. They contain
no actual phone serial, personal files, or complete app inventory. The byte
delta is calculated, not hardcoded in the UI.

    python -m pytest tests/test_android_device_doctor.py
    python -m unittest discover -s tests -p test_phone_monitor.py
    npm test -- doctorReport phoneHealth DeviceDoctor.monitor

