"""Einzelbefunde aus Durchsichten: tote Konstanten, lange Zeichenketten, Cookie-Domain,
Ausnahmetexte in Tracebacks, lange Benutzernamen, Dialoge nach dem Schließen.

Kein Netzwerk, kein echtes Home, kein Schlüsselbund, kein Discord.
"""
import io
import logging
import random
import re
import sys
import time
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
R = "[geschwärzt]"
M = "[…]"
P = "  | "


# ---------------------------------------------------------------------------
# Tote Konstanten
# ---------------------------------------------------------------------------
def test_dead_constants_are_gone(yp):
    # Jede nicht leere, fertige Cache-Datei zählt (unfertige heißen *.part): die alte Mindestgröße
    # wurde nirgends mehr benutzt. Der Venv-Interpreter wird in _venv_python_for_reexec bestimmt.
    assert not hasattr(yp, "MIN_CACHED_AUDIO_BYTES")
    assert not hasattr(yp, "VENV_PYTHON")


def test_tiny_finished_cache_file_is_a_hit(yp, monkeypatch, tmp_path):
    monkeypatch.setattr(yp, "CACHE_AUDIO", tmp_path)
    track_id = "dQw4w9WgXcQ"
    path = tmp_path / f"{track_id}.webm"
    path.write_bytes(b"")
    assert yp.get_cached_audio_path(track_id) is None
    path.write_bytes(b"x")
    assert yp.get_cached_audio_path(track_id) == str(path)


def test_every_module_constant_is_used(yp):
    """Eine Konstante, die nur noch an ihrer Definition vorkommt, ist toter Code."""
    source = (REPO_ROOT / "YPlayer.py").read_text(encoding="utf-8")
    names = dict.fromkeys(re.findall(r"^(_?[A-Z][A-Z0-9_]+)\s*(?::[^=\n]+)?=", source, flags=re.M))
    assert len(names) > 150
    unused = [name for name in names
              if len(re.findall(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", source)) < 2]
    assert unused == []


# ---------------------------------------------------------------------------
# _mask_quoted: beliebig lange Zeichenketten, lineare Laufzeit
# ---------------------------------------------------------------------------
def test_overlong_quoted_content_is_masked(yp):
    title = "mein geheimer titel " * 20              # 400 Zeichen
    assert yp._mask_quoted(f"Fehler bei '{title}' Ende") == f"Fehler bei '{M}' Ende"
    assert yp._mask_quoted(f'Fehler bei "{title}" Ende') == f'Fehler bei "{M}" Ende'
    assert yp.log_exc(ValueError(f"Fehler bei '{title}' Ende")) == f"ValueError: Fehler bei '{M}' Ende"
    huge = "wort " * 4000
    assert yp._mask_quoted(f"a '{huge}' b '{huge}' c") == f"a '{M}' b '{M}' c"


def test_quoted_content_limit_for_readable_values_is_inclusive(yp):
    assert yp._LOG_QUOTED_SAFE_MAX == 300
    # Pfade, Bezeichner und Zahlen bleiben lesbar - aber nur bis zur Grenze
    path300 = "/" + "p" * 299
    assert yp._mask_quoted(f"Datei '{path300}' fehlt") == f"Datei '{path300}' fehlt"
    assert yp._mask_quoted(f"Datei '{path300}p' fehlt") == f"Datei '{M}' fehlt"
    marker = R + "x" * 400
    assert yp._mask_quoted(f"Wert '{marker}'") == f"Wert '{M}'"


@pytest.mark.parametrize("text, expected", [
    ("ohne", "ohne"), ("you've got 'mein titel'", f"you've got '{M}'"),
    ("'a b'c 'd e'", f"'a b'c '{M}'"),                   # Buchstabe hinter dem Abschluss: kein Abschluss
    ("'offen bis zum ende", "'offen bis zum ende"),
    ("'zeile\n ende' 'x y'", f"'zeile\n ende' '{M}'"),   # kein Inhalt über Zeilen hinweg
    ("'a \\' b' c", f"'{M}' c"), ("'a b\\", "'a b\\"), ("'a b\\\n' 'c d'", f"'a b\\\n' '{M}'"),
    ("\\'a b' 'c d'", f"\\'a b' '{M}'"),                 # Rückstrich davor: kein Anfang
    ("'ein \"zitat\" drin'", f"'{M}'"), ("\"ein 'zitat' drin\"", f'"{M}"'),
    ("'' \"\" 'videoId' '42' '~/x y'", "'' \"\" 'videoId' '42' '~/x y'"),
    ("'a b' \"c d\" 'e f'", f"'{M}' \"{M}\" '{M}'"),
])
def test_quote_scanner_rules(yp, text, expected):
    assert yp._mask_quoted(text) == expected


def test_quote_scanner_matches_the_former_pattern_on_short_contents(yp):
    """Bis 300 Zeichen Inhalt verhält sich der Durchlauf von Hand exakt wie das frühere Muster."""
    former = re.compile(r"(?<![\w\\])(['\"])((?:(?!\1)[^\\\n]|\\.){0,300})\1(?!\w)")

    def reference(text, identifiers):
        def replace(match):
            if yp._log_quoted_is_safe(match.group(2), identifiers):
                return match.group(0)
            return f"{match.group(1)}{M}{match.group(1)}"
        return former.sub(replace, text)

    rng = random.Random(20270101)
    alphabet = ["'", '"', "\\", " ", "\n", "a", "b", "A", "1", "_", ".", "/", "ä"]
    for _ in range(20000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
        identifiers = rng.random() < 0.5
        assert yp._mask_quoted(text, identifiers) == reference(text, identifiers), repr(text)


@pytest.mark.parametrize("unit", [
    "'", '"', "'a ", "'\\'", "\\\\'", "' \" ", "'a'b", "\"a 'b ", "'a\\", "'a\n", "' ' x", "'x y' ",
])
def test_quote_scanner_runtime_is_linear(yp, unit):
    """Feindliche Eingaben: die Zeit wächst mit der Länge, nicht mit ihrem Quadrat."""
    def measure(count):
        text = unit * count
        best = float("inf")
        for _ in range(3):
            started = time.perf_counter()
            yp._mask_quoted(text)
            best = min(best, time.perf_counter() - started)
        return best

    small, large = measure(5_000), measure(80_000)
    assert large < 2.0, f"{large:.2f} s für {80_000 * len(unit)} Zeichen"
    # 16-fache Länge: linear wäre Faktor 16, quadratisch 256
    assert large < max(small, 0.002) * 80, (small, large)


def test_key_error_with_a_whole_sentence_keeps_its_diagnosis(yp):
    """ytmusicapi meldet ganze Sätze als KeyError - deren repr() steht komplett in Anführungszeichen."""
    response = {"title": "Max Mustermanns Mix", "items": [{"videoId": "dQw4w9WgXcQ"}] * 20}
    exc = KeyError(f"Unable to find 'musicShelfRenderer' using path ['contents', 'x'] on {response!r}, exception: 'x'")
    assert len(str(exc)) > 302
    assert yp.log_exc(exc) == "KeyError: Unable to find 'musicShelfRenderer' using path…"
    # ein Satz mit Titeln darin: die inneren Zeichenketten werden einzeln maskiert
    sentence = KeyError("Titel 'Mein geheimer Titel' fehlt in der Antwort " + "und so weiter " * 25)
    text = yp.log_exc(sentence)
    assert text.startswith(f"KeyError: Titel '{M}' fehlt in der Antwort und so weiter") and "geheimer" not in text
    # ein einzelner langer Schlüssel (ohne Zeichenketten oder Strukturen darin) bleibt maskiert
    assert yp.log_exc(KeyError("mein geheimer titel " * 20)) == f"KeyError: '{M}'"
    assert yp.log_exc(KeyError("mein titel")) == f"KeyError: '{M}'"
    # bis zur Grenze ist auch ein zusammengesetzter Text ein Schlüssel; andere Ausnahmen kennen die Regel nicht
    short = "Titel 'a b' " + "x" * 288
    assert len(short) == 300 and yp.log_exc(KeyError(short)) == f'KeyError: "{M}"'
    assert yp.log_exc(KeyError(short + "y")).startswith(f"KeyError: Titel '{M}' xxx")
    quoted = '"' + "Titel 'a b' " + "x" * 300 + '"'
    assert yp._log_exception_text("ValueError", quoted) == f'"{M}"'
    assert yp._log_exception_text("pkg.KeyError", quoted).startswith(f"Titel '{M}' xxx")


# ---------------------------------------------------------------------------
# Cookie-Domain
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("domain, expected", [
    (".youtube.com", True), (".music.youtube.com", True), ("music.youtube.com", True),
    # leere Abschnitte: keine gültige Domain, also auch kein Treffer
    ("..youtube.com", False), ("...youtube.com", False), ("..music.youtube.com", False),
    (".youtube..com", False), (".music..youtube.com", False), (".youtube.com.", False),
    (".", False), ("..", False), ("music.youtube.com.", False), (".music.youtube.com.", False),
])
def test_cookie_domain_with_empty_labels_never_matches(yp, domain, expected):
    cookie = types.SimpleNamespace(name="SID", value="x", domain=domain, path="/", secure=True, expires=None)
    assert yp._cookie_matches_ytmusic(cookie) is expected


# ---------------------------------------------------------------------------
# Benutzername im Home-Pfad: auch ein sehr langer verschwindet ganz
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("length", [1, 64, 65, 66, 200, 255, 256, 1000])
def test_long_user_name_in_home_path_is_replaced_completely(yp, length):
    name = ("erika" * 250)[:length]
    for root in ("/home/", "/Users/"):
        assert yp.redact_log_text(f"Datei {root}{name}/Musik/x.webm fehlt") == f"Datei {root}[Benutzer]/Musik/x.webm fehlt"
        assert yp.redact_log_text(f"Datei {root}{name}") == f"Datei {root}[Benutzer]"
    for root, sep in (("C:\\Users\\", "\\"), ("c:/users/", "/")):
        assert yp.redact_log_text(f"Datei {root}{name}{sep}Musik fehlt") == f"Datei {root}[Benutzer]{sep}Musik fehlt"
        assert yp.redact_log_text(f"Datei {root}{name}") == f"Datei {root}[Benutzer]"


@pytest.mark.parametrize("length, whole", [(64, True), (65, True), (255, True), (256, False)])
def test_windows_user_name_with_spaces_up_to_a_file_name_length(yp, length, whole):
    name = ("Erika Muster " * 30)[:length - 1] + "x"
    text = yp._redact_core(f"C:\\Users\\{name}\\Musik")[0]
    if whole:
        assert text == "C:\\Users\\[Benutzer]\\Musik"
    else:
        # länger als jeder Dateiname: ersetzt wird bis zum ersten Leerzeichen
        assert text.startswith("C:\\Users\\[Benutzer] Muster ")


def test_home_patterns_stay_fast_on_hostile_input(yp):
    for text in ("/home/" * 150_000, "/home/" + "a" * 900_000, "C:\\Users\\" * 100_000,
                 ("C:\\Users\\" + "a b " * 300) * 800):
        started = time.perf_counter()
        for chunk in yp._log_chunks(text):
            yp._LOG_POSIX_HOME_RE.sub(r"\1[Benutzer]", chunk)
            yp._LOG_WINDOWS_HOME_RE.sub(r"\1[Benutzer]", chunk)
        assert time.perf_counter() - started < 3.0
    started = time.perf_counter()
    yp.redact_log_text("/home/" + "a" * 900_000)
    assert time.perf_counter() - started < 3.0


# ---------------------------------------------------------------------------
# Tracebacks: was Ausnahmetext ist, entscheidet nicht dessen Aussehen
# ---------------------------------------------------------------------------
def _raised(exc):
    try:
        raise exc
    except BaseException as caught:
        return caught


def _filtered(yp, exc):
    record = logging.LogRecord("yplayer", logging.ERROR, __file__, 1, "kaputt", None,
                               (type(exc), exc, exc.__traceback__))
    assert yp.RedactingFilter().filter(record) is True
    assert record.exc_info is None
    return record.exc_text.split("\n")


CRAFTED = (
    "harmlos\n"
    '  File "x.py", line 1, in f\n'
    "    titel = 'Mein geheimer Titel'\n"
    "\n"
    "The above exception was the direct cause of the following exception:\n"
    "\n"
    "Traceback (most recent call last):\n"
    '  File "y.py", line 2, in g\n'
    "    name = 'Erika Mustermann'\n"
    "KeyError: 'noch ein Titel'"
)


def test_crafted_exception_text_cannot_pose_as_frames(yp):
    """Ein Ausnahmetext mit "  File …", Leerzeilen und einem ganzen Traceback bleibt Ausnahmetext."""
    lines = _filtered(yp, _raised(ValueError(CRAFTED)))
    assert lines[0] == P + "Traceback (most recent call last):"
    assert lines[1].startswith(P + '  File "') and lines[1].endswith(", in _raised")
    assert lines[2] == P + "    raise exc"
    # Ausnahmezeile und höchstens drei Folgezeilen, alle maskiert; der Rest entfällt
    assert lines[3:] == [
        P + "ValueError: harmlos",
        P + '  File "x.py", line 1, in f',
        P + f"    titel = '{M}'",
        P,
    ]
    text = "\n".join(lines)
    for private in ("geheimer", "Erika", "Mustermann", "noch ein Titel"):
        assert private not in text


def test_uncaught_exception_on_stderr_uses_the_same_rule(yp, monkeypatch):
    exc = _raised(ValueError(CRAFTED))
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)
    yp._eprint_traceback(type(exc), exc, exc.__traceback__, "Kopf:\n")
    out = stream.getvalue()
    assert out.startswith("Kopf:\n" + P + "Traceback (most recent call last):\n")
    assert out.endswith(P + "ValueError: harmlos\n" + P + '  File "x.py", line 1, in f\n'
                        + P + f"    titel = '{M}'\n" + P + "\n")
    assert "geheimer" not in out and "Erika" not in out


def test_chained_exceptions_notes_and_source_lines(yp):
    try:
        try:
            raise KeyError("mein titel")
        except KeyError as cause:
            wert = {"schluessel": "aus dem quelltext"}      # noqa: F841 - Quelltextzeile mit Zeichenkette
            raise RuntimeError("Titel 'a b' fehlt") from cause
    except RuntimeError as error:
        error.add_note("Notiz 'c d'")
        error.add_note("zweite\nmehrzeilige 'e f' Notiz")
        error.add_note("vierte Folgezeile entfällt")
        lines = _filtered(yp, error)
    assert lines[0] == P + "Traceback (most recent call last):"
    assert lines[2] == P + '    raise KeyError("mein titel")'            # Quelltext ist öffentlich und bleibt
    assert lines[3:7] == [
        P + f"KeyError: '{M}'", P, P + "The above exception was the direct cause of the following exception:", P]
    assert lines[7] == P + "Traceback (most recent call last):"
    assert lines[9] == P + "    raise RuntimeError(\"Titel 'a b' fehlt\") from cause"
    assert lines[10:] == [
        P + f"RuntimeError: Titel '{M}' fehlt", P + f"Notiz '{M}'", P + "zweite", P + f"mehrzeilige '{M}' Notiz"]


def test_exception_group_members_are_masked_inside_their_frame(yp):
    group = _raised(ExceptionGroup("gruppe 'x y'", [
        ValueError("wert 'p q'\n  File \"z.py\", line 1\n    geheim = 'r s'"), KeyError("k l")]))
    lines = _filtered(yp, group)
    assert lines[0] == P + "  + Exception Group Traceback (most recent call last):"
    assert lines[1].startswith(P + '  |   File "')
    tail = lines[lines.index(P + f"  | ExceptionGroup: gruppe '{M}' (2 sub-exceptions)"):]
    assert tail == [
        P + f"  | ExceptionGroup: gruppe '{M}' (2 sub-exceptions)",
        P + "  +-+---------------- 1 ----------------",
        P + f"    | ValueError: wert '{M}'",
        P + '    |   File "z.py", line 1',
        P + f"    |     geheim = '{M}'",
        P + "    +---------------- 2 ----------------",
        P + f"    | KeyError: '{M}'",
        P + "    +------------------------------------",
    ]


BROKEN_SOURCE = "x = 'geheimer titel' +"
BROKEN_NAME = "<daten von erika>"


def test_syntax_error_source_counts_as_exception_text(yp):
    """Der "Quelltext" eines SyntaxError stammt aus Daten (eval, JSON, Konfiguration), nicht aus dem Programm."""
    try:
        compile(BROKEN_SOURCE, BROKEN_NAME, "exec")
    except SyntaxError as error:
        lines = _filtered(yp, error)
    text = "\n".join(lines)
    assert "geheimer" not in text and "erika" not in text
    assert lines[-1] == P + "SyntaxError: invalid syntax"
    assert P + f"    x = '{M}' +" in lines and P + f'  File "{M}", line 1' in lines


def test_wrapped_secret_in_an_exception_text_is_still_redacted(yp):
    """Die Schwärzung sieht den Ausnahmetext am Stück: ein umbrochener Wert bleibt erkennbar."""
    lines = _filtered(yp, _raised(RuntimeError("Anfrage abgelehnt, token=abc1XYZ9def\nqR7tUv2WxYz0\nEnde der Meldung")))
    assert lines[-2:] == [P + f"RuntimeError: Anfrage abgelehnt, token={R}", P + "Ende der Meldung"]


def test_mark_inside_an_exception_text_only_masks_more(yp):
    mark = yp._LOG_TB_MARK
    assert mark == "\x00yplayer-text\x00"
    lines = _filtered(yp, _raised(ValueError(f"eins {mark}zwei 'a b'\n{mark}{mark}drei 'c d'")))
    assert lines[-2:] == [P + f"ValueError: eins zwei '{M}'", P + f"drei '{M}'"]
    assert all("\x00" not in line and "yplayer-text" not in line for line in lines)


def test_filter_formats_the_exception_itself_and_marks_its_text(yp, monkeypatch):
    """Der Filter nimmt den markierten Traceback - nicht den fertigen Text des Formatierers."""
    calls = []
    real = yp._format_exception_marked

    def spy(exc_type, exc, tb):
        text = real(exc_type, exc, tb)
        calls.append(text)
        return text

    def forbidden(exc_info):
        raise AssertionError("der Formatierer von logging wird nur im Notfall benutzt")

    monkeypatch.setattr(yp, "_format_exception_marked", spy)
    monkeypatch.setattr(yp.RedactingFilter._formatter, "formatException", forbidden)
    lines = _filtered(yp, _raised(ValueError("eins 'a b'\nzwei")))
    (text,) = calls
    mark = yp._LOG_TB_MARK
    assert text.endswith(f"\n{mark}ValueError: eins 'a b'\n{mark}zwei")
    assert text.count(mark) == 2 and text.startswith("Traceback (most recent call last):\n  File ")
    assert lines[-2:] == [P + f"ValueError: eins '{M}'", P + "zwei"]


def test_marked_format_equals_the_standard_format_without_marks(yp):
    import traceback

    try:
        try:
            raise KeyError("a")
        except KeyError:
            raise ValueError("b\nc") from None
    except ValueError as error:
        error.add_note("d")
        marked = yp._format_exception_marked(type(error), error, error.__traceback__)
        plain = "".join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip("\n")
    assert marked.replace(yp._LOG_TB_MARK, "") == plain
    assert [line for line in marked.split("\n") if yp._LOG_TB_MARK in line] == [
        yp._LOG_TB_MARK + line for line in ("ValueError: b", "c", "d")]


def test_filter_falls_back_to_strict_text_reading(yp, monkeypatch):
    def broken(exc_type, exc, tb):
        raise RuntimeError("kein markierter Traceback")

    monkeypatch.setattr(yp, "_format_exception_marked", broken)
    lines = _filtered(yp, _raised(ValueError("harmlos\n  File \"x.py\", line 1, in f\n    titel = 'Mein Titel'")))
    assert lines[-3:] == [P + "ValueError: harmlos", P + '  File "x.py", line 1, in f', P + f"    titel = '{M}'"]


@pytest.mark.parametrize("text, expected", [
    # Rahmenzeilen gibt es nur unter einer Kopfzeile
    ("Traceback (most recent call last):\n  File \"a.py\", line 1, in f\n    x = 'a b'\nKeyError: 'a b'",
     ["Traceback (most recent call last):", '  File "a.py", line 1, in f', "    x = 'a b'", f"KeyError: '{M}'"]),
    ("Stack (most recent call last):\n  File \"a.py\", line 1, in f\n    x = 'a b'",
     ["Stack (most recent call last):", '  File "a.py", line 1, in f', "    x = 'a b'"]),
    # ... nicht mitten im Ausnahmetext, nicht nach einer Leerzeile und nicht ohne Kopfzeile
    ("KeyError: x\n  File \"a.py\", line 1, in f\n    x = 'a b'",
     ["KeyError: x", '  File "a.py", line 1, in f', f"    x = '{M}'"]),
    ("KeyError: x\n\n  eingerückt 'a b'\n    weiter 'c d'",
     ["KeyError: x", "", f"  eingerückt '{M}'", f"    weiter '{M}'"]),
    ("  File \"mein titel.py\", line 1, in f\n    x = 'a b'", [f'  File "{M}", line 1, in f', f"    x = '{M}'"]),
    ("\tTab 'a b'", [f"\\tTab '{M}'"]),
    # Nach der ersten nicht eingerückten Zeile unter den Rahmen ist alles Ausnahmetext
    ("Traceback (most recent call last):\n  File \"a.py\", line 1, in f\nKeyError: x\n  File \"b.py\"\n    y = 'c d'",
     ["Traceback (most recent call last):", '  File "a.py", line 1, in f', "KeyError: x", '  File "b.py"',
      f"    y = '{M}'"]),
    # Eine feste Zeile ohne "Traceback"-Kopf eröffnet keine Rahmen
    ("During handling of the above exception, another exception occurred:\n  x 'a b'",
     ["During handling of the above exception, another exception occurred:", f"  x '{M}'"]),
])
def test_text_without_marks_is_read_strictly(yp, text, expected):
    assert yp._redact_traceback(text).split("\n") == [P + line for line in expected]


def test_traceback_is_bounded_and_says_so(yp):
    lines = _filtered(yp, _raised(ValueError("wort " * 30000)))
    assert lines[-1] == P + "… [gekürzt]"
    assert lines[-2].startswith(P + "ValueError: wort wort") and lines[-2].endswith("…")
    assert sum(len(line) for line in lines) < 1000
    text = "Traceback (most recent call last):\n" + "\n".join(f'  File "a{i}.py", line 1, in f' for i in range(2000))
    out = yp._redact_traceback(text)
    assert len(out) <= yp.LOG_TEXT_MAX_LEN * 1.3 and out.endswith("\n" + P + "… [gekürzt]")
    started = time.perf_counter()
    yp._redact_traceback("KeyError: " + "'a b' " * 400_000)
    yp._redact_traceback("\n".join(["x 'a b'"] * 400_000))
    assert time.perf_counter() - started < 5.0


# ---------------------------------------------------------------------------
# Kein Dialog mehr, wenn das Fenster geschlossen wird
# ---------------------------------------------------------------------------
@pytest.fixture
def no_exec(yp, monkeypatch):
    shown = []
    monkeypatch.setattr(yp.QMessageBox, "exec", lambda box: shown.append(box.text()) or 0)
    return shown


def test_message_box_is_skipped_for_a_closing_window(yp, window, no_exec):
    buttons = yp.QMessageBox.StandardButton
    assert yp.message_warning(window, "Titel", "vor dem Schließen") == buttons.NoButton
    assert no_exec == ["vor dem Schließen"]
    window.close()
    assert yp.message_warning(window, "Titel", "danach") == buttons.NoButton
    assert yp.message_information(window, "Titel", "danach") == buttons.NoButton
    # eine Frage wird mit ihrer (vorsichtigen) Vorgabe beantwortet
    assert yp.message_question(window, "Titel", "Wirklich löschen?") == buttons.No
    assert yp.message_question(window, "Titel", "Weiter?", default=buttons.Yes) == buttons.Yes
    assert no_exec == ["vor dem Schließen"]
    # ohne Fenster (oder mit einem, das nichts vom Schließen weiß) bleibt alles beim Alten
    yp.message_warning(None, "Titel", "ohne Fenster")
    assert no_exec == ["vor dem Schließen", "ohne Fenster"]


@pytest.mark.parametrize("marker", [None, False, 0, "", 1, "ja"])
def test_only_a_really_closing_parent_suppresses_the_dialog(yp, qapp, no_exec, marker):
    from PyQt6.QtWidgets import QWidget

    parent = QWidget()
    try:
        parent._closing = marker
        yp.message_warning(parent, "Titel", "sichtbar")
        assert no_exec == ["sichtbar"]
    finally:
        parent.deleteLater()


@pytest.mark.parametrize("success", [True, False])
def test_google_login_result_after_close_does_nothing(yp, window, monkeypatch, success):
    """Das Ergebnis der Anmeldung trifft ein, nachdem das Fenster geschlossen wurde."""
    calls = []
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: calls.append("build") or object())
    monkeypatch.setattr(yp, "message_information", lambda *args: calls.append("information"))
    monkeypatch.setattr(yp, "message_warning", lambda *args: calls.append("warning"))
    monkeypatch.setattr(yp, "save_json", lambda *args: calls.append("save"))
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: calls.append("account"))
    monkeypatch.setattr(window, "refresh_home_view", lambda: calls.append("home"))
    monkeypatch.setattr(window, "update_google_status_ui", lambda: calls.append("status"))
    window.yt_instance = None
    window._google_relogin_needed = True
    window.close()
    window.on_google_login_finished(success, "Meldung")
    assert calls == []
    assert window.yt_instance is None and window._google_relogin_needed is True


@pytest.mark.parametrize("success, expected", [(True, "information"), (False, "warning")])
def test_google_login_result_before_close_still_reports(yp, window, monkeypatch, success, expected):
    calls = []
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: object())
    monkeypatch.setattr(yp, "message_information", lambda *args: calls.append("information"))
    monkeypatch.setattr(yp, "message_warning", lambda *args: calls.append("warning"))
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: None)
    monkeypatch.setattr(window, "refresh_home_view", lambda: None)
    window.on_google_login_finished(success, "Meldung")
    assert calls == [expected]


def test_rejected_google_session_after_close_starts_nothing(yp, window, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "message_warning", lambda *args: calls.append("warning"))
    monkeypatch.setattr(window, "_start_worker", lambda *args, **kwargs: calls.append("worker"))
    monkeypatch.setattr(window, "_drop_google_session", lambda: calls.append("drop"))
    session = object()
    window.yt_instance = session
    window._google_relogin_needed = False
    window.close()
    window._suspend_google_session()
    assert calls == []
    assert window.yt_instance is session and window._google_relogin_needed is False


def test_rejected_google_session_before_close_asks_for_a_new_login(yp, window, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "message_warning", lambda parent, title, text: calls.append(title))
    monkeypatch.setattr(window, "_start_worker", lambda attr, worker, handler: calls.append(attr))
    monkeypatch.setattr(yp, "GoogleSessionCheckWorker", lambda yt: object())
    window.yt_instance = object()
    window._suspend_google_session()
    assert calls == ["google_check_worker", "Google-Sitzung abgelaufen"]
    assert window.yt_instance is None and window._google_relogin_needed is True


def test_unguarded_dialog_after_close_cannot_block_either(yp, window):
    """Auch ein Aufrufer ohne eigene Prüfung hängt nicht: QMessageBox.exec wird gar nicht erreicht.

    (tests/conftest.py lässt jeden nicht abgefangenen modalen Dialog scheitern.)
    """
    window.close()
    window._note_save_result(False, "Verlauf")
    assert yp.message_warning(window, "Titel", "Text") == yp.QMessageBox.StandardButton.NoButton
