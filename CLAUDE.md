# Stacks — CLAUDE.md

## What this project is

An adaptive ebook reader for the GNOME desktop and Phosh-based mobile
devices, backed by a [Jellyfin](https://jellyfin.org) server. Users
sign in to a Jellyfin instance, browse the books library, download for
offline reading, and read with annotations and dictionary lookups.

App ID: `land.rob.stacks`. License: GPL-3.0-or-later.

## Code quality

A core goal is well-structured, readable code that follows idiomatic Python (PEP 8) and GNOME / libadwaita conventions; the cohort-shared [`STYLE_GUIDE.md`](STYLE_GUIDE.md) layers on top. When existing code doesn't meet that bar, refactor rather than perpetuate the pattern.

## Before making changes

Read [`STYLE_GUIDE.md`](STYLE_GUIDE.md) first when touching any of:

- Meson build files, the Flatpak manifest, or `requirements.txt`
- Anything under `data/ui/` or `data/icons/`
- New top-level Python files, or new modules under `src/<pkg>/`
- Imports — especially `import gi` / `gi.require_version`
- New launcher / `.in` substitution targets

The five-project unification (banter, clicker, stacks, jamjar, tonic)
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
  `build-aux/flatpak/land.rob.stacks.json`), GNOME 50 SDK
- **Storage**: SQLite for local library, secrets via libsecret
- **Sync**: Jellyfin `UserData.PlayedPercentage` for progress, plus a
  Stacks JSON payload mirrored in
  `DisplayPreferences/stacks.annotations.<itemId>` per book.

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
├── stacks.in               Launcher script (processed by Meson)
├── jellyfin/               Jellyfin REST client + discovery (UDP / mDNS)
├── library/                Local library, SQLite, sync, libsecret bridge
│   └── sessions.py         Reading-session tracker (15s tick, focus-gated)
├── reader/                 EPUB parsing, document model
├── annotations/            Highlights, notes, bookmarks UI helpers
├── dictionary/             Wiktionary / DictionaryAPI.dev lookups
└── widgets/                Login, library, reader, and stats views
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
    build-aux/flatpak/land.rob.stacks.json

flatpak run land.rob.stacks
```

Refresh `python3-deps` checksums with `flatpak-pip-generator` after
changing dependencies; the placeholder hashes in the manifest must be
regenerated for the build to succeed.

## Key conventions

- UI is defined in Blueprint files under `data/ui/*.blp`, compiled to
  `.ui` at build time and bundled via GResource. Keep logic in Python,
  layout in `.blp`. The reader-page surface itself is HTML/CSS/JS
  inside a WebKit WebView; treat the WebKit bridge as the API boundary.
- `stacks.in` is processed by Meson at build time to produce the launch
  script with real install paths.
- GSettings schema: `land.rob.stacks.gschema.xml` — used for
  reader styling, theme pin, and last server.
- App-id is `land.rob.stacks` (matches the user's other GNOME
  projects). Earlier metadata used `io.github.robland.Stacks`; if you
  see that string anywhere, it is stale and should be updated.

## Reader navigation & layout

The reader has two layout modes and several page-turn surfaces. They
all funnel through the same JS API so Python doesn't need to know the
mode.

**Modes** (selected by `body[data-eink="1"]` + `body.stacks-paginated`,
both driven from `window.stacks.setEInk` in `data/js/reader.js`):

- **Continuous** (default) — chapter is a vertically scrolling document.
  `goNext`/`goPrev` use `window.scrollBy({behavior: "smooth"})`. Page
  height = `window.innerHeight - 16`.
- **Paginated** (engaged when `e-ink-mode` GSetting is on, except for
  fixed-layout EPUBs which keep their own viewport). `#content` becomes
  a CSS-columns container with `column-width: calc(100vw - 2*margin)`
  and `column-gap: calc(2*margin)`. `goNext`/`goPrev` set
  `#content.scrollLeft` to `pageIndex * window.innerWidth`. The math
  makes each visible page render as `margin + column + margin`.

**Page-turn surfaces** (all call `goNext`/`goPrev` in `data/js/reader.js`):

- Keyboard: Right / Space / PageDown — Left / Backspace / PageUp.
- Edge tap / click: leftmost or rightmost ~18% of the viewport (min
  48 px). Skipped when text is selected or the target is a link /
  button / `mark.stacks-highlight`. Double-clicks fall through to the
  define-word handler.
- Horizontal touch swipe: ≥60 px and >1.5× horizontal-to-vertical
  ratio.
- Toolbar Prev/Next buttons (`reader.blp`) call into
  `window.stacks.pageNext`/`pagePrev` so they too do one-page navigation;
  they used to jump whole chapters.

**Cross-chapter rollover:** when `goNext`/`goPrev` hit the chapter
boundary, JS emits a `navigate` bridge message; Python's
`_on_script_message` calls `_page_next`/`_page_prev` which load the
neighbouring chapter via `_load_chapter`.

**Resume / position anchors:** `chapter_percent` (0-100) in the
`ReadingProgress` row is the canonical, layout-agnostic anchor.
`_load_chapter` forwards it as `opts.chapterPercent`; the JS translates
it into a page index (paginated) or scroll-Y (continuous). Bookmarks
still persist a raw `scroll_y` and so behave as chapter-level jumps in
paginated mode — fix on the to-do list. When adding any new
"jump-to" feature, prefer `chapter_percent` (or a node-path
descriptor) over a raw page index, because page count depends on
viewport / font / margin.

**E-ink overrides** (CSS `body[data-eink="1"]` block, plus a couple of
toggles on the Python side): pure-`#fff`/`#000` palette, `scroll-behavior: auto`,
`transition`/`animation: none`, `caret-color: transparent`, highlight
colors collapsed to bottom-border stroke styles (solid/dashed/dotted/
double for yellow/green/blue/pink). Python disables WebKit's smooth
scrolling and switches the selection-toolbar `Revealer` to
`RevealerTransitionType.NONE`.

**Paginated-mode trap — column-gap doubles as the page margin.** Each
"page" renders one column followed by a `2 * page-margin` gap; the
right half of that gap is what the user reads as the right margin.
Anything that visually overflows the column (long unbreakable word,
`<pre>` line, wide table) bleeds into the gap and the margin disappears
*for that page only*. CSS multi-column has no per-column overflow, so
the fix is to force-wrap content rather than try to clip the column —
see the `body.stacks-paginated` rules in `data/css/reader.css`
(`overflow-wrap: anywhere`, `white-space: pre-wrap !important` on
`pre`/`code`, tables clipped to `overflow-x: hidden`).

## Reading-session statistics

Local-only for now, sync-ready. `library/sessions.py` opens a
`ReadingSession` on `load_book`, ticks every 15 s, and only adds
`active_seconds` while the window has focus AND the reader view is on
top (predicate installed by `StacksWindow`). Each tick upserts the row,
so an abrupt exit loses ≤15 s. Sessions are flushed on back / sign-out
/ session-expired / window close-request, and roll over to a new row
at midnight so per-day aggregation stays simple.

The `synced` flag mirrors the highlight/bookmark pattern. When sync
ships, `_sync_sessions()` follows the same `DisplayPreferences/stacks.*`
pattern under a new `stacks.sessions.<book_id>` key — no schema change
required.

The "Stats" tab (`widgets/stats_view.py`, `data/ui/stats.blp`) renders
today vs yesterday, this-week, this-month vs prior 30 days, all-time,
current/longest streak, best day, top-5 books, and a last-14-days list.
Refreshes on tab activation, not on every progress event.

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
  `~/.var/app/land.rob.stacks/data/stacks/stacks.log` (rotating);
  `--env=STACKS_PROFILE=development` switches to DEBUG, and
  `--env=STACKS_DEBUG_AUTOOPEN=<id-prefix>` synthetically clicks the
  first downloaded book matching the prefix.
- Big libraries (1000+ books) require chunked rendering of the All
  grid — building every `BookCard` in a single synchronous loop pegs
  the UI thread long enough that GTK never dispatches clicks. The
  Reading and Authors tabs are cheap; the All grid is built lazily on
  tab activation in chunks (`widgets/library_view.py`).
