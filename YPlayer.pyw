"""Windows-Starter ohne Konsolenfenster. Der eigentliche Code liegt in YPlayer.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from YPlayer import main  # noqa: E402  (lädt YPlayer.py aus demselben Ordner)

if __name__ == "__main__":
    main()
