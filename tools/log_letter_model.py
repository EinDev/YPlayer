#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
"""Erzeugt die Tabellen _LOG_LM_* für die Schwärzung in YPlayer.py.

Die Schwärzung muss ohne Schlüsselwort davor entscheiden, ob ein Abschnitt wie
"QThreadPoolThread" ein Bezeichner ist oder wie "hJ8kLmN0pQrStUvW" ein Zufallswert
(Cookie, Token). Dafür vergleicht sie zwei einfache Modelle Zeichen für Zeichen:
"Bezeichner" (Häufigkeiten aus echten Quelltexten) gegen "gleichverteilter Zufall"
über dem Base64-Alphabet. Die Tabellen enthalten je Übergang log2 des
Wahrscheinlichkeitsverhältnisses, gerundet und auf -5 … 4 begrenzt, als Ziffer
(Wert + 5):

  START  Buchstabe am Wortanfang (26 Einträge)
  PAIRS  Buchstabe nach Buchstabe innerhalb eines Worts (26 x 26, ohne Groß/Klein)
  CLASS  Zeichenklasse nach Zeichenklasse: klein, groß, Ziffer, Trenner (4 x 4)

Aufruf:  python tools/log_letter_model.py VERZEICHNIS_ODER_DATEI …
Als Quelle dienten die Standardbibliothek von Python 3.11, die Typdateien von
PyQt6, yt-dlp sowie YPlayer.py und README.md (Bezeichner und deutsche Kommentare).
Die Ausgabe ist von den Quellen abhängig; die Tabellen in YPlayer.py werden nur
bewusst ersetzt (tests/test_security_logging.py prüft Trennschärfe und Beispiele).
"""
import collections
import math
import re
import sys
from pathlib import Path

LETTERS = "abcdefghijklmnopqrstuvwxyz"
RANDOM_CLASS = (26 / 64, 26 / 64, 10 / 64, 2 / 64)      # Base64 (URL-Form): klein, groß, Ziffer, "_-"


def _digit(value):
    return "0123456789"[max(-5, min(4, round(value))) + 5]


def _char_class(ch):
    return 0 if ch.islower() else 1 if ch.isupper() else 2 if ch.isdigit() else 3


def build(paths):
    words: collections.Counter[str] = collections.Counter()
    atoms: collections.Counter[str] = collections.Counter()
    files = []
    for path in map(Path, paths):
        files.extend(sorted(p for p in path.rglob("*") if p.suffix in (".py", ".pyi", ".md")) if path.is_dir() else [path])
    for file in files:
        try:
            text = file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for word in re.findall(r"[A-Z]?[a-z]{2,}", text):
            words[word.lower()] += 1
        for atom in re.findall(r"[A-Za-z0-9_+-]{8,}", text):
            atoms[atom.strip("_-+")] += 1
    first: collections.Counter[str] = collections.Counter()
    single: collections.Counter[str] = collections.Counter()
    pairs: collections.Counter[str] = collections.Counter()
    for word, count in words.items():
        if count < 3:
            continue                    # Einzelfunde sind oft Testvektoren (Base64), keine Wörter
        count = min(count, 50)
        first[word[0]] += count
        for i in range(len(word) - 1):
            pairs[word[i:i + 2]] += count
            single[word[i]] += count
    total = sum(first.values())
    start = "".join(_digit(math.log2((first[a] + 0.5) / (total + 13) * 26)) for a in LETTERS)
    table = "".join(_digit(math.log2((pairs[a + b] + 0.5) / (single[a] + 13) * 26)) for a in LETTERS for b in LETTERS)
    moves: collections.Counter[tuple[int, int]] = collections.Counter()
    origin: collections.Counter[int] = collections.Counter()
    for atom, count in atoms.items():
        if count < 2 or len(atom) < 8:
            continue
        for i in range(1, len(atom)):
            moves[_char_class(atom[i - 1]), _char_class(atom[i])] += 1
            origin[_char_class(atom[i - 1])] += 1
    classes = "".join(_digit(math.log2((moves[i, j] + 0.5) / (origin[i] + 2) / RANDOM_CLASS[j])) for i in range(4) for j in range(4))
    return start, classes, table


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    start, classes, table = build(argv[1:])
    print(f'_LOG_LM_START = "{start}"')
    print(f'_LOG_LM_CLASS = "{classes}"')
    print("_LOG_LM_PAIRS = (")
    for i in range(0, len(table), 104):
        print(f'    "{table[i:i + 104]}"')
    print(")")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
