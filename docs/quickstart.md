# Stacks — Quick start

An adaptive ebook reader for the GNOME desktop and Phosh-based
mobile devices (including the PineNote e-reader), backed by a
Jellyfin server. Sign in once, browse your library, download for
offline reading, read with annotations and dictionary lookups.

## Install

```bash
flatpak install --user rob-land land.rob.stacks
```

## First-time setup

Launch Stacks. The login view discovers Jellyfin servers on your
network (UDP broadcast on port 7359 + mDNS fallback). Pick yours,
then sign in:

- **Quick Connect** is the default — the server shows a 6-digit
  code, you confirm from another signed-in Jellyfin client.
- **Use password instead** for username + password if Quick
  Connect isn't enabled on your server.

After auth, the library view fetches your books. The first page
loads fast; the rest streams in as you scroll.

### Stay-signed-in on locked-keyring devices (PineNote, etc.)

Stacks uses libsecret for the Jellyfin token by default. If your
session has gnome-keyring running but the default collection is
**locked** (no GUI session to prompt-unlock, common on PineNote
in tty-spawned sessions), the libsecret store fails silently and
the token doesn't persist.

Stacks falls back to a 0600 JSON file at
`~/.var/app/land.rob.stacks/data/stacks/credentials.json` in
that case — so "stay signed in" works either way. Same
directory as the SQLite library cache; no worse than what's
already there.

## Daily use

### Library view

The main view shows your books in three tabs:

- **Reading** — books with progress, sorted by most-recently-
  opened.
- **All** — every book in your Jellyfin Books library.
- **Authors** — grouped by author for browsing.

Each tile shows cover art, title, author, and a progress bar.
Tap to open the detail page (description + read / download
actions) or long-press for a context menu (mark as read,
remove from device, etc.).

### Reading

The reader is HTML/CSS/JS inside a WebKitGTK 6 view — the
EPUB content renders as the publisher styled it, with Stacks
adding the chrome.

Two layout modes:

- **Continuous** (default) — chapter scrolls vertically.
  PageUp / PageDown / Space scroll one viewport at a time.
- **Paginated** — engaged when **E-Ink mode** is on. Chapter is
  laid out in CSS columns; one tap on the right edge advances
  one page, left edge goes back. Designed for the PineNote and
  other e-paper devices where smooth scroll is painful.

Page turns work via:

- Keyboard: Right / Space / PageDown forward; Left / Backspace
  / PageUp back.
- Edge tap: leftmost or rightmost ~18% of the viewport (min
  48px). Skipped when text is selected or the target is a link.
- Horizontal swipe: ≥60px swipes with horizontal-to-vertical
  ratio >1.5×.
- Toolbar Prev/Next buttons (also do single-page navigation,
  not whole-chapter jumps).

Cross-chapter rollover happens automatically; tapping forward
at the end of a chapter loads the next.

### E-ink mode

**Preferences → E-Ink mode** flips several behaviors:

- Pure `#fff`/`#000` palette (no grays that look bad on e-paper).
- `scroll-behavior: auto` (no smooth-scroll animations).
- Pagination (CSS columns instead of vertical scroll).
- Highlight colors collapse to bottom-border strokes (different
  patterns per color — solid / dashed / dotted / double).
- Caret hidden; selection-toolbar transition disabled.

PineNote users want this on. Desktop users probably don't.

### Annotations

- **Highlights** — select text → toolbar shows color picker.
  Four colors (yellow / green / blue / pink). Stored per book,
  per chapter.
- **Notes** — long-press a highlight to attach a written note.
- **Bookmarks** — tap the bookmark button in the reader toolbar
  to mark the current position. Bookmark list in the reader
  menu.

### Sync

Annotations sync back to Jellyfin via a clever-but-fragile
trick: Stacks stores its annotation JSON in the
`DisplayPreferences/stacks.annotations.<itemId>` API per book.
Reading progress goes through the standard
`UserData.PlayedPercentage` field.

The "abuse `DisplayPreferences` for arbitrary state" pattern
works because Jellyfin has no first-class API for per-book user
data beyond progress. If multi-user sync is important to you,
the sync engine in `src/stacks/library/sync.py` is the place
to swap for a real backend.

### Dictionary

Select a word in the reader → toolbar shows a Define button.
Lookups go to:

- **Wiktionary** by default (no API key needed).
- **DictionaryAPI.dev** as an alternative (no key needed).

Configurable in Preferences.

## Where things are kept

| What | Path |
| --- | --- |
| Library catalog + annotations + progress | SQLite at `~/.var/app/land.rob.stacks/data/stacks/stacks.db` |
| Downloaded EPUBs | `~/.var/app/land.rob.stacks/data/stacks/books/` |
| Cover cache | `~/.var/app/land.rob.stacks/cache/stacks/covers/` |
| Jellyfin token | libsecret (preferred) or credentials.json fallback (0600) |
| Logs | `~/.var/app/land.rob.stacks/data/stacks/stacks.log` |

## Notable limits

- **Jellyfin only**, no Plex / Calibre integration. The library
  abstraction lives in `src/stacks/library/`; swapping the
  backend is doable but not done.
- **EPUB only**, no PDF / mobi / FB2. WebKit can technically
  render some of those but the chapter / annotation model
  is EPUB-flavored.
- **No purchase flow** — Stacks reads what's in your Jellyfin
  library, doesn't buy or import from elsewhere. Use Calibre to
  manage your library; Jellyfin to serve it.
- **Annotation conflict resolution** is "last write wins" by
  timestamp. Editing the same highlight on two devices
  simultaneously is rare; if it happens, the last sync wins.
- **No TTS** (text-to-speech). Worth doing on a phone for
  hands-free reading — not built.
- **PDF rendering** would need a PDF backend (poppler, mupdf,
  pypdfium2). On the roadmap.

## Reading on the PineNote specifically

A few PineNote-specific notes:

- E-Ink mode (above) is what makes this useful.
- The PineNote's USB-C stylus works as touch input for
  selection / highlighting.
- The default brightness is the screen's reflectivity, not the
  backlight — adjust the PineNote backlight from Phosh's quick
  settings.
- Battery life with Stacks reading EPUBs: many hours. The
  WebKit view is the main cost; e-paper refresh is essentially
  free.
- If the screen flashes too much, the PineNote's e-ink controller
  can be tuned for less aggressive refresh in postmarketOS /
  manjaro-arm settings — that's a device-level config, not
  Stacks's.
