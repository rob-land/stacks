"""Dictionary lookup helpers.

Two free sources:

* Wiktionary REST API ("/api/rest_v1/page/definition/<word>")
* dictionaryapi.dev (no API key required)

Both return JSON. We normalise to a small data class for the UI.
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional
from urllib.parse import quote
from urllib.request import Request, urlopen

from gi.repository import GLib

from ..settings import Settings

log = logging.getLogger(__name__)


@dataclass
class Sense:
    part_of_speech: str
    definitions: List[str] = field(default_factory=list)
    examples: List[str] = field(default_factory=list)


@dataclass
class Definition:
    word: str
    pronunciation: str
    senses: List[Sense]
    source: str
    source_url: str


def lookup_async(word: str, on_done: Callable[[Optional[Definition], Optional[Exception]], None]) -> None:
    settings = Settings.get_default()
    source = settings.dictionary_source

    def worker() -> None:
        try:
            if source == "wiktionary":
                result = _lookup_wiktionary(word)
            else:
                result = _lookup_dictionaryapi(word)
            GLib.idle_add(lambda: on_done(result, None))
        except Exception as exc:
            log.exception("Dictionary lookup failed")
            GLib.idle_add(lambda exc=exc: on_done(None, exc))

    threading.Thread(target=worker, daemon=True, name="finlit-dict").start()


def _http_get_json(url: str, timeout: float = 10) -> dict:
    req = Request(url, headers={"User-Agent": "Finlit/0.1 (+https://github.com/rob-land/finlit)"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _lookup_wiktionary(word: str) -> Definition:
    quoted = quote(word.lower())
    url = f"https://en.wiktionary.org/api/rest_v1/page/definition/{quoted}"
    payload = _http_get_json(url)
    senses: List[Sense] = []
    for entries in payload.values():
        for entry in entries:
            sense = Sense(part_of_speech=entry.get("partOfSpeech") or "")
            for d in entry.get("definitions") or []:
                text = _strip_html(d.get("definition") or "")
                if text:
                    sense.definitions.append(text)
                for ex in d.get("examples") or []:
                    sense.examples.append(_strip_html(ex))
            if sense.definitions:
                senses.append(sense)
        if senses:
            break
    if not senses:
        raise LookupError(f"No definition found for {word!r}")
    return Definition(
        word=word,
        pronunciation="",
        senses=senses,
        source="Wiktionary",
        source_url=f"https://en.wiktionary.org/wiki/{quoted}",
    )


def _lookup_dictionaryapi(word: str) -> Definition:
    quoted = quote(word.lower())
    url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{quoted}"
    payload = _http_get_json(url)
    if not isinstance(payload, list):
        raise LookupError(f"No definition found for {word!r}")
    entry = payload[0]
    pronunciation = ""
    for ph in entry.get("phonetics") or []:
        if ph.get("text"):
            pronunciation = ph["text"]
            break
    senses = []
    for meaning in entry.get("meanings") or []:
        sense = Sense(part_of_speech=meaning.get("partOfSpeech") or "")
        for d in meaning.get("definitions") or []:
            text = (d.get("definition") or "").strip()
            if text:
                sense.definitions.append(text)
            example = (d.get("example") or "").strip()
            if example:
                sense.examples.append(example)
        if sense.definitions:
            senses.append(sense)
    if not senses:
        raise LookupError(f"No definition found for {word!r}")
    return Definition(
        word=entry.get("word") or word,
        pronunciation=pronunciation,
        senses=senses,
        source="DictionaryAPI.dev",
        source_url=f"https://www.dictionaryapi.dev/?word={quoted}",
    )


import re

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return _TAG_RE.sub("", text).strip()
