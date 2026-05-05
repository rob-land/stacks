# Finlit

An adaptive ebook reader for the GNOME desktop and Phosh-based mobile devices,
backed by [Jellyfin](https://jellyfin.org). Built with GTK4 and libadwaita,
packaged as a Flatpak on top of the GNOME 50 SDK.

## Features

- Discover Jellyfin servers on the local network (UDP broadcast and mDNS)
  or enter a server URL manually, then sign in with username + password.
- Browse the books library from your Jellyfin server, search/filter, and
  download books for offline reading.
- Resume reading across devices: progress is stored locally in SQLite and
  pushed back to Jellyfin (`UserData.PlayedPercentage` plus a Finlit
  payload mirrored in `DisplayPreferences/finlit.annotations.<itemId>`).
- Highlight passages, attach notes, and place bookmarks. Annotations are
  also synced through the same DisplayPreferences blob so other Finlit
  installations can pick them up.
- Long-press a word (or double-click on desktop) to look up a definition
  via Wiktionary or [DictionaryAPI.dev](https://dictionaryapi.dev/).
- Adaptive UI down to 360 px wide for Phosh.
- Follow the system light/dark theme, or pin Finlit to light or dark in
  Preferences. Reader text styling, font, line-height and margins are
  configurable.

## Layout

```
finlit/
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
    ├── finlit.in               -- entry script (configured by Meson)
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
storage. Finlit therefore:

1. Uses `POST /Sessions/Playing/Progress` to update the "currently
   reading" indicator and `Users/{user}/Items/{item}/UserData` to keep
   `PlayedPercentage` in lockstep with the reader.
2. Uploads a JSON blob of highlights/bookmarks/notes to a custom
   `DisplayPreferences/finlit.annotations.<itemId>` namespace per book.
   Other Finlit clients can read it back and re-hydrate annotations.

If you need richer multi-user sync, swap `library/sync.py` for a custom
backend.

## License

GPL-3.0-or-later. See `COPYING`.
