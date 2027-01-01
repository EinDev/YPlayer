#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
"""Lizenzangaben der Python-Pakete aus einer Lock-Datei - aus echten Metadaten.

    python tools/third_party_notices.py --lock requirements/build-linux-x86_64.txt --table
        Markdown-Tabelle (Paket, Lizenz, Projektseite) für THIRD_PARTY_LICENSES.md

    python tools/third_party_notices.py --lock requirements/build-linux-x86_64.txt --collect ZIEL
        kopiert die Lizenzdateien aller gebündelten Pakete nach ZIEL/<paket>-<version>/
        (dazu die Lizenz des Python-Interpreters) - für AppImage, Installer und ZIP

Gelesen wird ausschließlich, was die installierten Pakete selbst mitbringen
(``*.dist-info``: License-Expression, License, Classifier, Lizenzdateien). Das
Skript muss deshalb in der Umgebung laufen, in die die Lock-Datei installiert
wurde - beim Release also im Build-Venv. Ein Paket der Lock-Datei, das dort
fehlt oder keine Lizenzdatei mitbringt, ist ein Fehler (Exit-Status 1) und kein
stiller Ausfall: sonst würde ein Build ohne die nötigen Hinweise ausgeliefert.

Nur Standardbibliothek (läuft im Build-Venv ohne Zusatzpakete).
"""
import argparse
import importlib.metadata
import os
import re
import shutil
import sys
import sysconfig

# Reine Build- und Testwerkzeuge: Sie stehen in den Lock-Dateien, werden aber
# nicht in die Programme gebündelt (PyInstaller-Aufruf mit --exclude-module bzw.
# nie importiert). Der PyInstaller-Bootloader steckt zwar in jedem Build, seine
# Lizenz (GPL-2.0-or-later mit Ausnahme) verlangt dafür aber keinen Hinweis.
BUILD_ONLY = frozenset({
    "altgraph", "colorama", "iniconfig", "packaging", "pefile", "pluggy",
    "pygments", "pyinstaller", "pyinstaller-hooks-contrib", "pytest",
    "pywin32-ctypes", "setuptools",
})

_LICENSE_FILE = re.compile(r"(^|[\\/])(licen[cs]e|copying|notice|authors)[^\\/]*$", re.IGNORECASE)


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def read_lock(path):
    """Namen (normalisiert) und Versionen der exakt gepinnten Pakete einer Lock-Datei."""
    pins = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            match = re.match(r"^([A-Za-z0-9._-]+)==(\S+)", line)
            if match:
                pins[canonical(match[1])] = match[2]
    if not pins:
        sys.exit(f"{path}: keine gepinnten Pakete gefunden.")
    return pins


def installed():
    return {canonical(dist.metadata["Name"]): dist for dist in importlib.metadata.distributions()}


def license_of(dist):
    """Lizenzangabe eines Pakets: SPDX-Ausdruck, sonst License-Feld, sonst Classifier."""
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression.strip()
    text = (meta.get("License") or "").strip()
    # Manche Pakete legen den ganzen Lizenztext in das Feld - dann zählt der Classifier.
    if text and "\n" not in text and len(text) <= 80:
        return text
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return ", ".join(classifiers) or "unbekannt"


def homepage_of(dist):
    meta = dist.metadata
    urls = {}
    for entry in meta.get_all("Project-URL") or []:
        label, _, url = entry.partition(",")
        urls[label.strip().lower()] = url.strip()
    for label in ("source", "source code", "repository", "homepage", "github", "home"):
        if urls.get(label):
            return urls[label]
    return meta.get("Home-page") or next(iter(urls.values()), "")


def license_files(dist):
    return [f for f in dist.files or [] if ".dist-info" in str(f) and _LICENSE_FILE.search(str(f))]


def resolve(pins, include_build_only=False):
    """Liefert [(Name, Version, Distribution)] in Namensreihenfolge; bricht bei Lücken ab."""
    available = installed()
    result, problems = [], []
    for name, version in sorted(pins.items()):
        if name in BUILD_ONLY and not include_build_only:
            continue
        dist = available.get(name)
        if dist is None:
            problems.append(f"{name}=={version}: nicht installiert")
        elif dist.version != version:
            problems.append(f"{name}: installiert ist {dist.version}, die Lock-Datei verlangt {version}")
        else:
            result.append((name, version, dist))
    if problems:
        sys.exit("Diese Umgebung passt nicht zur Lock-Datei:\n  " + "\n  ".join(problems))
    return result


def print_table(pins):
    print("| Paket | Lizenz (laut Paket-Metadaten) | Projekt |")
    print("| --- | --- | --- |")
    for _name, _version, dist in resolve(pins):
        print(f"| {dist.metadata['Name']} | {license_of(dist)} | {homepage_of(dist)} |")


def collect(pins, target):
    os.makedirs(target, exist_ok=True)
    missing = []
    for name, version, dist in resolve(pins):
        files = license_files(dist)
        if not files:
            missing.append(f"{name}=={version}")
            continue
        folder = os.path.join(target, f"{name}-{version}")
        os.makedirs(folder, exist_ok=True)
        for entry in files:
            shutil.copyfile(dist.locate_file(entry), os.path.join(folder, os.path.basename(str(entry))))
    # Der Python-Interpreter samt Standardbibliothek steckt in jedem Build (PSF-2.0).
    for candidate in (
        os.path.join(sysconfig.get_path("stdlib"), "LICENSE.txt"),
        os.path.join(sys.base_prefix, "LICENSE.txt"),
        os.path.join(sys.base_prefix, "LICENSE"),
    ):
        if os.path.isfile(candidate):
            folder = os.path.join(target, "python-%d.%d.%d" % sys.version_info[:3])
            os.makedirs(folder, exist_ok=True)
            shutil.copyfile(candidate, os.path.join(folder, "LICENSE.txt"))
            break
    else:
        missing.append("Python (LICENSE.txt des Interpreters)")
    if missing:
        sys.exit("Keine Lizenzdatei gefunden für:\n  " + "\n  ".join(missing))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--lock", required=True, help="Lock-Datei (requirements/build-*.txt)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--table", action="store_true", help="Markdown-Tabelle ausgeben")
    mode.add_argument("--collect", metavar="ZIEL", help="Lizenzdateien nach ZIEL kopieren")
    args = parser.parse_args(argv)
    pins = read_lock(args.lock)
    if args.table:
        print_table(pins)
    else:
        collect(pins, args.collect)
    return 0


if __name__ == "__main__":
    sys.exit(main())
