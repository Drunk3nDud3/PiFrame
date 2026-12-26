# Changelog

## 0.1.0-alpha.5 — development snapshot

- Initial installer now defaults to lightweight HDMI kiosk and automatic boot startup. Headless/Chromium remain explicit choices. Checks free space and backend readiness.
- Fresh web administration opens without enrollment or password on a trusted LAN. Optional password enable/change/disable in System → Zugriffsschutz, existing password protection retained, CSRF always active, old sessions revoked on password change.
- Idle HDMI frame shows meaningful no-source/no-photo/failed-source messages and the web address rather than polling for a nonexistent image.
- Background NAS retry about once per minute for failed sources; no rapid repeated media loads. Healthy sources remain on the configured re-index interval.
- 38 automated tests passed; live Pi/systemd/NAS/HDMI tests still pending.

## 0.1.0-alpha.4 — development snapshot

- Optional offline GPS location estimates using a streaming GeoNames city-index import. Approximate place and country labels, with uncertain border countries suppressed; no GPS data sent to third parties.
- Signed code-only online/offline update queuing from the authenticated web menu. Separate root-owned systemd updater re-verifies signature before staging.
- Versioned application directories, persistent transaction journal, configuration/SQLite snapshots, health checks, automatic rollback and recovery at boot.
- Reject dependency changes and untrusted download redirects. No project signing key or signed stable release yet; real systemd/ARM testing pending.
- Thirty-one automated tests, including simulated update failures and recovery.

## 0.1.0-alpha.3 — development snapshot

- Weekly display schedule with timezone/overnight rules and manual override.
- Named display profiles for slideshow, source selection, favorites and metadata appearance.
- System status and portable secret-free backup/restore.
- Stable GitHub release lookup and Ed25519 signed offline ZIP verification, plus maintainer package builder. No install or rollback yet.
- 23 local automated tests passed; physical Pi, live NAS/MQTT and browser tests remain pending.

## 0.1.0-alpha.2 — development snapshot

- Multiple independently configured NAS servers, shares and subfolders, individual source selection and resilient per-source indexing.
- Favorite marking, filtering and slideshow across selected sources.
- Economy playback profile, reduced JPEG decoding, bounded staging/cache, compact playlist and paginated gallery.
- Optional SDL/Pygame kiosk without Chromium (experimental on actual Pi displays).
- 15 local tests including multi-source faults, favorite filtering, downscaling and SDL dummy-display rendering.

## 0.1.0-alpha.1 — development snapshot

- Initial authenticated administration and guided enrollment.
- Primary read-only SMB/NAS source with credentials and connection test; local demo source.
- Metadata-only indexing and on-demand image conversion, optional bounded preview cache.
- Configurable playback, overlays, folder paths, manual location and country flags.
- First MQTT Discovery implementation and experimental Raspberry Pi OS installer.
- Backend unit tests. Physical hardware, live NAS/MQTT, signed updates and UI browser tests remain pending.
