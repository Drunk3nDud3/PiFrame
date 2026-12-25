# PiFrame

A self-hosted digital network photo frame for Raspberry Pi, designed to be managed entirely through a responsive web interface. PiFrame is intended to run locally without a mandatory cloud account or subscription.

**Project status:** Planning and initial development. No installable release is available yet. The features below are development goals, not claims about implemented functionality.

## Planned features

### Photo sources and playback
- Local photo folders, web uploads, and read-only SMB/NAS connections.
- Recursive folder scanning, automatic synchronization and optional offline cache.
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

## Proposed architecture

- Python / Flask backend, SQLite database and a lightweight local web frontend.
- Chromium kiosk display on Raspberry Pi OS.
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
- [ ] Implement local playback, media indexing and authenticated administration.
- [ ] Add metadata extraction, folder-name overlays and country flags.
- [ ] Add secure NAS synchronization and offline playback.
- [ ] Add display scheduling and profile management.
- [ ] Add MQTT integration and Home Assistant discovery.
- [ ] Add installer, backup/restore, updates and automated tests.
- [ ] Test on real Raspberry Pi hardware and publish the first release.

## Deutsch

PiFrame soll aus einem Raspberry Pi einen digitalen Netzwerk-Bilderrahmen machen. Einstellungen, Fotos, Metadaten, Länderflaggen, Ordnernamen, Alben, Zeitsteuerung und die Home-Assistant-Anbindung sollen über ein zentrales Webmenü konfigurierbar sein. Netzwerkfreigaben (z. B. ein NAS) und lokaler Speicher werden unterstützt, sobald die entsprechenden Funktionen umgesetzt sind. Das Projekt befindet sich derzeit im Aufbau.

## License

A license has not yet been selected. Public visibility alone does not grant open-source reuse rights; licensing will be decided before the first release.
