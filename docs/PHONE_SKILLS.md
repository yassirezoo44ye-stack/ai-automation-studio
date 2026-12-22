# Flow Phone Skills — Android pilot

Two independent paths, no extra dependency or paid service:

## Agent on the phone (installable web app)

1. Open Flow on Android Chrome over HTTPS and sign in.
2. Open Chrome's menu and choose **Install app** or **Add to Home screen**, if
   offered by the browser. Flow already has a PWA manifest and service worker.
   This release adds a **Phone Skills** app-icon shortcut. Existing installed
   web apps may not show the new shortcut until their manifest refreshes.
3. Open **Devices → Phone Skills**. Select a skill (storage plan, battery review,
   backup checklist, permission review or daily planning), optionally add notes,
   and choose **Prepare request**. It navigates to the current authenticated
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
    python phone-skills.py backup --source Download/example.pdf --output example-backup.pdf

Inventory lists third-party package IDs only in the local console. Opening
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

## Tests

    python -m unittest discover -s tests -p test_phone_skills.py
    npm test -- phoneSkillPrompts PhoneSkills

Physical ADB and Android intent availability depend on device/OS; these tests
use mocked local command results, real temporary filesystem copies, and
UI handoff tests. They do not install software on a phone.
