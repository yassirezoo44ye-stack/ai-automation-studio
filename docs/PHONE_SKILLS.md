# Flow Phone Skills — Android pilot

Two independent Flow paths, plus optional internet-sharing setup:

## Agent on the phone (installable web app)

1. Open Flow on Android Chrome over HTTPS and sign in.
2. Open Chrome's menu and choose **Install app** or **Add to Home screen**, if
   offered by the browser. Flow already has a PWA manifest and service worker.
   Flow provides a **Phone Skills** app-icon shortcut. Existing installed
   web apps may not show the new shortcut until their manifest refreshes.
3. Open **Devices → Phone Skills**. Select a skill (storage plan, battery review,
   backup checklist, permission review, daily planning or network diagnosis),
   optionally add notes, and choose **Prepare request**. It navigates to the current authenticated
   Flow assistant with an editable draft. Choose **Send** there to actually
   invoke AI. No skill executes a phone-side action automatically.
4. After importing an Android Device Doctor report, choose **Prepare AI report
   analysis** to draft numeric measurements only. Raw logs, app package names,
   model, Android version and device identifiers stay out of this draft. Review
   it before sending; normal Flow AI conversation/quota rules then apply.

This is an installable web application (PWA), **not** a native Android APK,
background service, local LLM, or remote-control agent. AI requires internet,
an active account, and a working model provider. No Android OS permissions
are added or requested. Browser installation and actual handset behavior need
validation on the physical device.

## Skills on the PC using USB

Download `phone-skills.py` from **Devices → Phone Skills** on the trusted PC.
Python 3.9+ and authorized Android platform-tools (ADB) must be present.
One USB handset at a time. Run from the folder containing the script:

    python phone-skills.py list
    python phone-skills.py inventory
    python phone-skills.py settings storage
    python phone-skills.py settings battery
    python phone-skills.py settings apps
    python phone-skills.py settings wifi
    python phone-skills.py settings data
    python phone-skills.py network
    python phone-skills.py backup --source Download/example.pdf --output example-backup.pdf

Inventory lists third-party package IDs only in the local console. The network
skill queries Android's system default network locally via a fixed ADB command.
It emits only a capture time, known transport enums and validation/captive portal/
metered flags. It does not export raw dumps, SSID, IP, MAC, network ID, SIM details
or package names. Android validation is a sampled OS signal, not proof that Flow
or any particular app can reach the internet; VPNs and per-app routing can differ.
Unrecognized or ambiguous OEM dumpsys formats leave fields null. A lack of a
system default is distinct from unknown and does not establish per-app offline status.
Opening
settings requires a local interactive YES and Android's acknowledgement;
the tool does not change values. Confirm the page visually on the phone.

Backup copies **one user-selected file** from a shared media/document/download
folder (not private application data). Use a simple ASCII filename and relative
path, no traversal or shell character. The destination must be a fresh
filename inside an existing local directory on a hard-link-capable filesystem
such as NTFS. Max supported file size: 2 GiB. The scanner verifies that the
device is unchanged, checks free PC disk space, confirms the exact source and
destination, computes the source SHA-256 before and after transfer, compares
byte length and local SHA-256, then atomically publishes a verified copy
without replacing any existing file. Errors or cancellation leave no published
copy. No recovery or restore is claimed; keep originals and verify backup
readability before any later cleanup. ADB is not exposed on the internet.
Do not run the backup against another person's phone.

No server-side data, permission, agent protocol or five-device control changes.
Cloud Flow cannot reach the local USB port. The user must run the script locally.
Disable USB debugging when no longer needed.

## Internet connectivity without USB control

Open the Phone Skills **Internet connection** section on the phone itself and
choose **Check connection to Flow**. This sends one credential-free HTTPS GET
to a fixed same-origin static verification marker with a unique query and
8-second timeout. The service worker deliberately bypasses its offline cache
for this asset. A correct marker proves the frontend response for this browser,
not backend or model-provider health; a failed check is unverified, not
necessarily offline. The existing signed-in AI assistant works over normal
internet access without a USB cable. No remote control, native APK, device
enrollment, public ADB port, or background execution is created.

### Share Windows internet with Android

Prefer Windows 11 **Settings → Network & internet → Mobile hotspot**:
select the active PC internet connection, share over Wi-Fi, enable the hotspot,
and connect the phone with its displayed password. See
[Microsoft's official guide](https://support.microsoft.com/en-us/windows/experience/connectivity-networking/use-your-windows-device-as-a-mobile-hotspot).

For a USB-only trial, [Genymobile Gnirehtet v2.5.1](https://github.com/Genymobile/gnirehtet/releases/tag/v2.5.1)
is an independent, open-source reverse-tethering tool. It installs its own
Android VPN client and forwards IPv4 traffic through the local PC. It is **not
actively maintained** and Android 15 compatibility is unverified (there are
reported failures), so prefer the hotspot for ongoing use and sensitive traffic.
Use the official Windows x64 Rust archive only, compare its SHA-256 against
the official project's README, and explicitly approve installation and the
VPN prompt on the phone if you trust the tool. Keep the terminal open while
connected; Ctrl+C stops the relay; if necessary use `gnirehtet stop SERIAL`
from that same folder. Do not open inbound firewall ports, disable protections,
or bypass an installation warning. Flow does not install, run or maintain
Gnirehtet itself. If it fails, stop the relay and use the hotspot.

Official pinned archive:
`https://github.com/Genymobile/gnirehtet/releases/download/v2.5.1/gnirehtet-rust-win64-v2.5.1.zip`.
Published SHA-256:
`7f5b1063e7895182aa60def1437e50363c3758144088dcd079037bb7c3c46a1c`.
Check the source at [Genymobile's project README](https://github.com/Genymobile/gnirehtet).

## Tests

    python -m unittest discover -s tests -p test_phone_skills.py
    python -m unittest discover -s tests -p test_phone_network.py
    npm test -- phoneSkillPrompts PhoneSkills phoneNetwork flowNetworkProbe

Physical ADB and Android intent availability depend on device/OS; these tests
use mocked local command results, real temporary filesystem copies, and
UI handoff tests. They do not install software on a phone.

