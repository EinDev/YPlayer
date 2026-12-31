"""Windows-Starter ohne Konsolenfenster. Der eigentliche Code liegt in YPlayer.py."""
import os
import sys

# realpath statt abspath: der Starter darf verlinkt sein; YPlayer.py liegt
# neben dem Linkziel.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

# "YPlayer" wird immer zu YPlayer.py aufgelöst und nie zu dieser Datei: ".py"
# steht in der Suffix-Reihenfolge des Importsystems vor ".pyw", und die
# endungslose Datei "YPlayer" (Linux-Starter) ist für den Import unsichtbar -
# auch auf Dateisystemen ohne Unterscheidung von Groß-/Kleinschreibung.
from YPlayer import main  # noqa: E402

if __name__ == "__main__":
    main()
