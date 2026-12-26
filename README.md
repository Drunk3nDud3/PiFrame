# PiFrame

A self-hosted digital network photo frame for Raspberry Pi, designed to be managed entirely through a responsive web interface. PiFrame is intended to run locally without a mandatory cloud account or subscription.

**Project status:** 0.1.0-alpha.5 development snapshot. The core application is implemented and covered by automated backend tests, but a stable installation/release has not yet been validated on Raspberry Pi hardware or a real NAS. Do not treat this alpha as production-ready.

## Try the development snapshot

Run locally on a development computer with Python 3.11+:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m piframe --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/`. On a fresh installation the web menu is available on the trusted LAN without enrollment or password. Configure an SMB/NAS source or use the local photo folder (`data/local`). Optionally enable a password of at least 12 characters under System → Zugriffsschutz. Existing protected installations remain protected. Use a dedicated read-only NAS account; enter its credentials directly in the web interface. Credentials are persisted in a local mode-0600 configuration file, not in GitHub or browser responses. They are **not encrypted at rest** in this alpha; protect the Pi's filesystem and backups. SMB signing is required; encryption is requested by default. SMB1 is not supported. Use SMB3 on the NAS.

## Install on Raspberry Pi OS Lite

> Development alpha only. Test on a fresh Raspberry Pi OS Lite (Debian 13/Trixie) system; actual HDMI startup and installation still require Raspberry Pi validation.

Download the complete source archive from the [development branch](https://github.com/Drunk3nDud3/PiFrame/tree/development/alpha-1), extract it, review the installer, then run **one installation command** from that directory:

```sh
sudo bash install.sh
```

The default installs both the web service and lightweight HDMI player (SDL/Pygame under Cage), sets up local system accounts and systemd services, initializes persistent data and enables automatic restart at boot. No Chromium, desktop login or manual application launch is required. Optional arguments: `--headless` (web service only), `--kiosk` (Chromium HDMI viewer), `--kiosk-lite` (same as default).

The installer checks OS, architecture, a running systemd and free storage; refuses to overwrite an existing or partial installation; installs dependencies; checks the backend health endpoint and prints local web addresses. Use the printed address at port 8080 to add NAS sources, optionally enable a password, and configure the frame. The empty HDMI screen displays a useful setup message and the local web address. After reboot, settings persist and the services start automatically. If NAS connectivity is delayed at boot, failed sources are retried about once a minute without re-indexing healthy sources before their configured full scan.

The first versioned download and hardware acceptance tests are still pending. Never expose port 8080 to the public internet. In password-free mode PiFrame accepts local/private client addresses and local IP/hostname Host headers; this is not a network firewall. Anyone in the trusted LAN can administer PiFrame and view its photos until password protection is enabled. Use a dedicated read-only NAS account and HTTPS/VPN for untrusted connections.

### Implemented in alpha.5

- Fresh installations have optional password protection (default off) and no enrollment step. Password changes require the current password and invalidate prior administration sessions. CSRF protection is always active; the dedicated local kiosk key continues to work independently.
- Up to 32 independently named read-only local/SMB sources, each with its own server, share, subfolder and account, connection test, activation toggle and recursive background index. Select any combination of active sources in the dashboard. A failed scan of one source does not discard other sources' index or the last completed index of the failed source.
- Favorites stored in SQLite; mark from the dashboard or photo detail, browse or play only favorites across the currently selected sources. Removing the source never deletes the originals.
- NAS images read only when requested, downscaled after import, optional 0–512 MB bounded preview cache (default 32 MB).
- Full-screen viewer, fit/fill, pause, next/previous, shuffle, album selection; black-screen display toggle (not hardware power).
- EXIF orientation, date/camera/GPS, supported IPTC/XMP fields, optional folder and metadata overlays; German country names and local emoji flags from embedded country codes or manual country overrides. Optional offline GPS-to-place estimation using a local GeoNames city index; inferred country and place are explicitly labeled as estimates. Existing metadata and manual corrections take priority.
- Optional MQTT discovery for display, playback, overlay, interval, next/previous and re-index commands. Album/metadata broadcasting is intentionally omitted in alpha. MQTT has been unit-tested with mocks, not a live Home Assistant instance.
- Low-resource defaults: 1280×720 (or portrait equivalent), 32 MB bounded cache, prefetch off, hourly background scan, reduced-size JPEG decoding, disk-staged file index, compact playlist IDs and paginated gallery. Select 720p, 1080p or 1440p profiles in the web menu. Large non-JPEG inputs are bounded more strictly in economy mode.
- Native SDL viewer with frame polling, display only redrawn on changes, no Chromium process. The optional local color emoji font provides flags; without it the ISO code is shown.
- Weekly display schedule with timezone, overnight intervals, independent weekdays and manual override until the next scheduled state transition. The display is blanked in software; HDMI standby is not yet implemented.
- Named display profiles (up to 24): snapshot and restore playback, source selection, favorites and overlay appearance.
- System menu with available disk space, temperature where supported, index count and load average; manual stable-release lookup, signed online/offline code-only installation, update status, health check, automatic rollback and interrupted-update recovery on boot.
- Portable JSON backup/restore for source definitions, playback settings, schedules, profiles, favorites and manual metadata. Passwords, session/kiosk secrets, MQTT credentials and photographs are deliberately excluded. Restored SMB sources without matching existing credentials are disabled until re-enrolled.
- Default lightweight HDMI autostart, automatic process restarts, local backend readiness check, clear empty/no-source/failed-source screen and delayed NAS recovery. No media retrieval while there is no selected photo.
- Initial installer and systemd service templates; automated tests via `python -m unittest discover -s tests -v`.

The UI is German in alpha. English translations, HEIC/video, physical display power, manual rollback, dependency-changing updates and full ARM32/ARM64 hardware validation remain planned. Thirty-eight backend/SDL dummy-display tests passed locally, including signed update activation and rollback with simulated services. Browser screenshots, real NAS/MQTT, native HDMI and hardware acceptance tests are still pending. Raspberry Pi 3-class / 1 GB is the initial low-power target; Pi Zero 2 W and other 512 MB systems are experimental, and original ARMv6 Pi/Zero compatibility is not promised.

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
- Optional offline reverse geocoding of photo coordinates, with locally cached estimates. No external geocoding provider is used in this alpha. Country flags stored locally using appropriately licensed assets.
- Independent controls for country, flag, region, town, date, time, camera, author and other fields.
- Optional direct parent folder, higher-level folder or full relative folder path as an overlay or album title.
- Configurable position, font, background opacity and display duration.
- Manual metadata overrides stored separately without changing original images.
- On-this-day photo selection and album-specific display profiles.

### Web administration
- Responsive dashboard with optional password protection, playback preview and remote controls.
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

## Offline GPS location estimates

Enable or disable the location estimate under Anzeige in the web menu. If an image contains GPS coordinates but no matching embedded/manual place or country, PiFrame uses the locally installed GeoNames cities5000 dataset. It creates a small SQLite index locally (about 4–5 MB in the tested dataset), queries nearby settlements and labels the nearest one within 70 km as an estimate. It omits the inferred country when settlements in different countries are similarly close. This is not a political boundary database: the nearest city and country may be incorrect, especially in remote areas or near borders. Manual corrections and embedded location data have priority. Coordinates are never sent to an external geocoding service. Cached automatic estimates are hidden when the feature is disabled.

Data attribution: [GeoNames](https://www.geonames.org/) geographical database, licensed under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/), packaged through [geonamescache](https://github.com/yaph/geonamescache). PiFrame derives its own local SQLite index and approximate distance estimates.

## Signed code-only updates (experimental)

Alpha.4's initial installation creates root-owned versioned application directories, an unprivileged web service and a dedicated privileged update worker. The worker independently verifies the Ed25519 signature, archive paths and every payload hash against the administrator-managed public key. Code is staged separately. After stopping the services, the updater snapshots the persistent configuration and SQLite database, switches the current-release symlink, restarts the services and checks the local health endpoint for the expected version. On failure it restores the prior version and state. A persistent journal supports recovery before the backend starts at the next boot. These transactions have been tested with simulated services, not yet with actual systemd on a Pi.

Only code-only updates with an unchanged requirements.txt are accepted. OS dependencies, service definitions, installer scripts and the privileged updater itself cannot be changed through this web update mechanism. Such changes require a planned manual migration. Update installation is explicitly confirmed, never automatic. Old versions and internal snapshots currently remain on disk; monitor SD-card space. Internal snapshots contain credentials and remain restricted to the service account. No project signing key or signed stable release has been published yet.

A maintainer with an existing trusted Ed25519 PEM private key can build a source-only update bundle:

```sh
python tools/build_release.py --private-key /secure/path/release-key.pem --output PiFrame-update.zip
```

On an alpha.4 or newer test installation, provision that key's matching **public** key separately:

```sh
sudo install -o root -g root -m 0644 /secure/path/release-public-key.pem /etc/piframe/update-public-key.pem
```

Use System → Signiertes Offline-Update prüfen for inspection without installation, or System → Update installieren to confirm installation of a newer signed package. With a published compatible stable GitHub release containing the signed `PiFrame-update.zip` asset, the same menu can download and install it. Do not trust a key supplied by the uploaded archive. Keep the private key offline; never publish private signing keys, personal device configuration, or backups. The actual release-signing workflow and physical-device acceptance tests are still pending.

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
- The initial installer refuses to overwrite existing/partial installations. It should avoid changing unrelated services and fail with useful diagnostics; guided recovery from partial installation is still planned.
- Initial setup is served on the trusted local network without mandatory enrollment or a default password. The administrator may enable a password from the web menu. Configure photo folders, optional SMB/NAS access, language, display and optional MQTT from the browser.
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
- [x] Implement first alpha local playback, media indexing and optional password-protected administration.
- [x] Default lightweight frame autostart, empty frame status and background retry of failed NAS sources.
- [x] Add initial metadata extraction, configurable folder-name overlays and country flags from country metadata/manual overrides.
- [x] Add privacy-preserving optional offline GPS location estimates.
- [x] Add authenticated, read-only SMB indexing and on-demand photo playback with bounded optional cache.
- [ ] Improve offline playback selection and NAS resilience on hardware.
- [x] Add weekly software display scheduling and named profile management. Physical HDMI control still pending.
- [x] Add initial MQTT integration and Home Assistant discovery; real broker integration tests pending.
- [x] Add experimental installer, portable backup/restore, update discovery and signed archive verification, and automated tests.
- [x] Implement signed code-only release installation, health checks and rollback; transaction tests with simulated services.
- [ ] Validate signed installation and recovery on real systemd/ARM; manual rollback, cleanup and dependency migrations.
- [ ] Test on real Raspberry Pi hardware and publish the first release.

## Deutsch

PiFrame macht aus einem Raspberry Pi einen digitalen Netzwerk-Bilderrahmen. Die Bilder werden bei Bedarf vom NAS gelesen und nicht vollständig auf die SD-Karte kopiert. Mehrere NAS-Server und Ordner, Favoriten, Bildinformationen, Länderflaggen, Zeitsteuerung und Home Assistant lassen sich über die Weboberfläche konfigurieren.

### Einfache Installation (Alpha-Test)

1. Raspberry Pi OS Lite (Trixie) auf eine SD-Karte schreiben. HDMI-Monitor und Netzwerk verbinden.
2. Den vollständigen PiFrame-Quellcode aus dem Entwicklungszweig herunterladen und entpacken. Nach Prüfung des Installers einmal `sudo bash install.sh` im PiFrame-Verzeichnis ausführen.
3. Die vom Installer angezeigte Webadresse im Browser öffnen. **Es ist kein Passwort und kein Einrichtungscode nötig.**
4. Unter **Bildquelle** NAS-Server, Freigaben, Ordner und NAS-Anmeldedaten einrichten. Bilder, Zeitplan, Favoriten, Metadaten und Home Assistant werden im Webmenü eingestellt.
5. Optional unter **System → Zugriffsschutz** ein Verwaltungspasswort festlegen.

Bei jedem Neustart starten Webverwaltung und HDMI-Bilderrahmen automatisch. Solange keine Bildquelle mit Fotos verbunden ist, zeigt PiFrame einen Hinweis und die Webadresse an und wartet ohne erfolglose Bildabrufe. Die Diashow startet automatisch, sobald Bilder verfügbar sind. Der HDMI-Ausgang bleibt bei einem aktiven Zeitplan außerhalb der Anzeigezeit schwarz.

**Achtung:** Im ungeschützten Modus können alle Geräte im Heimnetz PiFrame verwalten und Fotos ansehen. Keine Portfreigabe im Router einrichten. Auf echter Raspberry-Pi-Hardware müssen Installer, HDMI-Start und Neustart noch erprobt werden; dies ist keine stabile Veröffentlichung.

## License

A license has not yet been selected. Public visibility alone does not grant open-source reuse rights; licensing will be decided before the first release.

