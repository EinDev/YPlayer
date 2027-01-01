#!/usr/bin/env python3
"""Prüft von außen, dass ein pytest-Lauf vollständig war.

    YPLAYER_TEST_RUN_FILE=<datei> python -m pytest
    python tools/check_test_run.py <datei>

tests/conftest.py schreibt in die Datei aus YPLAYER_TEST_RUN_FILE einen Laufbericht: nach dem
Sammeln ``{"state": "running", "collected": N, ...}`` und am Ende der Sitzung
``{"state": "finished", "collected": N, "ran": N, "exitstatus": 0}``. Beendet irgendetwas den
pytest-Prozess mitten im Lauf - im schlimmsten Fall mit Status 0 -, bleibt der Bericht bei
"running" stehen oder fehlt ganz. Genau das lässt diesen Schritt scheitern; die CI ruft ihn
deshalb nach den Tests auf.

Nur Standardbibliothek. Rückgabewert 0 = vollständig, 1 = unvollständig oder unlesbar.
"""
import json
import sys


def check(report):
    """Liefert die Beanstandungen zu einem Laufbericht (leer = vollständiger Lauf)."""
    if not isinstance(report, dict):
        return ["der Laufbericht ist kein JSON-Objekt"]
    problems = []
    state, collected, ran = report.get("state"), report.get("collected"), report.get("ran")
    if state != "finished":
        problems.append(f"die Sitzung wurde nicht abgeschlossen (Stand: {state!r})")
    counts_ok = all(isinstance(n, int) and not isinstance(n, bool) for n in (collected, ran))
    if not counts_ok:
        problems.append(f"Testzahlen fehlen (gesammelt: {collected!r}, gelaufen: {ran!r})")
    elif collected < 1:
        problems.append("es wurde kein einziger Test gesammelt")
    elif ran != collected:
        problems.append(f"nur {ran} von {collected} gesammelten Tests sind gelaufen")
    if state == "finished" and report.get("exitstatus") != 0:
        problems.append(f"pytest endete mit Status {report.get('exitstatus')!r}")
    return problems


def main(argv):
    if len(argv) != 1:
        sys.exit(__doc__)
    try:
        with open(argv[0], encoding="utf-8") as handle:
            report = json.load(handle)
    except (OSError, ValueError) as e:
        print(f"FEHLER: Laufbericht {argv[0]} nicht lesbar ({type(e).__name__}: {e}) - "
              "ist pytest vorzeitig beendet worden?", file=sys.stderr)
        return 1
    problems = check(report)
    for problem in problems:
        print(f"FEHLER: unvollständiger Testlauf - {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"Testlauf vollständig: {report['ran']} von {report['collected']} Tests gelaufen.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
