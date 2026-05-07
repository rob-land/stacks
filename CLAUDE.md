# Finlit — CLAUDE.md

## What this project is

An adaptive ebook reader for the GNOME desktop and Phosh-based mobile
devices, backed by a [Jellyfin](https://jellyfin.org) server. Users
sign in to a Jellyfin instance, browse the books library, download for
offline reading, and read with annotations and dictionary lookups.

App ID: `land.rob.Finlit`. License: GPL-3.0-or-later.

Written entirely by Claude. PRs welcome.

## Before making changes

Read [`STYLE_GUIDE.md`](STYLE_GUIDE.md) first when touching any of:

- Meson build files, the Flatpak manifest, or `requirements.txt`
- Anything under `data/ui/` or `data/icons/`
- New top-level Python files, or new modules under `src/<pkg>/`
- Imports — especially `import gi` / `gi.require_version`
- New launcher / `.in` substitution targets

The five-project unification (banter, clicker, finlit, jamjar, tonic)
established conventions that drift easily from intuition. The recurring
slip is reintroducing per-file `gi.require_version` blocks in new
modules; the launcher (`<project>.in`) is the single declaration site.

## Tech stack

- **Language**: Python 3.10+
- **UI toolkit**: GTK 4.14+ + libadwaita 1.6+ (PyGObject), with
  Blueprint (`.blp`) UI templates compiled to `.ui` at build time
- **Reader**: WebKitGTK 6.0 — the EPUB renderer is HTML/CSS/JS in a
  WebView; Python builds the document model and pushes content over
  the WebKit message bridge.
- **Build system**: Meson + Ninja (with `meson_options.txt` `profile`
  for dev vs release builds)
- **Packaging**: Flatpak (manifest:
  `build-aux/flatpak/land.rob.Finlit.json`), GNOME 50 SDK
- **Storage**: SQLite for local library, secrets via libsecret
- **Sync**: Jellyfin `UserData.PlayedPercentage` for progress, plus a
  Finlit JSON payload mirrored in
  `DisplayPreferences/finlit.annotations.<itemId>` per book.

## Python dependencies (runtime)

`requests`, `zeroconf`, `ebooklib`. Bundled into the Flatpak via
`python3-deps` in the manifest — regenerate with `flatpak-pip-generator`
whenever a version bumps.

## Source layout

```
src/
├── main.py                 Entry point
├── application.py          Adw.Application subclass
├── window.py               Main window
├── preferences.py
├── settings.py             GSettings wrapper
├── logging_setup.py
├── finlit.in               Launcher script (processed by Meson)
├── jellyfin/               Jellyfin REST client + discovery (UDP / mDNS)
├── library/                Local library, SQLite, sync, libsecret bridge
├── reader/                 EPUB parsing, document model
├── annotations/            Highlights, notes, bookmarks UI helpers
├── dictionary/             Wiktionary / DictionaryAPI.dev lookups
└── widgets/                Login, library, and reader views
data/
├── ui/                     GTK4 UI template files (.ui XML)
├── js/, css/               In-WebView reader assets
└── icons/
po/                         Translation infrastructure
```

## Build workflow

### Local (no Flatpak)

```sh
meson setup _build
meson compile -C _build
meson install -C _build
```

### Flatpak

```sh
flatpak install --user org.gnome.Sdk//50 org.gnome.Platform//50

flatpak-builder --user --install --force-clean _flatpak \
    build-aux/flatpak/land.rob.Finlit.json

flatpak run land.rob.Finlit
```

Refresh `python3-deps` checksums with `flatpak-pip-generator` after
changing dependencies; the placeholder hashes in the manifest must be
regenerated for the build to succeed.

## Key conventions

- UI is defined in Blueprint files under `data/ui/*.blp`, compiled to
  `.ui` at build time and bundled via GResource. Keep logic in Python,
  layout in `.blp`. The reader-page surface itself is HTML/CSS/JS
  inside a WebKit WebView; treat the WebKit bridge as the API boundary.
- `finlit.in` is processed by Meson at build time to produce the launch
  script with real install paths.
- GSettings schema: `land.rob.Finlit.gschema.xml` — used for
  reader styling, theme pin, and last server.
- App-id is `land.rob.Finlit` (matches the user's other GNOME
  projects). Earlier metadata used `io.github.robland.Finlit`; if you
  see that string anywhere, it is stale and should be updated.

## Things to watch out for

- The Jellyfin "annotations" sync abuses `DisplayPreferences` — Jellyfin
  has no first-class API for arbitrary per-book payloads. If multi-user
  sync is needed, swap `src/library/sync.py` for a real backend.
- WebKitGTK is heavy and the Flatpak runtime version pins it; bumping
  GNOME runtime can change WebKit behavior subtly (selection, fonts).
- The runtime is WebKit 6 (GNOME 50). Three traps that surface as
  *silent* failures because Flatpak hides app stdout:
  1. `WebKitWebView.set_user_content_manager()` doesn't exist; pass the
     manager via `WebKit.WebView(user_content_manager=ucm)` at
     construction.
  2. `resource://` URIs are not resolved against GResource by WebKit.
     Inline CSS/JS into the shell document instead of `<link>`/`<script>`
     references (`widgets/reader_view.py:_build_reader_html`).
  3. The `script-message-received` callback gets a `JSCValue`, not a
     `WebKitJavascriptResult`. Posting a stringified payload from JS
     gives the Python side a JSON-encoded string — post the dict
     directly and `json.loads(message.to_json(0))` once.
- App stdout is lost inside the Flatpak. The root logger mirrors to
  `~/.var/app/land.rob.Finlit/data/finlit/finlit.log` (rotating);
  `--env=FINLIT_PROFILE=development` switches to DEBUG, and
  `--env=FINLIT_DEBUG_AUTOOPEN=<id-prefix>` synthetically clicks the
  first downloaded book matching the prefix.
- Big libraries (1000+ books) require chunked rendering of the All
  grid — building every `BookCard` in a single synchronous loop pegs
  the UI thread long enough that GTK never dispatches clicks. The
  Reading and Authors tabs are cheap; the All grid is built lazily on
  tab activation in chunks (`widgets/library_view.py`).
