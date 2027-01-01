#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
"""Dauertest der Wiedergabe: findet Stellen, an denen die Warteschlange stehen bleibt.

    python tools/playback_soak.py --tracks 100 --seed 1 --repeat all --shuffle
    python tools/playback_soak.py --runs 24 --jobs 6 --tracks 150     (viele Läufe parallel)
    python tools/playback_soak.py --app /pfad/zu/alter/YPlayer.py     (andere Version prüfen)

Der Test startet das echte Hauptfenster (Qt-Plattform "offscreen", eigenes
Home-Verzeichnis) und lässt den ECHTEN ``QMediaPlayer`` kurze, lokal mit
``ffmpeg`` erzeugte Audiodateien abspielen. Ersetzt wird nur das Netzwerk:
``yt_dlp.YoutubeDL`` ist eine Attrappe, die diese Dateien - wie yt-dlp über
eine ``.part``-Datei - in den Audio-Cache kopiert, wahlweise verzögert,
fehlerhaft oder mit kaputtem Inhalt. Es gibt also keinen Netzwerkzugriff.

Währenddessen bedient ein Zufalls-"Nutzer" die App (weiter, zurück, kurz vors
Ende springen, Pause, Titel entfernen/hinzufügen, Wiederholen/Zufall
umschalten, Cache-Dateien löschen) und es werden Fehler eingestreut (langsamer
Download, Netzwerkfehler, nicht verfügbare Titel, defekte Dateien, kurzer
Netzausfall).

Geprüft wird durchgehend diese Lebendigkeits-Bedingung:

    Ist die Warteschlange nicht zu Ende und hat der Nutzer nicht pausiert,
    dann bewegt sich innerhalb von --stall-seconds entweder die
    Wiedergabeposition oder der aktuelle Titel wechselt.

Solange die App sichtbar auf einen neuen Ladeversuch wartet (Statuszeile "NEUER
VERSUCH ..." / "WARTET: ..."), gilt dafür die längste Wartezeit der App statt
--stall-seconds.

Jede Verletzung ("Hänger") wird gezählt und mit den letzten Zustandswechseln
des Players (mediaStatus / playbackState / Fehler / Statuszeile) ausgegeben,
sodass sich die Ursache aus der Spur ablesen lässt. Danach drückt der Test
selbst auf "Weiter" und läuft weiter. Ebenfalls gezählt werden Ausnahmen in Slots.

Friert die Oberfläche ganz ein (z.B. Verklemmung zwischen Python und dem
Multimedia-Backend), bemerkt das ein Wächter außerhalb der Ereignisschleife
(faulthandler): der Lauf endet dann mit den Aufrufstapeln aller Threads und
zählt als "eingefroren".

Hält die App von sich aus an und sagt das deutlich (Statuszeile beginnt mit
"ANGEHALTEN"), zählt das nicht als Hänger, sondern als "halt" - in einem Lauf
mit abspielbaren Titeln und ohne Dauerausfall darf aber auch das nicht vorkommen.

Rückgabewert: 0 = keine Befunde, 1 = Hänger/Ausnahmen, 2 = Aufruf-/Umgebungsfehler.
Voraussetzungen: PyQt6 (mit Multimedia-Backend), yt-dlp und das Programm ``ffmpeg``.
Ohne Audiogerät läuft der Test trotzdem: Qt spielt dann gegen eine Uhr ab.
"""
import argparse
import collections
import faulthandler
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Name -> ffmpeg-Argumente hinter der Tonquelle (Sinus, Dauer in Sekunden)
GOOD_CLIPS = {
    "ok1.webm": (1.0, ["-c:a", "libopus", "-b:a", "32k"]),
    "ok2.webm": (2.0, ["-c:a", "libopus", "-b:a", "32k"]),
    "ok1.m4a": (1.0, ["-c:a", "aac", "-b:a", "64k"]),
    "ok2.m4a": (2.0, ["-c:a", "aac", "-b:a", "64k"]),
    "ok1.mp3": (1.0, ["-c:a", "libmp3lame", "-b:a", "64k"]),
    "ok3.ogg": (3.0, ["-c:a", "libopus", "-f", "ogg"]),
    "ok2.wav": (2.0, ["-c:a", "pcm_s16le", "-ar", "8000"]),
    # Wie von yt-dlp ohne ffmpeg-Nachbearbeitung: fragmentiertes MP4 (DASH), ADTS und MPEG-TS (HLS)
    "dash2.m4a": (2.0, ["-c:a", "aac", "-movflags", "+frag_keyframe+empty_moov+default_base_moof"]),
}
# Fehlerarten, die eine besondere Datei brauchen (Dateiname -> Beschreibung)
ODD_CLIPS = ("nodur.webm", "trunc.webm", "tiny.webm", "garbage.webm", "empty.webm", "videoonly.webm",
             "adts.m4a", "ts.mp4", "av.mp4", "mp3.webm")


def build_media(directory):
    """Erzeugt alle Testdateien mit ffmpeg (einmalig; vorhandene bleiben)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("ffmpeg fehlt (z.B. 'sudo apt-get install -y ffmpeg').")
    os.makedirs(directory, exist_ok=True)

    def make(name, args, source=None, seconds=1.0):
        target = os.path.join(directory, name)
        if os.path.exists(target):
            return target
        source = source or ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
        tmp = os.path.join(directory, f"tmp-{os.getpid()}-{name}")
        subprocess.run([ffmpeg, "-loglevel", "error", "-y", *source, *args, tmp], check=True)
        os.replace(tmp, target)
        return target

    for name, (seconds, args) in GOOD_CLIPS.items():
        make(name, args, seconds=seconds)
    # Ohne Dauer im Kopf (Live-WebM): Qt meldet duration() == 0
    make("nodur.webm", ["-c:a", "libopus", "-f", "webm", "-live", "1"], seconds=2.0)
    make("tiny.webm", ["-c:a", "libopus"], seconds=0.02)
    make("adts.m4a", ["-c:a", "aac", "-f", "adts"], seconds=2.0)
    make("ts.mp4", ["-c:a", "aac", "-f", "mpegts"], seconds=2.0)
    video = ["-f", "lavfi", "-i", "testsrc=s=64x48:d=2:r=10"]
    make("av.mp4", ["-c:v", "mpeg4", "-c:a", "aac", "-shortest"],
         source=[*video, "-f", "lavfi", "-i", "sine=frequency=440:duration=2"])
    make("videoonly.webm", ["-c:v", "libvpx", "-an"], source=video)
    # Kopf verspricht 12 s, die Datei endet nach rund 4 s
    long_clip = make("long12.webm", ["-c:a", "libopus", "-b:a", "32k"], seconds=12.0)
    trunc = os.path.join(directory, "trunc.webm")
    if not os.path.exists(trunc):
        with open(long_clip, "rb") as src, open(trunc, "wb") as dst:
            dst.write(src.read(os.path.getsize(long_clip) * 35 // 100))
    for name, data in (("garbage.webm", random.Random(7).randbytes(3000)), ("empty.webm", b"")):
        path = os.path.join(directory, name)
        if not os.path.exists(path):
            with open(path, "wb") as fh:
                fh.write(data)
    wrong_ext = os.path.join(directory, "mp3.webm")
    if not os.path.exists(wrong_ext):
        shutil.copyfile(os.path.join(directory, "ok1.mp3"), wrong_ext)
    return directory


class Plan:
    """Was die Download-Attrappe für einen Titel tut."""

    def __init__(self, kind="ok", clip="ok1.webm", delay=0.1, fails=0):
        self.kind = kind        # ok / slow / transient / dead / reject / nofile / hang / <Dateiart>
        self.clip = clip
        self.delay = delay
        self.fails = fails      # so viele Versuche scheitern zuerst mit einem Netzwerkfehler
        self.attempts = 0

    @property
    def playable(self):
        return self.kind not in ("dead", "reject", "nofile", "hang", "garbage", "empty", "videoonly")


class Network:
    """Gemeinsamer Zustand der Download-Attrappe."""

    def __init__(self, media_dir, cache_dir):
        self.media_dir = media_dir
        self.cache_dir = cache_dir
        self.plans = {}
        self.lock = threading.Lock()
        self.outage_until = 0.0
        self.downloads = 0
        self.failures = 0
        self.closing = False

    def in_outage(self):
        return time.monotonic() < self.outage_until


def make_fake_ydl(yp, net):
    """Klasse mit der von YPlayer benutzten Schnittstelle von yt_dlp.YoutubeDL."""
    import yt_dlp
    from yt_dlp.networking.exceptions import TransportError

    class FakeYoutubeDL:
        def __init__(self, opts=None):
            self.opts = opts or {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def _hooks(self, status):
            for hook in self.opts.get("progress_hooks", ()):
                hook(status)

        def _network_error(self, track_id):
            net.failures += 1
            cause = TransportError("Temporary failure in name resolution")
            try:
                raise cause
            except TransportError:
                # Wie yt-dlp: Auslöser in exc_info, Meldung als Text
                raise yt_dlp.utils.DownloadError(
                    f"ERROR: [youtube] {track_id}: Unable to download API page: {cause}", sys.exc_info()) from None

        def download(self, urls):
            track_id = urls[0][-11:]
            with net.lock:
                plan = net.plans.setdefault(track_id, Plan())
                plan.attempts += 1
                attempt = plan.attempts
                net.downloads += 1
            if net.in_outage():
                time.sleep(0.2)
                self._network_error(track_id)
            match_filter = self.opts.get("match_filter")
            info = {"id": track_id, "duration": 180, "is_live": plan.kind == "reject"}
            if match_filter and match_filter(info, incomplete=False):
                return 0   # yt-dlp überspringt den Titel ohne Ausnahme
            if plan.kind == "dead":
                time.sleep(min(plan.delay, 0.3))
                net.failures += 1
                err = yt_dlp.utils.ExtractorError("Video unavailable. This video is not available",
                                                  expected=True, video_id=track_id, ie="youtube")
                raise yt_dlp.utils.DownloadError(f"ERROR: {err}", (type(err), err, None))
            if attempt <= plan.fails:
                time.sleep(min(plan.delay, 0.3))
                self._network_error(track_id)
            if plan.kind == "nofile":
                return 0
            if plan.kind == "hang":
                # yt-dlp hängt im Netzwerk: kein Fortschritt, kein Fehler, nicht abbrechbar
                while not net.closing:
                    time.sleep(0.1)
                return 0
            source = os.path.join(net.media_dir, plan.clip)
            ext = os.path.splitext(plan.clip)[1]
            final = os.path.join(net.cache_dir, track_id + ext)
            part = final + ".part"
            with open(source, "rb") as fh:
                data = fh.read()
            steps = max(1, int(plan.delay / 0.05))
            chunk = max(1, len(data) // steps + 1)
            # Bei einem Abbruch bleibt die .part-Datei liegen (wie bei yt-dlp)
            with open(part, "wb") as out:
                for i in range(steps):
                    self._hooks({"status": "downloading", "downloaded_bytes": min(len(data), (i + 1) * chunk)})
                    out.write(data[i * chunk:(i + 1) * chunk])
                    out.flush()
                    time.sleep(plan.delay / steps)
                    if net.in_outage() and i < steps - 1:
                        self._network_error(track_id)
            os.replace(part, final)
            self._hooks({"status": "finished", "downloaded_bytes": len(data)})
            return 0

    return FakeYoutubeDL


def load_app(app_path, home):
    """Lädt YPlayer.py mit eigenem Home (wie tests/conftest.py)."""
    os.environ["HOME"] = home
    os.environ["USERPROFILE"] = home
    os.environ["APPDATA"] = os.path.join(home, "AppData", "Roaming")
    os.environ["LOCALAPPDATA"] = os.path.join(home, "AppData", "Local")
    runtime = os.path.join(home, "xdg-runtime")
    os.makedirs(runtime, mode=0o700, exist_ok=True)
    os.environ["XDG_RUNTIME_DIR"] = runtime   # kein echtes Discord erreichbar
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    spec = importlib.util.spec_from_file_location("YPlayer", app_path)
    if spec is None or spec.loader is None:
        sys.exit(f"Kann {app_path} nicht laden.")
    module = importlib.util.module_from_spec(spec)
    sys.modules["YPlayer"] = module
    spec.loader.exec_module(module)
    return module


FAULT_WEIGHTS = (
    ("slow", 4), ("transient", 4), ("dead", 3), ("reject", 1), ("nofile", 1), ("hang", 1), ("garbage", 2), ("empty", 1),
    ("nodur", 2), ("trunc", 2), ("tiny", 2), ("adts", 1), ("ts", 1), ("av", 1), ("mp3", 1), ("videoonly", 1),
)
FAULT_CLIPS = {"garbage": "garbage.webm", "empty": "empty.webm", "nodur": "nodur.webm", "trunc": "trunc.webm",
               "tiny": "tiny.webm", "adts": "adts.m4a", "ts": "ts.mp4", "av": "av.mp4", "mp3": "mp3.webm",
               "videoonly": "videoonly.webm"}


class Soak:
    def __init__(self, args):
        self.args = args
        self.rng = random.Random(args.seed)
        random.seed(args.seed ^ 0x5EED)   # die App würfelt (Zufallswiedergabe) mit dem globalen Generator
        self.work = tempfile.mkdtemp(prefix="yplayer-soak-")
        self.media = build_media(args.media or os.path.join(tempfile.gettempdir(), "yplayer-soak-media"))
        self.yp = load_app(args.app, os.path.join(self.work, "home"))
        self.net = Network(self.media, str(self.yp.CACHE_AUDIO))
        self.yp.yt_dlp.YoutubeDL = make_fake_ydl(self.yp, self.net)
        self.trace = collections.deque(maxlen=args.trace_lines)
        self.trace_file = open(args.trace, "w", encoding="utf-8") if args.trace else None
        self.t0 = time.monotonic()
        self.stats = collections.Counter()
        self.stall_reports = []
        self.exceptions = []
        self.next_id = 0
        self.paused_until = None
        self.dead_run = 0
        self.loops = 0            # Titelenden seit dem letzten Titelwechsel (Wiederholen: 1 Titel)

    # -- Aufbau ---------------------------------------------------------------
    def new_track(self, allow_faults=True):
        self.next_id += 1
        track_id = f"soak{self.next_id:07d}"
        rng = self.rng
        plan = Plan(clip=rng.choice(list(GOOD_CLIPS)), delay=rng.choice((0.02, 0.1, 0.4, 0.9, 1.4)))
        if allow_faults and self.dead_run > 0:
            self.dead_run -= 1
            plan.kind = rng.choice(("dead", "dead", "garbage", "transient"))
            plan.fails = 99 if plan.kind == "transient" and rng.random() < 0.3 else 1
        elif allow_faults and rng.random() < self.args.faults:
            kinds, weights = zip(*FAULT_WEIGHTS, strict=True)
            plan.kind = rng.choices(kinds, weights)[0]
            if rng.random() < 0.08:
                self.dead_run = rng.randint(2, 5)   # mehrere defekte Titel hintereinander
            if plan.kind == "transient":
                plan.fails = rng.choice((1, 1, 2, 3))
        if plan.kind == "slow":
            plan.delay = rng.uniform(1.5, 4.0)
        if plan.kind in FAULT_CLIPS:
            plan.clip = FAULT_CLIPS[plan.kind]
        self.net.plans[track_id] = plan
        return {"id": track_id, "title": f"Titel {self.next_id}", "uploader": "Soak", "duration": "0:02",
                "thumbnail": ""}

    def log(self, kind, value=""):
        w = self.win
        line = (f"{time.monotonic() - self.t0:8.2f} {kind:<6} {value!s:<34} idx={w.current_index:<4} "
                f"pos={w.player.position():<6} dur={w.player.duration():<6} n={len(w.queue)}")
        self.trace.append(line)
        if self.trace_file:
            self.trace_file.write(line + "\n")

    def setup(self):
        from PyQt6.QtMultimedia import QMediaDevices, QMediaPlayer
        from PyQt6.QtWidgets import QApplication

        self.QMediaPlayer = QMediaPlayer
        self.app = QApplication.instance() or QApplication([])
        self.audio_devices = len(QMediaDevices.audioOutputs())
        # Wie die App selbst (setup_logging): eine Ausnahme in einem Slot beendet das Programm nicht
        sys.excepthook = self.on_exception
        self.win = w = self.yp.YPlayerWindow()
        # Die Frist der App für hängende Downloads (90 s) für den Test verkürzen
        self.yp.DOWNLOAD_STALL_TICKS = self.args.download_stall_ticks
        for name, value in self.args.set:
            setattr(self.yp, name, type(getattr(self.yp, name))(value))
        player = w.player
        player.mediaStatusChanged.connect(self.on_status)
        player.playbackStateChanged.connect(self.on_state)
        player.errorOccurred.connect(self.on_error)
        w.lbl_stream_status_text = ""
        w.queue = [self.new_track() for _ in range(self.args.tracks)]
        for _ in range(self.args.repeat_clicks):
            w.toggle_repeat()
        if self.args.shuffle:
            w.toggle_shuffle()
        w.update_badge_counts()

    def on_exception(self, exc_type, exc, tb):
        import traceback
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        self.stats["exceptions"] += 1
        if len(self.exceptions) < 5:
            self.exceptions.append(text)
        self.trace.append(f"{time.monotonic() - self.t0:8.2f} EXC    {exc_type.__name__}: {exc}")

    def on_status(self, status):
        self.log("status", status.name)
        if status == self.QMediaPlayer.MediaStatus.EndOfMedia:
            self.stats["end_of_media"] += 1
            self.loops += 1
        elif status == self.QMediaPlayer.MediaStatus.BufferedMedia:
            self.stats["started"] += 1
        elif status == self.QMediaPlayer.MediaStatus.InvalidMedia:
            self.stats["invalid_media"] += 1

    def on_state(self, state):
        self.log("state", state.name)

    def on_error(self, error, text):
        self.log("error", f"{error.name}: {text}"[:60])

    # -- Zustand --------------------------------------------------------------
    def current_id(self):
        w = self.win
        if 0 <= w.current_index < len(w.queue):
            return w.queue[w.current_index].get("id")
        return None

    def has_next(self):
        w = self.win
        count = len(w.queue)
        if count == 0:
            return False
        if w.repeat_mode in ("all", "one"):
            return True
        if w.is_shuffle and count > 1:
            return True
        return w.current_index + 1 < count

    def status_text(self):
        return self.win.lbl_stream_status.text()

    def is_finished(self):
        """Warteschlange regulär zu Ende (oder nichts ausgewählt)."""
        w = self.win
        if not w.queue or w.current_index < 0:
            return True
        if self.has_next():
            return False
        stopped = w.player.playbackState() == self.QMediaPlayer.PlaybackState.StoppedState
        worker = getattr(w, "download_worker", None)
        loading = worker is not None and worker.isRunning()
        return stopped and not loading

    def is_halted(self):
        return self.status_text().startswith("ANGEHALTEN")

    # -- Nutzeraktionen -------------------------------------------------------
    def act(self):
        w = self.win
        rng = self.rng
        player = w.player
        if self.paused_until is not None:
            if time.monotonic() >= self.paused_until:
                self.paused_until = None
                self.log("act", "resume")
                w.toggle_play_pause()
            return
        actions = [("seek_end", 30), ("seek_past_end", 4), ("next", 12), ("prev", 4), ("seek_any", 5), ("pause", 5), ("slider", 4),
                   ("remove", 5), ("remove_current", 2), ("add", 6), ("add_dup", 1), ("jump", 5),
                   ("rm_file", 2), ("rm_next_file", 2), ("spam_next", 2), ("outage", self.args.outages)]
        if not self.args.lock_modes:
            actions += [("repeat", 4), ("shuffle", 3)]
        names, weights = zip(*actions, strict=True)
        action = rng.choices(names, weights)[0]
        self.stats["actions"] += 1
        self.log("act", action)
        dur = player.duration()
        if action == "seek_end" and dur > 0:
            player.setPosition(max(0, dur - rng.randint(40, 400)))
        elif action == "seek_past_end":
            # Pfeil-rechts kurz vor Schluss bzw. Regler ganz nach rechts
            if rng.random() < 0.5:
                w.seek_relative(10 ** 7)
            else:
                w.on_seek_moved(1000)
                w.slider_progress.setValue(1000)
                w.on_seek_released()
        elif action == "seek_any" and dur > 0:
            player.setPosition(rng.randint(0, dur))
        elif action == "slider" and dur > 0:
            w.on_seek_moved(rng.randint(0, 1000))
            w.slider_progress.setValue(rng.randint(900, 1000))
            w.on_seek_released()
        elif action == "next":
            w.play_next()
        elif action == "spam_next":
            for _ in range(rng.randint(2, 5)):
                w.play_next()
        elif action == "prev":
            w.play_prev()
        elif action == "pause":
            if player.playbackState() == self.QMediaPlayer.PlaybackState.PlayingState:
                w.toggle_play_pause()
                self.paused_until = time.monotonic() + rng.uniform(0.2, 1.5)
        elif action == "remove" and len(w.queue) > 3:
            w.remove_from_queue(rng.choice(w.queue))
        elif action == "remove_current" and len(w.queue) > 3 and 0 <= w.current_index < len(w.queue):
            w.remove_from_queue(w.queue[w.current_index])
        elif action == "add":
            w.add_to_queue(self.new_track())
        elif action == "add_dup" and 0 <= w.current_index < len(w.queue):
            # Derselbe Titel direkt noch einmal (gleiche Datei zweimal hintereinander)
            w.queue.insert(w.current_index + 1, dict(w.queue[w.current_index]))
            w.update_badge_counts()
        elif action == "jump" and w.queue:
            w.play_index(rng.randrange(len(w.queue)))
        elif action in ("rm_file", "rm_next_file") and w.queue:
            index = w.current_index + (1 if action == "rm_next_file" else 0)
            if 0 <= index < len(w.queue):
                path = self.yp.get_cached_audio_path(w.queue[index].get("id"))
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
        elif action == "repeat":
            w.toggle_repeat()
        elif action == "shuffle":
            w.toggle_shuffle()
        elif action == "outage":
            self.net.outage_until = time.monotonic() + rng.uniform(1.0, self.args.outage_seconds)
            self.stats["outages"] += 1

    # -- Hauptschleife --------------------------------------------------------
    def is_waiting(self):
        """Die App wartet sichtbar auf einen geplanten neuen Ladeversuch."""
        return self.status_text().startswith(("NEUER VERSUCH", "WARTET"))

    def progress_key(self):
        w = self.win
        # Titelenden zählen mit: sehr kurze Titel in "Wiederholen: 1 Titel" stehen sonst scheinbar still
        return (w.current_index, self.current_id(), w.player.position(), self.stats["end_of_media"],
                self.status_text() if self.is_waiting() else "")

    def report_stall(self, idle):
        w = self.win
        plan = self.net.plans.get(self.current_id() or "")
        info = {
            "after_seconds": round(time.monotonic() - self.t0, 1),
            "idle_seconds": round(idle, 1),
            "state": w.player.playbackState().name,
            "media_status": w.player.mediaStatus().name,
            "error": w.player.error().name,
            "status_line": self.status_text(),
            "index": w.current_index,
            "queue": len(w.queue),
            "repeat": w.repeat_mode,
            "shuffle": bool(w.is_shuffle),
            "plan": getattr(plan, "kind", None),
            "position": w.player.position(),
            "duration": w.player.duration(),
            "consecutive_failures": getattr(w, "_consecutive_failures", None),
            "trace": list(self.trace)[-self.args.stall_trace:],
        }
        self.stall_reports.append(info)

    def run(self):
        self.setup()
        w = self.win
        args = self.args
        w.play_index(0)
        last_key = self.progress_key()
        last_progress = time.monotonic()
        next_action = time.monotonic() + 1.0
        last_index = (w.current_index, self.current_id())
        deadline = time.monotonic() + args.max_seconds
        finished_since = None
        result = "timeout"
        next_heartbeat = 0.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.004)
            now = time.monotonic()
            if now >= next_heartbeat:
                # Lebenszeichen der Oberfläche: bleibt es aus, beendet faulthandler den Lauf
                next_heartbeat = now + 1.0
                faulthandler.dump_traceback_later(args.freeze_seconds, exit=True)

            index_now = (w.current_index, self.current_id())
            if index_now != last_index:
                self.stats["track_changes"] += 1
                self.log("index", f"{last_index[0]}->{index_now[0]}")
                last_index = index_now
                self.loops = 0
            elif self.loops >= 3 and w.repeat_mode == "one" and self.paused_until is None:
                # "Wiederholen: 1 Titel" hat mehrfach neu begonnen: der Nutzer schaltet weiter
                self.stats["repeat_one_loops"] += self.loops
                self.loops = 0
                self.log("act", "next (nach Wiederholung)")
                if w.current_index + 1 < len(w.queue):
                    w.play_next()
                else:
                    w.play_index(0)

            key = self.progress_key()
            exempt = (self.paused_until is not None or self.is_finished() or self.is_halted()
                      or self.net.in_outage())
            if key != last_key or exempt:
                last_key = key
                last_progress = now
            elif now - last_progress > (max(args.stall_seconds, args.wait_seconds) if self.is_waiting()
                                        else args.stall_seconds):
                self.stats["stalls"] += 1
                self.log("STALL", self.status_text())
                self.report_stall(now - last_progress)
                # Wie ein Nutzer, der es bemerkt: auf "Weiter" drücken und weiter testen
                w.play_next()
                if self.progress_key() == key:
                    w.play_index((w.current_index + 1) % max(1, len(w.queue)))
                last_progress = time.monotonic()

            if self.is_halted():
                self.stats["halts"] += 1
                self.log("HALT", self.status_text())
                if any(p.playable for p in (self.net.plans.get(t.get("id")) for t in w.queue) if p):
                    self.stats["unjustified_halts"] += 1
                w.play_next()
                if self.is_halted():
                    w.play_index((w.current_index + 1) % max(1, len(w.queue)))

            if self.stats["track_changes"] >= args.plays:
                result = "plays reached"
                break
            if self.is_finished() and self.paused_until is None:
                if finished_since is None:
                    finished_since = now
                elif now - finished_since > 1.0:
                    if w.repeat_mode == "off" and not w.is_shuffle and w.queue and w.current_index >= 0 \
                            and not args.restart:
                        result = "queue finished"
                        break
                    # Nichts ausgewählt / Ende erreicht: der Nutzer startet neu
                    self.log("act", "restart")
                    self.stats["restarts"] += 1
                    if not w.queue:
                        w.add_to_queue(self.new_track(allow_faults=False))
                    elif w.current_index < 0:
                        w.toggle_play_pause()
                    else:
                        w.play_index(0)
                    finished_since = None
            else:
                finished_since = None

            if args.actions > 0 and now >= next_action:
                next_action = now + self.rng.expovariate(args.actions)
                self.act()

        summary = {
            "seed": args.seed, "tracks": args.tracks, "repeat": ("off", "all", "one")[args.repeat_clicks],
            "shuffle": args.shuffle, "result": result, "seconds": round(time.monotonic() - self.t0, 1),
            "audio_devices": self.audio_devices,
            "downloads": self.net.downloads, "download_failures": self.net.failures,
            **{k: self.stats[k] for k in ("started", "end_of_media", "invalid_media", "track_changes", "actions",
                                          "repeat_one_loops", "outages", "restarts", "stalls", "halts", "unjustified_halts",
                                          "exceptions")},
            "threads": threading.active_count(),
            "stall_reports": self.stall_reports,
            "exception_texts": self.exceptions,
        }
        self.net.closing = True
        try:
            w.close()
            w.thread_pool.waitForDone(2000)
        except Exception as e:
            summary["close_error"] = repr(e)
        faulthandler.cancel_dump_traceback_later()
        if self.trace_file:
            self.trace_file.close()
        shutil.rmtree(self.work, ignore_errors=True)
        return summary


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--app", default=os.path.join(REPO_ROOT, "YPlayer.py"), help="zu prüfende YPlayer.py")
    parser.add_argument("--media", help="Ordner für die erzeugten Testdateien (Standard: im Temp-Verzeichnis)")
    parser.add_argument("--tracks", type=int, default=60, help="Länge der Warteschlange")
    parser.add_argument("--plays", type=int, help="Lauf endet nach so vielen Titelwechseln (Standard: 1,5 x --tracks)")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--repeat", choices=("off", "all", "one"), default="off")
    parser.add_argument("--shuffle", action="store_true")
    parser.add_argument("--lock-modes", action="store_true", help="Wiederholen/Zufall nicht zufällig umschalten")
    parser.add_argument("--restart", action="store_true", help="am Ende der Warteschlange neu starten statt enden")
    parser.add_argument("--faults", type=float, default=0.25, help="Anteil der Titel mit eingestreutem Fehler")
    parser.add_argument("--actions", type=float, default=0.8, help="Nutzeraktionen pro Sekunde (0 = keine)")
    parser.add_argument("--outages", type=float, default=1.0, help="Gewicht der Aktion 'kurzer Netzausfall'")
    parser.add_argument("--outage-seconds", type=float, default=6.0)
    parser.add_argument("--stall-seconds", type=float, default=20.0, help="so lange ohne Fortschritt = Hänger")
    parser.add_argument("--wait-seconds", type=float, default=130.0,
                        help="Frist, solange die App sichtbar auf einen neuen Versuch wartet")
    parser.add_argument("--freeze-seconds", type=float, default=30.0,
                        help="so lange ohne Lebenszeichen der Oberfläche = eingefroren")
    parser.add_argument("--download-stall-ticks", type=int, default=10,
                        help="setzt DOWNLOAD_STALL_TICKS der App (Sekunden, bis ein hängender Download aufgegeben wird)")
    parser.add_argument("--max-seconds", type=float, default=900.0)
    parser.add_argument("--trace", help="vollständige Spur in diese Datei schreiben")
    parser.add_argument("--trace-lines", type=int, default=400)
    parser.add_argument("--stall-trace", type=int, default=40, help="Zeilen der Spur je gemeldetem Hänger")
    parser.add_argument("--set", action="append", default=[], metavar="NAME=WERT",
                        help="Modulkonstante der App überschreiben, z.B. AUTO_SKIP_DELAY_MS=200")
    parser.add_argument("--runs", type=int, default=1, help="so viele Läufe (Seeds ab --seed, alle Modi reihum)")
    parser.add_argument("--jobs", type=int, default=4, help="parallele Prozesse bei --runs > 1")
    parser.add_argument("--json", action="store_true", help="Ergebnis als JSON-Zeile ausgeben")
    args = parser.parse_args(argv)
    args.repeat_clicks = ("off", "all", "one").index(args.repeat)
    args.plays = args.plays or int(args.tracks * 1.5)
    try:
        args.set = [tuple(item.split("=", 1)) for item in args.set]
        if any(len(item) != 2 for item in args.set):
            raise ValueError
    except ValueError:
        parser.error("--set erwartet NAME=WERT")
    return args


def print_summary(summary, verbose=True):
    brief = {k: v for k, v in summary.items() if k not in ("stall_reports", "exception_texts")}
    print(json.dumps(brief, ensure_ascii=False))
    if not verbose:
        return
    for report in summary["stall_reports"]:
        trace = report.pop("trace")
        print("HÄNGER:", json.dumps(report, ensure_ascii=False))
        for line in trace:
            print("    " + line)
    for text in summary["exception_texts"]:
        print("AUSNAHME:\n" + text)


def run_many(args):
    """Startet --runs Läufe als eigene Prozesse und fasst sie zusammen."""
    modes = [(r, s) for r in ("off", "all", "one") for s in (False, True)]
    # Testdateien einmal vorab erzeugen, nicht in jedem Lauf gleichzeitig
    args.media = build_media(args.media or os.path.join(tempfile.gettempdir(), "yplayer-soak-media"))
    common = ["--app", args.app, "--tracks", str(args.tracks), "--plays", str(args.plays),
              "--faults", str(args.faults), "--actions", str(args.actions), "--outages", str(args.outages),
              "--outage-seconds", str(args.outage_seconds), "--stall-seconds", str(args.stall_seconds),
              "--max-seconds", str(args.max_seconds), "--stall-trace", str(args.stall_trace),
              "--wait-seconds", str(args.wait_seconds), "--freeze-seconds", str(args.freeze_seconds),
              "--download-stall-ticks", str(args.download_stall_ticks), "--json"]
    if args.media:
        common += ["--media", args.media]
    for flag, enabled in (("--lock-modes", args.lock_modes), ("--restart", args.restart)):
        if enabled:
            common.append(flag)
    for name, value in args.set:
        common += ["--set", f"{name}={value}"]
    pending = []
    for i in range(args.runs):
        repeat, shuffle = modes[i % len(modes)]
        pending.append([sys.executable, os.path.abspath(__file__), *common, "--seed", str(args.seed + i),
                        "--repeat", repeat] + (["--shuffle"] if shuffle else []))
    running = []
    totals = collections.Counter()
    reasons = collections.Counter()
    results = []

    def collect(proc, files):
        proc.wait()
        texts = []
        for fh in files:
            fh.seek(0)
            texts.append(fh.read())
            fh.close()
        out, err = texts
        line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("{")), None)
        if line is None:
            # faulthandler meldet eine eingefrorene Oberfläche mit "Timeout (...)!" und den Aufrufstapeln
            frozen = "Timeout (" in err
            totals["frozen" if frozen else "crashed"] += 1
            print(f"{'EINGEFROREN' if frozen else 'ABSTURZ'} (Status {proc.returncode}): "
                  f"{' '.join(proc.args[2:])}\n{out[-1000:]}\n{err[-3000:]}")
            return
        summary = json.loads(line)
        results.append(summary)
        totals["runs"] += 1
        for key in ("started", "end_of_media", "track_changes", "actions", "downloads", "download_failures",
                    "stalls", "halts", "unjustified_halts", "exceptions", "seconds"):
            totals[key] += summary.get(key, 0)
        if summary["result"] == "timeout":
            totals["timeouts"] += 1
        for report in summary["stall_reports"]:
            reasons[(report["state"], report["media_status"], report["status_line"][:28], report["plan"])] += 1
        print_summary(summary, verbose=not args.json)

    while pending or running:
        while pending and len(running) < args.jobs:
            # Ausgaben in Dateien: eine volle Pipe würde den Lauf anhalten (FFmpeg schreibt viel nach stderr)
            files = [tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") for _ in range(2)]
            proc = subprocess.Popen(pending.pop(0), stdout=files[0], stderr=files[1])
            running.append((proc, files))
        for proc, files in list(running):
            if proc.poll() is not None:
                running.remove((proc, files))
                collect(proc, files)
        time.sleep(0.2)

    totals["seconds"] = round(totals["seconds"])
    print("\nGESAMT:", json.dumps(dict(totals), ensure_ascii=False))
    for reason, count in reasons.most_common():
        print(f"  {count:4d} x Hänger bei state={reason[0]} status={reason[1]} zeile={reason[2]!r} art={reason[3]}")
    bad = (totals["stalls"] + totals["exceptions"] + totals["crashed"] + totals["frozen"]
           + totals["unjustified_halts"])
    return 1 if bad else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(argv)
    if args.runs > 1:
        return run_many(args)
    summary = Soak(args).run()
    if args.json:
        # Für --runs: Hänger-Berichte in der JSON-Zeile mitliefern
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print_summary(summary)
    bad = summary["stalls"] + summary["exceptions"] + summary["unjustified_halts"]
    return 1 if bad else 0


if __name__ == "__main__":
    # Hart beenden: hängende Hintergrund-Threads der geprüften App sollen den Test nicht aufhalten
    code = main()
    sys.stdout.flush()
    os._exit(code)
