# PiFrame

A self-hosted digital network photo frame for Raspberry Pi, designed to be managed entirely through a responsive web interface. PiFrame is intended to run locally without a mandatory cloud account or subscription.

**Project status:** 0.1.0-alpha.3 development snapshot. The core application is implemented and covered by automated backend tests, but a stable installation/release has not yet been validated on Raspberry Pi hardware or a real NAS. Do not treat this alpha as production-ready.

## Try the development snapshot

Run locally on a development computer with Python 3.11+:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m piframe --setup-code
python -m piframe --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/`, enter the one-time setup code and create an administrator password of at least 12 characters. The setup page then offers an SMB/NAS connection test and the local demo photo folder (`data/local`). Use a dedicated read-only NAS account; enter its credentials directly in the web interface. Credentials are persisted in a local mode-0600 configuration file, not in GitHub or browser responses. They are **not encrypted at rest** in this alpha; protect the Pi's filesystem and backups. SMB signing is required; encryption is requested by default. SMB1 is not supported. Use SMB3 on the NAS.

For Raspberry Pi OS Lite (Debian 13/Trixie), the experimental initial installer is `sudo bash install.sh` (backend) or `sudo bash install.sh --kiosk-lite` (experimental lightweight SDL viewer without Chromium, recommended for older Pi models) or `sudo bash install.sh --kiosk` (experimental Cage/Chromium kiosk on tty1). Run only on a fresh test system after reviewing the script. It does not update or replace an existing installation. No automatic release updater is available yet. The optional kiosk service has not been tested on physical Pi hardware. A trusted local network is required; do not make port 8080 public. For remote administration over untrusted networks use a VPN/HTTPS setup instead. Keep NAS and MQTT access restricted to the minimum required privileges.

### Implemented in alpha.3

- One-time setup and authenticated web administration, CSRF protection.
- Up to 32 independently named read-only local/SMB sources, each with its own server, share, subfolder and account, connection test, activation toggle and recursive background index. Select any combination of active sources in the dashboard. A failed scan of one source does not discard other sources' index or the last completed index of the failed source.
- Favorites stored in SQLite; mark from the dashboard or photo detail, browse or play only favorites across the currently selected sources. Removing the source never deletes the originals.
- NAS images read only when requested, downscaled after import, optional 0–512 MB bounded preview cache (default 32 MB).
- Full-screen viewer, fit/fill, pause, next/previous, shuffle, album selection; black-screen display toggle (not hardware power).
- EXIF orientation, date/camera/GPS, supported IPTC/XMP fields, optional folder and metadata overlays; German country names and local emoji flags from embedded country codes or manual country overrides. Automatic GPS-to-place reverse geocoding is **not yet implemented**.
- Optional MQTT discovery for display, playback, overlay, interval, next/previous and re-index commands. Album/metadata broadcasting is intentionally omitted in alpha. MQTT has been unit-tested with mocks, not a live Home Assistant instance.
- Low-resource defaults: 1280×720 (or portrait equivalent), 32 MB bounded cache, prefetch off, hourly background scan, reduced-size JPEG decoding, disk-staged file index, compact playlist IDs and paginated gallery. Select 720p, 1080p or 1440p profiles in the web menu. Large non-JPEG inputs are bounded more strictly in economy mode.
- Native SDL viewer with frame polling, display only redrawn on changes, no Chromium process. The optional local color emoji font provides flags; without it the ISO code is shown.
- Weekly display schedule with timezone, overnight intervals, independent weekdays and manual override until the next scheduled state transition. The display is blanked in software; HDMI standby is not yet implemented.
- Named display profiles (up to 24): snapshot and restore playback, source selection, favorites and overlay appearance.
- System menu with available disk space, temperature where supported, index count and load average; manual stable-release lookup and signed offline package verification.
- Portable JSON backup/restore for source definitions, playback settings, schedules, profiles, favorites and manual metadata. Passwords, session/kiosk secrets, MQTT credentials and photographs are deliberately excluded. Restored SMB sources without matching existing credentials are disabled until re-enrolled.
- Initial installer and systemd service templates; automated tests via `python -m unittest discover -s tests -v`.

The UI is German in alpha. English translations, HEIC/video, physical display power, automatic signed update activation/rollback and full ARM32/ARM64 hardware validation remain planned. Twenty-three backend/SDL dummy-display tests passed locally. Browser screenshots, real NAS/MQTT, native HDMI and hardware acceptance tests are still pending. Raspberry Pi 3-class / 1 GB is the initial low-power target; Pi Zero 2 W and other 512 MB systems are experimental, and original ARMv6 Pi/Zero compatibility is not promised.

## Planned features and long-term scope

### Photo sources and playback
- Local photo folders, web uploads, and read-only SMB/NAS connections.
- Recursive NAS indexing and on-demand SMB streaming (implemented in alpha). A complete copy of the NAS collection is **not** required: only file indexes, metadata, and optional bounded JPEG previews are stored locally.
- Album selection, shuffle and sequential playback, configurable duration and transitions.
- EXIF orientation, portrait/landscape fit modes and display rotation.
- Planned image support: JPEG, PNG, WebP and HEIC; optional video support to be evaluated.
- Automatic startup, display scheduling and remote playback controls.

### Photo information
- Import EXIF, IPTC and XMP metadata, including title, description, creator, capture date, camera and GPS.
- Optional reverse geocoding of photo coordinates, with locally cached results and explicit provider opt-in. Country flags stored locally using appropriately licensed assets.
- Independent controls for country, flag, region, town, date, time, camera, author and other fields.
- Optional direct parent folder, higher-level folder or full relative folder path as an overlay or album title.
- Configurable position, font, background opacity and display duration.
- Manual metadata overrides stored separately without changing original images.
- On-this-day photo selection and album-specific display profiles.

### Web administration
- Password-protected responsive dashboard, playback preview and remote controls.
- Management for albums, data sources, metadata, overlay style, schedules and display profiles.
- Backup/restore, synchronization, system status and update management.
- Optional two-factor authentication and multilingual interface (English/German planned).

### Home Assistant
- Optional MQTT integration with MQTT Discovery and bidirectional state synchronization.
- Switches for display power, playback, metadata and country flags.
- Selectors for active album/profile, numeric playback interval and supported brightness controls.
- Buttons for next/previous photo and synchronization.
- Sensors for online status, system health and currently displayed photo (photo metadata sharing opt-in).
- Core playback will continue if Home Assistant or the MQTT broker is unavailable.

## Signing update packages (maintainers, verification only)

The signed-package implementation in alpha.3 verifies a manifest and every payload file without extracting or executing the archive. It rejects unsigned, tampered, non-newer and unsafe-path archives. No update activation or automatic rollback exists yet. The public verification key is read from the administrator-managed `/etc/piframe/update-public-key.pem` (or an explicit `PIFRAME_UPDATE_KEY` deployment environment setting), never from the uploaded package. Keep the corresponding Ed25519 private key offline; no release signing key has been generated or published for this project.

A maintainer with an existing trusted Ed25519 PEM private key can build a source-only update bundle:

```sh
python tools/build_release.py --private-key /secure/path/release-key.pem --output PiFrame-update.zip
```

Upload it in System → Signiertes Offline-Update prüfen on a test Pi configured with the matching trusted public key. Verification does not install code. Signed dependency bundles, atomic activation, health checks and rollback still need implementation and physical-device tests. Never publish private signing keys, personal device configuration, or backups.

## Proposed architecture

- Python / Flask backend, SQLite database and a lightweight local web frontend.
- Optional lightweight SDL/Pygame kiosk or Chromium kiosk on Raspberry Pi OS Lite. Both require on-device HDMI validation.
- Dedicated media scanning, metadata, display and MQTT modules.
- systemd services, a documented installer and versioned updates.
- Initial target: Raspberry Pi 3-class hardware and newer at Full HD, subject to physical-device testing. Display power and brightness support will depend on the HDMI/display hardware.

## Installation and updates — design requirements

Ease of use is a release requirement, not an optional feature.

### First installation
- Provide a versioned release archive containing an installer and a published SHA-256 checksum. Document a straightforward download, checksum verification and installation workflow.
- Target a fresh supported Raspberry Pi OS installation. The interactive installer checks hardware, OS, free storage and prerequisites; installs dependencies; creates an unprivileged service account; configures systemd and kiosk autostart; and generates device-local secrets.
- The installer must be safe to run again, avoid changing unrelated services, and fail with useful diagnostics.
- The initial setup wizard is served on the local network and requires secure admin enrollment (no shared default password). Configure photo folders, optional SMB/NAS access, language, display and optional MQTT from the browser.
- Show the local web address at the end of installation. After initial setup, normal operation should not require SSH, shell commands or manual configuration editing.

### Updates from the web interface
- Show installed and available version, release notes, update channel and compatibility checks.
- Support one-click stable release updates, optional checking/notification and opt-in scheduled automatic updates. Automatic installation is disabled by default.
- Also support an offline/manual release archive upload, using the same verification and installation process.
- Download into staging, verify a signed release manifest against a trusted project signing key, validate archive paths and compatibility, then prepare the new release without overwriting the running installation.
- Keep photos, credentials, settings and database in a separate persistent directory. Take a consistent backup before migrations and retain the prior known-good application version.
- Switch to the staged version, restart services, run health checks, and roll back automatically on failure (including restoring compatible database state). Keep a manual rollback option and a readable update log.
- Use a narrowly scoped privileged updater, not a root-running web application. Never allow arbitrary shell commands or unverified uploaded code through the web UI.
- Preserve local playback if update checks or GitHub are unavailable. Clearly show progress and errors in the browser.

### Acceptance criteria before the first stable release
- A clean install on supported Raspberry Pi hardware can be completed using the documented installer and web setup wizard.
- An update from an older supported release succeeds without re-entering NAS or MQTT settings.
- A failed update, interrupted download and incompatible release do not destroy photos or settings.
- Rollback, offline update, restart and update logs are tested. The installation guide identifies any display- or hardware-specific limitations.

## Privacy and security

- No personal photos, GPS data, NAS credentials, MQTT secrets, or real network configuration in the repository.
- Runtime state and credentials must live outside tracked source files.
- NAS access should be read-only by default; local metadata edits must not modify source photos.
- Optional external geocoding must be disclosed and configurable.
- Intended for trusted local networks; direct exposure to the public internet is not a default deployment option.

## Roadmap

- [ ] Define architecture and supported Raspberry Pi OS versions.
- [x] Implement first alpha local playback, media indexing and authenticated administration.
- [x] Add initial metadata extraction, configurable folder-name overlays and country flags from country metadata/manual overrides.
- [ ] Add privacy-preserving optional reverse geocoding.
- [x] Add authenticated, read-only SMB indexing and on-demand photo playback with bounded optional cache.
- [ ] Improve offline playback selection and NAS resilience on hardware.
- [x] Add weekly software display scheduling and named profile management. Physical HDMI control still pending.
- [x] Add initial MQTT integration and Home Assistant discovery; real broker integration tests pending.
- [x] Add experimental installer, portable backup/restore, update discovery and signed archive verification, and automated tests.
- [ ] Implement and test signed release installation, health checks and rollback.
- [ ] Test on real Raspberry Pi hardware and publish the first release.

## Deutsch

PiFrame soll aus einem Raspberry Pi einen digitalen Netzwerk-Bilderrahmen machen. Einstellungen, Fotos, Metadaten, Länderflaggen, Ordnernamen, Alben, Zeitsteuerung und die Home-Assistant-Anbindung sollen über ein zentrales Webmenü konfigurierbar sein. Die erste Alpha-Version unterstützt bereits den lesenden Zugriff auf mehrere SMB-Freigaben verschiedener NAS-Server mit getrennten Zugangsdaten, kombinierbarer Quellenauswahl und Favoriten. Bilddateien werden bei Bedarf vom NAS gelesen, nicht vollständig auf den Raspberry kopiert. Alle übrigen Ziele sind oben nach Entwicklungsstand dokumentiert.

## License

A license has not yet been selected. Public visibility alone does not grant open-source reuse rights; licensing will be decided before the first release.

