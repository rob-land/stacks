# Stacks

An adaptive ebook reader for the GNOME desktop and Phosh-based mobile devices,
backed by [Jellyfin](https://jellyfin.org). Built with GTK4 and libadwaita,
packaged as a Flatpak on top of the GNOME 50 SDK.

## Features

- Discover Jellyfin servers on the local network (UDP broadcast and mDNS)
  or enter a server URL manually, then sign in with username + password.
- Four browsing tabs once signed in: **Reading** (currently in-progress
  books, sorted by most recently opened), **Authors** (alphabetical by
  surname; tap an author to drill into their books in title order),
  **Stats** (reading-time totals, comparisons, streaks, most-read
  books), and **All** for the flat grid. Search filters every tab,
  case- and accent-insensitive.
- Library populates incrementally — the local cache paints first, then
  pages of remote metadata stream in (200 books at a time) so even
  thousand-book libraries stay responsive. Cover thumbnails prefetch
  in the background.
- Each book card sizes itself to its cover's natural aspect ratio
  (portrait, square, or landscape — no cropping or letterboxing) and
  carries a status badge: a checkmark for finished, a percentage for
  in-progress.
- Resume reading across devices: progress is stored locally in SQLite and
  pushed back to Jellyfin (`UserData.PlayedPercentage` plus a Stacks
  payload mirrored in `DisplayPreferences/stacks.annotations.<itemId>`).
- Reader handles EPUB 2 and EPUB 3, including fixed-layout EPUB 3 (the
  page is auto-scaled to fit its declared viewport). Linked CSS, inline
  `<style>` blocks, `xlink:href` SVG references and webfonts are
  preserved.
- Highlight passages, attach notes, and place bookmarks. Annotations are
  also synced through the same DisplayPreferences blob so other Stacks
  installations can pick them up.
- Long-press a word (or double-click on desktop) to look up a definition
  via Wiktionary or [DictionaryAPI.dev](https://dictionaryapi.dev/).
- Tracks how long you actually spend reading (focus- and visibility-
  gated, so background time doesn't count), surfacing today-vs-yesterday
  / this-month / streak / best-day stats in the Stats tab. Stored
  locally in SQLite; the storage shape is sync-ready for a future
  cross-device push.
- Adaptive UI down to 360 px wide for Phosh.
- Follow the system light/dark theme, or pin Stacks to light or dark in
  Preferences. Reader text styling, font, line-height and margins are
  configurable.

## How it was made

> ⚠️ **Honest disclosure**: Every line of code in this project was written
> by [Claude.ai](https://claude.ai) (Anthropic's AI assistant). I apologise
> in advance for the AI slop. Pull requests that fix the inevitable weird
> decisions are very welcome.

## Layout

```
stacks/
├── meson.build                 -- top-level Meson definition
├── meson_options.txt
├── build-aux/flatpak/          -- Flatpak manifest (GNOME 50 SDK)
├── data/                       -- desktop entry, metainfo, schema, icons,
│   ├── ui/                        UI XML, JS + CSS for the reader
│   ├── js/
│   ├── css/
│   └── icons/
├── po/                         -- translation infrastructure
└── src/                        -- Python source
    ├── stacks.in               -- entry script (configured by Meson)
    ├── application.py          -- AdwApplication
    ├── window.py
    ├── preferences.py
    ├── settings.py
    ├── jellyfin/               -- Jellyfin client + discovery
    ├── library/                -- local library, SQLite, sync, secrets
    ├── reader/                 -- EPUB parser
    ├── annotations/            -- note/bookmark UI helpers
    ├── dictionary/             -- definition lookups
    └── widgets/                -- login, library and reader views
```

## Building locally (without Flatpak)

You'll need GTK 4.14+, libadwaita 1.6+, WebKitGTK 6.0, PyGObject 3.50+ and
Python's `requests`, `zeroconf`, and `ebooklib` packages.

```sh
meson setup _build
meson compile -C _build
meson install -C _build
```

## Building the Flatpak

```sh
flatpak install --user org.gnome.Sdk//50 org.gnome.Platform//50

./build-all.sh                  # both arches
./build-all.sh --arch x86_64    # single arch
./build-all.sh --regen-deps     # regenerate python3-deps.json from requirements.txt first
./build-all.sh --install        # also installs the host-arch bundle (--user)
```

The Python dependencies are bundled via a generated
`build-aux/flatpak/python3-deps.json` (gitignored) produced by
`flatpak-pip-generator` from `requirements.txt`. `fix-flatpak-deps.py`
patches source tarballs into pre-built wheels so the build sandbox
doesn't need a Rust toolchain for `cryptography` etc.

## Notes on the sync protocol

Jellyfin doesn't expose a first-class API for arbitrary annotation
storage. Stacks therefore:

1. Uses `POST /Sessions/Playing/Progress` to update the "currently
   reading" indicator and `Users/{user}/Items/{item}/UserData` to keep
   `PlayedPercentage` in lockstep with the reader.
2. Uploads a JSON blob of highlights/bookmarks/notes to a custom
   `DisplayPreferences/stacks.annotations.<itemId>` namespace per book.
   Other Stacks clients can read it back and re-hydrate annotations.

If you need richer multi-user sync, swap `library/sync.py` for a custom
backend.

## Diagnosing a silent Flatpak failure

App stdout/stderr are not piped through `flatpak run`, so a crash in the
GUI looks like the app simply doing nothing. Two debugging hooks:

- The root logger mirrors to a rotating file at
  `~/.var/app/land.rob.stacks/data/stacks/stacks.log`. Run with
  `flatpak run --env=STACKS_PROFILE=development land.rob.stacks` to
  capture DEBUG-level output (including outgoing Jellyfin HTTP traffic).
- `--env=STACKS_DEBUG_AUTOOPEN=<item-id-prefix>` reproduces the
  open-book path without GTK pointer events: as soon as the library
  finishes its first paint, the first downloaded book whose item id
  starts with that prefix is clicked synthetically. Useful for
  bisecting reader regressions.

## License

GPL-3.0-or-later. See `COPYING`.
