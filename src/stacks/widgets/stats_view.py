"""Reading-time statistics view.

Aggregates rows from the local `reading_sessions` table into the at-a-glance
comparisons the user actually wants ("an hour today vs 30 minutes
yesterday"). Pure read-side: the live tracker writes; this only reads.

Designed so the visible totals always agree with the most recent flushed
session, even if the user has the reader open in another tab: the tracker
upserts every 15 s, and this view re-queries on tab activation.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Dict, Optional, Tuple

from gi.repository import Adw, GLib, Gtk

from ..library.models import LocalBook

log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/land/rob/stacks/ui/stats.ui")
class StacksStatsView(Adw.Bin):
    __gtype_name__ = "StacksStatsView"

    stats_stack: Gtk.Stack = Gtk.Template.Child()

    today_row: Adw.ActionRow = Gtk.Template.Child()
    yesterday_row: Adw.ActionRow = Gtk.Template.Child()
    week_row: Adw.ActionRow = Gtk.Template.Child()
    month_row: Adw.ActionRow = Gtk.Template.Child()
    all_time_row: Adw.ActionRow = Gtk.Template.Child()

    current_streak_row: Adw.ActionRow = Gtk.Template.Child()
    longest_streak_row: Adw.ActionRow = Gtk.Template.Child()
    best_day_row: Adw.ActionRow = Gtk.Template.Child()

    top_books_group: Adw.PreferencesGroup = Gtk.Template.Child()
    top_books_list: Gtk.ListBox = Gtk.Template.Child()
    recent_days_list: Gtk.ListBox = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.manager = window.library_manager

    def refresh(self) -> None:
        by_day = self.manager.reading_seconds_by_day()
        if not by_day:
            self.stats_stack.set_visible_child_name("empty")
            return
        self.stats_stack.set_visible_child_name("stats")

        today = date.today()
        yesterday = today - timedelta(days=1)
        today_s = by_day.get(today.isoformat(), 0.0)
        yesterday_s = by_day.get(yesterday.isoformat(), 0.0)

        today_subtitle = _format_duration(today_s)
        if yesterday_s > 0:
            today_subtitle += f" ({_format_delta(today_s - yesterday_s, 'yesterday')})"
        self.today_row.set_subtitle(today_subtitle)
        self.yesterday_row.set_subtitle(_format_duration(yesterday_s))

        week_total, week_avg = _window_total(by_day, today, days=7)
        self.week_row.set_subtitle(
            f"{_format_duration(week_total)} — avg {_format_duration(week_avg)}/day"
        )

        month_total, _ = _window_total(by_day, today, days=30)
        prior_month, _ = _window_total(by_day, today - timedelta(days=30), days=30)
        month_subtitle = _format_duration(month_total)
        if prior_month > 0:
            month_subtitle += (
                f" ({_format_delta(month_total - prior_month, 'prior 30 days')})"
            )
        elif month_total > 0:
            month_subtitle += " — your first 30 days of reading"
        self.month_row.set_subtitle(month_subtitle)

        self.all_time_row.set_subtitle(_format_duration(sum(by_day.values())))

        current, longest = _streaks(by_day, today)
        self.current_streak_row.set_subtitle(_format_days(current))
        self.longest_streak_row.set_subtitle(_format_days(longest))

        best_day, best_secs = _best_day(by_day)
        if best_day is not None:
            self.best_day_row.set_subtitle(
                f"{_format_duration(best_secs)} on {best_day.strftime('%a %b %-d, %Y')}"
            )
        else:
            self.best_day_row.set_subtitle("—")

        self._populate_top_books()
        self._populate_recent_days(by_day, today)

    # Internals --------------------------------------------------------------

    def _populate_top_books(self) -> None:
        _clear(self.top_books_list)
        sessions = self.manager.reading_sessions()
        if not sessions:
            self.top_books_group.set_visible(False)
            return
        totals: Dict[str, float] = {}
        for s in sessions:
            totals[s.book_id] = totals.get(s.book_id, 0.0) + s.active_seconds
        # Resolve titles via the local book store so we display something
        # meaningful even when a book was removed from the server.
        ordered = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:5]
        any_shown = False
        for book_id, secs in ordered:
            if secs <= 0:
                continue
            book: Optional[LocalBook] = self.manager.get_local_book(book_id)
            title = book.title if book else book_id
            subtitle = ", ".join(book.authors) if book and book.authors else ""
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(title),
                subtitle=GLib.markup_escape_text(subtitle) if subtitle else "",
            )
            duration_label = Gtk.Label(label=_format_duration(secs))
            duration_label.add_css_class("dim-label")
            row.add_suffix(duration_label)
            self.top_books_list.append(row)
            any_shown = True
        self.top_books_group.set_visible(any_shown)

    def _populate_recent_days(self, by_day: Dict[str, float], today: date) -> None:
        _clear(self.recent_days_list)
        peak = max(by_day.values(), default=0.0) or 1.0
        for offset in range(0, 14):
            day = today - timedelta(days=offset)
            secs = by_day.get(day.isoformat(), 0.0)
            if offset == 0:
                title_text = "Today"
            elif offset == 1:
                title_text = "Yesterday"
            else:
                title_text = day.strftime("%a %b %-d")
            row = Adw.ActionRow(title=title_text)
            if secs > 0:
                row.set_subtitle(_format_duration(secs))
                bar = Gtk.LevelBar(
                    min_value=0,
                    max_value=peak,
                    value=secs,
                    mode=Gtk.LevelBarMode.CONTINUOUS,
                    valign=Gtk.Align.CENTER,
                    width_request=140,
                )
                row.add_suffix(bar)
            else:
                row.set_subtitle("—")
            self.recent_days_list.append(row)


# Pure helpers ---------------------------------------------------------------


def _format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    minutes = int(round(seconds / 60))
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if minutes == 0:
        return f"{hours}h"
    return f"{hours}h {minutes}m"


def _format_delta(seconds: float, baseline: str) -> str:
    if abs(seconds) < 60:
        return f"about the same as {baseline}"
    if seconds > 0:
        return f"↑ {_format_duration(seconds)} more than {baseline}"
    return f"↓ {_format_duration(-seconds)} less than {baseline}"


def _format_days(count: int) -> str:
    if count == 0:
        return "—"
    if count == 1:
        return "1 day"
    return f"{count} days"


def _window_total(
    by_day: Dict[str, float], end_day: date, *, days: int
) -> Tuple[float, float]:
    total = 0.0
    for offset in range(days):
        day = end_day - timedelta(days=offset)
        total += by_day.get(day.isoformat(), 0.0)
    return total, total / days


def _streaks(by_day: Dict[str, float], today: date) -> Tuple[int, int]:
    """Return (current, longest) streaks of consecutive days with reading.

    Current streak counts today if there's reading today, otherwise picks up
    from yesterday so you don't lose the streak before midnight.
    """
    if not by_day:
        return 0, 0
    days_with_reading = {d for d, secs in by_day.items() if secs > 0}
    if not days_with_reading:
        return 0, 0

    current = 0
    cursor = today
    if cursor.isoformat() not in days_with_reading:
        cursor = today - timedelta(days=1)
    while cursor.isoformat() in days_with_reading:
        current += 1
        cursor -= timedelta(days=1)

    longest = 0
    sorted_days = sorted(date.fromisoformat(d) for d in days_with_reading)
    run = 0
    prev: Optional[date] = None
    for d in sorted_days:
        if prev is not None and (d - prev).days == 1:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        prev = d
    return current, longest


def _best_day(by_day: Dict[str, float]) -> Tuple[Optional[date], float]:
    best_iso, best_secs = None, 0.0
    for iso, secs in by_day.items():
        if secs > best_secs:
            best_iso, best_secs = iso, secs
    if best_iso is None:
        return None, 0.0
    return date.fromisoformat(best_iso), best_secs


def _clear(listbox: Gtk.ListBox) -> None:
    for child in list(listbox):
        listbox.remove(child)
