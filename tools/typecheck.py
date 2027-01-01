#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
"""Statische Typprüfung von YPlayer.py mit mypy - für Linux *und* Windows.

    python tools/typecheck.py           prüfen (so läuft es auch in der CI)
    python tools/typecheck.py --sync    mypy-baseline.txt neu schreiben

mypy wertet ``sys.platform`` statisch aus und prüft je Lauf nur die Zweige
einer Plattform. Deshalb laufen hier zwei Durchgänge (linux, win32); beide
Ausgaben gehen gemeinsam durch ``mypy-baseline``, das die bekannten Altbefunde
aus ``mypy-baseline.txt`` herausfiltert. Gemeldet wird also nur, was neu ist -
oder was behoben wurde und deshalb aus der Baseline gestrichen werden muss.

Konfiguration: [tool.mypy] und [tool.mypy-baseline] in pyproject.toml.
"""
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLATFORMS = ("linux", "win32")


def run_mypy(platform):
    """Ausgabe eines mypy-Laufs; bricht ab, wenn mypy selbst scheitert."""
    proc = subprocess.run(
        [sys.executable, "-m", "mypy", "--platform", platform],
        cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    # 0 = keine Befunde, 1 = Befunde. Alles andere ist ein Absturz oder ein
    # Konfigurationsfehler und darf nicht als "keine Befunde" durchgehen.
    if proc.returncode not in (0, 1):
        sys.stderr.write(proc.stdout)
        sys.exit(f"mypy (--platform {platform}) ist mit Status {proc.returncode} gescheitert.")
    return proc.stdout


def main(argv):
    if argv not in ([], ["--sync"]):
        sys.exit(__doc__)
    output = "".join(run_mypy(platform) for platform in PLATFORMS)
    command = "sync" if argv else "filter"
    proc = subprocess.run(
        [sys.executable, "-m", "mypy_baseline", command],
        cwd=REPO_ROOT, input=output, text=True, encoding="utf-8",
    )
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
