# Hub icon refresh

The Hub checks selected app icons during its normal five-second app snapshot poll. It notices a new icon, a replacement, removal, or a higher-priority candidate without restarting the Hub or rescanning app manifests. App-local names keep priority; a matching file in a configured shared `Icons` folder is the fallback.

The browser cache key uses the selected path plus file size and modification time. Stable files keep the same URL and stay cached; a changed selection gets a new URL. Other Hub views that use `/api/apps/{id}/icon` are reconciled by the same poll. This refreshes the selected file; it does not copy a shared master icon into an app folder.

The revision is inexpensive file metadata, not a content hash. If an editing tool deliberately preserves both size and modification time when changing bytes, it must also update the modification time for automatic detection; rescanning alone does not change this cache key.

## Icon lookup

Place `app-icon.png` next to `faustus-plugin.json` for a repository-owned icon. The Hub checks `app-icon.png`, `icon.png`, `Icon.png`, `app-icon.svg` and `icon.svg` in that order beside the registered manifest. If none exists, it looks through `icon_dirs` in `hub.json` for a PNG, SVG, ICO or JPEG whose basename matches the app ID or display name with case and punctuation ignored. A card with no match displays the Hub's default icon.

Keep the repository PNG square and readable at 20 pixels so the manual can use the same asset. If the app provides `static/icon-192.png` and `static/icon-512.png`, export both sizes from that artwork for its own web interface.
Keep each new PNG under 100 KB (100,000 bytes), including shared icons and web variants.

Use a shared `{app-id}.png` when the registered manifest is a separate card outside the app repository. The app ID makes the shared filename independent of display name changes. The Hoard Window shell receives the same resolved raster file as the Hub card. A Chromium app window uses the favicon served by the app page.

The shared `hoard-theme.css` sets application colors independently of the icon lookup. Define palettes in `scripts/hoard_palettes.py` for the IDs used by `data-hoard-app`.
