"""Designs (Skins): Tokens, Kontraste, Stylesheet, Wechsel zur Laufzeit.

Die Tests laufen über die Registry (yp.SKINS) und nennen keine einzelnen Skins:
ein neu angemeldetes Design wird automatisch mitgeprüft.
"""
import ast
import json
import re

import pytest
from PyQt6.QtCore import Qt

from conftest import REPO_ROOT, close_window

HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
HEX_ANY = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


def skin_ids():
    import sys

    module = sys.modules.get("YPlayer")
    if module is None:
        from conftest import _load_app_module

        module = _load_app_module()
    return list(module.SKINS)


def make_track(n):
    return {"id": f"vid{n:08d}", "title": f"Titel {n}", "uploader": "Interpret", "duration": "3:00", "thumbnail": ""}


@pytest.fixture
def restore_theme(yp):
    """Stellt nach dem Test den Standard-Skin wieder her (THEME ist modulweit)."""
    yield
    yp.THEME.set(yp.DEFAULT_SKIN)


# -----------------------------------------------------------------------------
# Registry und Tokens
# -----------------------------------------------------------------------------
def test_registry_has_default_and_light_and_dark_skins(yp):
    assert yp.DEFAULT_SKIN in yp.SKINS
    assert len(yp.SKINS) >= 4
    light = [s for s, skin in yp.SKINS.items() if yp.relative_luminance(skin["colors"]["bg"]) > 0.5]
    assert len(light) >= 2, "mindestens zwei helle Skins"
    assert len(light) < len(yp.SKINS), "mindestens ein dunkler Skin"
    names = [skin["name"] for skin in yp.SKINS.values()]
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("skin_id", skin_ids())
def test_skin_defines_all_tokens_with_valid_values(yp, skin_id):
    skin = yp.SKINS[skin_id]
    assert re.fullmatch(r"[a-z][a-z0-9_]*", skin_id)
    assert skin["name"].strip() and skin["description"].strip()
    assert set(skin["colors"]) == set(yp.SKIN_COLOR_TOKENS)
    for token, value in skin["colors"].items():
        assert yp.is_hex_color(value), (token, value)
    assert set(skin) == set(yp.SKIN_OPTION_DEFAULTS) | {"name", "description", "colors"}
    assert isinstance(skin["radius"], int) and 0 <= skin["radius"] <= 24
    assert skin["border_width"] in (1, 2)
    assert skin["sidebar"] in ("plain", "tint", "motif")
    assert skin["hero"] in ("accent", "surface")
    assert skin["art"] is None or callable(skin["art"])
    assert skin["motif"] in yp.ArtFactory.MOTIFS
    assert 400 <= skin["heading_weight"] <= 900
    assert skin["art_ink"] in ("auto", "light", "dark", "accent", "accent_alt")
    assert 0.0 <= skin["tile_hue_spread"] <= 1.0 and 0.0 <= skin["tile_saturation"] <= 1.0
    assert 0.0 <= skin["hero_tint"] <= 0.6 and 0.0 <= skin["sidebar_strength"] <= 2.0
    assert skin["hero_motif_color"] in (None, "accent", "accent_alt")
    assert skin["groove"] is None or yp.is_hex_color(skin["groove"])
    assert skin["font_families"] is None or all(isinstance(f, str) and f for f in skin["font_families"])
    for entry in skin["tile_colors"] or ():
        assert all(yp.is_hex_color(color) for color in ([entry] if isinstance(entry, str) else entry)), entry

    palette = yp.build_palette(skin_id)
    for token, value in palette.items():
        assert yp.is_hex_color(value) or isinstance(value, (int, float)), (token, value)
    # Markenfarben sind in jedem Skin gleich
    for token, value in yp.BRAND_COLORS.items():
        assert palette[token] == value


def test_register_skin_rejects_incomplete_or_unknown_definitions(yp):
    colors = dict(yp.SKINS[yp.DEFAULT_SKIN]["colors"])
    before = dict(yp.SKINS)
    with pytest.raises(ValueError):
        yp.register_skin("kaputt", "Kaputt", "x", {k: v for k, v in colors.items() if k != "accent"})
    with pytest.raises(ValueError):
        yp.register_skin("kaputt", "Kaputt", "x", colors, schatten=3)
    assert yp.SKINS == before


# -----------------------------------------------------------------------------
# Kontrast (WCAG AA) - für jeden Skin aus den Tokens und den abgeleiteten Farben
# -----------------------------------------------------------------------------
def contrast_pairs(yp, palette):
    """(Vordergrund, Hintergrund, Mindestkontrast) für alles, was Text oder Symbol trägt."""
    pairs = []
    for bg in yp.TEXT_BACKGROUND_TOKENS:
        # Primär-/Sekundärtext und farbige Schrift (Akzent, Fehler, Erfolg, Discord)
        for fg in ("text", "text_secondary", "accent_text", "danger_text", "success_text", "discord_text"):
            pairs.append((fg, bg, yp.CONTRAST_TEXT))
        # Platzhalter, deaktivierte Einträge, Symbole, Fokusrahmen
        for fg in ("text_muted", "icon", "icon_muted", "focus"):
            pairs.append((fg, bg, yp.CONTRAST_UI))
    # Text und Symbole auf Akzentflächen (Buttons, Wiedergabe-Knopf, Logo, Kacheln)
    for bg in ("accent", "accent_hover", "accent_pressed", "logo_a", "logo_b"):
        pairs.append(("on_accent", bg, yp.CONTRAST_TEXT))
    for i in range(len(yp.MIX_TILE_HUES)):
        pairs.append(("on_accent", f"mix{i}_a", yp.CONTRAST_TEXT))
        pairs.append(("on_accent", f"mix{i}_b", yp.CONTRAST_TEXT))
    pairs.append(("hero_text", "hero_a", yp.CONTRAST_TEXT))
    pairs.append(("hero_text", "hero_b", yp.CONTRAST_TEXT))
    # Marken-Button (Discord) bleibt in jedem Skin lesbar
    for bg in ("discord", "discord_hover", "discord_pressed"):
        pairs.append(("on_brand", bg, yp.CONTRAST_TEXT))
    # Bedienelemente in der Akzentfarbe (Schieberegler, Wiedergabe-Knopf, Schalter, aktive Rahmen):
    # WCAG 1.4.11 verlangt 3:1 zur angrenzenden Fläche; die Schrift darauf bleibt lesbar
    for bg in yp.TEXT_BACKGROUND_TOKENS:
        pairs.append(("accent_ui", bg, yp.CONTRAST_UI))
    pairs.append(("on_accent", "accent_ui", yp.CONTRAST_TEXT))
    # Rille der Schieberegler und Scrollbalken-Griff sind auf ihrem Hintergrund erkennbar,
    # der Griff des Schiebereglers hebt sich von der Rille ab
    pairs.append(("groove", "bg_bar", yp.CONTRAST_UI))
    pairs.append(("scrollbar", "bg", yp.CONTRAST_UI))
    pairs.append(("scrollbar", "bg_sidebar", yp.CONTRAST_UI))
    pairs.append(("text", "groove", 2.0))
    return pairs


@pytest.mark.parametrize("skin_id", skin_ids())
def test_skin_meets_wcag_aa_contrast(yp, skin_id):
    palette = yp.build_palette(skin_id)
    failures = []
    for fg, bg, minimum in contrast_pairs(yp, palette):
        ratio = yp.contrast_ratio(palette[fg], palette[bg])
        if ratio < minimum:
            failures.append(f"{fg} {palette[fg]} auf {bg} {palette[bg]}: {ratio:.2f} < {minimum}")
    assert not failures, "\n".join(failures)


def test_contrast_helpers(yp):
    assert yp.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
    assert yp.contrast_ratio("#777777", "#777777") == pytest.approx(1.0)
    assert yp.mix_colors("#000000", "#ffffff", 0.5) == "#808080"
    fixed = yp.ensure_contrast("#777777", "#303030", 4.5, "#ffffff")
    assert fixed != "#777777" and yp.contrast_ratio(fixed, "#303030") >= 4.5
    # Bereits ausreichender Kontrast bleibt unverändert
    assert yp.ensure_contrast("#ffffff", "#000000", 4.5, "#ffffff") == "#ffffff"
    assert yp.shift_hue("#ff0000", 120) == "#00ff00"
    assert yp.is_hex_color("#a1B2c3") and not yp.is_hex_color("#abc") and not yp.is_hex_color(None)


# -----------------------------------------------------------------------------
# Stylesheet
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("skin_id", skin_ids())
def test_stylesheet_is_fully_resolved_and_uses_only_palette_colors(yp, skin_id):
    qss = yp.build_stylesheet(skin_id)
    assert "$" not in qss and "{}" not in qss
    palette = yp.build_palette(skin_id)
    allowed = {v.lower() for v in palette.values() if isinstance(v, str)}
    used = {m.group(0).lower() for m in HEX_ANY.finditer(qss)}
    assert used, "Stylesheet ohne Farben?"
    assert used <= allowed, sorted(used - allowed)
    assert "rgb(" not in qss and "rgba(" not in qss
    assert qss.count("{") == qss.count("}")


def test_stylesheet_template_has_no_literal_colors(yp):
    assert not HEX_ANY.search(yp.QSS_TEMPLATE.template)
    # Jeder Platzhalter ist ein bekannter Token
    palette = yp.build_palette(yp.DEFAULT_SKIN)
    names = set(re.findall(r"\$\{?([a-z_][a-z0-9_]*)\}?", yp.QSS_TEMPLATE.template)) - {"font_rule"}
    assert names and names <= set(palette), sorted(names - set(palette))
    # Die rohe Akzentfarbe steht nie direkt im Stylesheet, nur ihre abgesicherten Varianten
    assert "accent" not in names


def _color_literal_nodes(tree):
    """Alle String-Konstanten mit einem Farbwert samt den Knoten, in denen sie erlaubt sind."""
    allowed_ranges = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "register_skin":
            allowed_ranges.append((node.lineno, node.end_lineno))
        elif isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) in ("BRAND_COLORS", "_WHITE", "_BLACK") for t in node.targets):
            allowed_ranges.append((node.lineno, node.end_lineno))
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if HEX_ANY.search(node.value) or re.search(r"\brgba?\(", node.value):
                if not any(start <= node.lineno <= end for start, end in allowed_ranges):
                    offenders.append((node.lineno, node.value[:60]))
    return sorted(offenders)


def test_source_has_no_hardcoded_colors_outside_skin_definitions():
    """Schutz vor Rückfällen: Farben stehen nur in register_skin(...) und BRAND_COLORS.
    Wer einem setStyleSheet- oder IconFactory-Aufruf wieder ein "#rrggbb" mitgibt, scheitert hier."""
    source = (REPO_ROOT / "YPlayer.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert _color_literal_nodes(tree) == []

    # Es gibt genau einen setStyleSheet-Aufruf: das generierte Stylesheet des Fensters
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "setStyleSheet"]
    assert len(calls) == 1
    assert isinstance(calls[0].args[0], ast.Call) and calls[0].args[0].func.id == "build_stylesheet"


def test_color_literal_guard_detects_offenders():
    bad = ast.parse('btn.setStyleSheet("color: #38bdf8;")\nIconFactory.play("#090a0f", 22)\nx = "rgba(1, 2, 3, 0.5)"\n')
    assert [line for line, _ in _color_literal_nodes(bad)] == [1, 2, 3]
    good = ast.parse('register_skin("x", "X", "d", colors={"bg": "#000000"})\nIconFactory.play("on_accent", 22)\n')
    assert _color_literal_nodes(good) == []


# -----------------------------------------------------------------------------
# Symbole und generierte Grafiken
# -----------------------------------------------------------------------------
def _image_bytes(pixmap):
    image = pixmap.toImage()
    return bytes(image.constBits().asarray(image.sizeInBytes()))


def test_icons_take_their_color_from_the_active_skin(yp, qapp, restore_theme):
    from PyQt6.QtGui import QColor

    seen = set()
    for skin_id in yp.SKINS:
        yp.THEME.set(skin_id)
        image = yp.IconFactory.play("accent", 24).pixmap(24, 24).toImage()
        center = image.pixelColor(12, 12)
        assert center.name() == QColor(yp.THEME.color("accent")).name()
        seen.add(center.name())
    assert len(seen) > 1
    # Unbekannte Token fallen auf die Textfarbe zurück, fertige Hex-Werte bleiben
    assert yp.THEME.color("gibt_es_nicht") == yp.THEME.palette["text"]
    assert yp.THEME.color("#123456") == "#123456"


def test_generated_art_is_cached_and_differs_per_skin(yp, qapp, restore_theme):
    renders = {}
    for skin_id in yp.SKINS:
        yp.THEME.set(skin_id)
        hero = yp.ArtFactory.hero(400, 120)
        assert yp.ArtFactory.hero(400, 120) is hero, "Grafik wird zwischengespeichert"
        assert (hero.width(), hero.height()) == (400, 120)
        tiles = [yp.ArtFactory.mix_tile(i, 200, 100) for i in range(len(yp.MIX_TILE_HUES))]
        assert len({_image_bytes(t) for t in tiles}) == len(tiles), "jede Kachel hat ihre eigene Grafik"
        cover_a = yp.ArtFactory.cover("titel-a", 40, 40, 6)
        cover_b = yp.ArtFactory.cover("titel-b", 40, 40, 6)
        assert _image_bytes(cover_a) != _image_bytes(cover_b)
        assert not yp.ArtFactory.logo(30).isNull() and not yp.ArtFactory.brand_badge(64).isNull()
        assert not yp.ArtFactory.sidebar(248, 150).isNull()
        assert not yp.ArtFactory.empty_cover(64, 64, 8).isNull()
        renders[skin_id] = _image_bytes(hero)
    assert len(set(renders.values())) == len(renders)


def test_custom_art_painter_is_used(yp, qapp, restore_theme):
    calls = []

    def painter(p, w, h, rng, ink):
        calls.append((w, h))
        p.setBrush(ink(0.3))
        p.drawRect(0, 0, int(w * rng.random()), h)

    colors = dict(yp.SKINS[yp.DEFAULT_SKIN]["colors"])
    yp.register_skin("test_eigenes_motiv", "Testmotiv", "nur im Test", colors, art=painter, hero="surface", sidebar="motif")
    try:
        yp.THEME.set("test_eigenes_motiv")
        assert not yp.ArtFactory.hero(300, 100).isNull()
        assert not yp.ArtFactory.sidebar(248, 150).isNull()
        assert (300, 100) in calls and (248, 150) in calls
        assert yp.THEME.palette["hero_text"] == colors["text"]
    finally:
        del yp.SKINS["test_eigenes_motiv"]


@pytest.fixture
def temp_skin(yp, restore_theme):
    """Meldet für die Dauer eines Tests zusätzliche Skins an."""
    created = []

    def make(skin_id, base=None, colors=None, **options):
        merged = dict(yp.SKINS[base or yp.DEFAULT_SKIN]["colors"])
        merged.update(colors or {})
        yp.register_skin(skin_id, f"Test {skin_id}", "nur im Test", merged, **options)
        created.append(skin_id)
        return yp.build_palette(skin_id)

    yield make
    for skin_id in created:
        yp.SKINS.pop(skin_id, None)


def _tile_colors(palette, yp):
    return [(palette[f"mix{i}_a"], palette[f"mix{i}_b"]) for i in range(len(yp.MIX_TILE_HUES))]


def test_tile_colors_can_be_held_to_the_palette(yp, temp_skin):
    default = _tile_colors(yp.build_palette(yp.DEFAULT_SKIN), yp)
    # Ohne Farbton-Spreizung bleiben alle Kacheln im Farbton des Akzents, unterscheiden sich aber in der Helligkeit
    narrow = _tile_colors(temp_skin("t_spread0", tile_hue_spread=0.0), yp)
    assert narrow != default and len(set(narrow)) > 1
    # Ein Akzent ohne Farbton (Graustufen) ergibt trotzdem unterscheidbare Kacheln
    grey = _tile_colors(temp_skin("t_grau", colors={"accent": "#ffffff", "accent_alt": "#9c9c9c", "on_accent": "#111111"}), yp)
    assert len(set(grey)) > 1
    # Sättigungsgrenze
    muted = _tile_colors(temp_skin("t_matt", tile_saturation=0.3), yp)
    assert all(yp.color_saturation(color) <= 0.45 for pair in muted for color in pair)
    # Feste Farben (einzeln oder als Paar) werden reihum verwendet
    fixed = temp_skin("t_fest", tile_colors=["#6ee7b7", ("#bef264", "#5eead4")])
    assert fixed["mix0_a"] == fixed["mix2_a"] == fixed["mix4_a"]
    assert fixed["mix1_a"] == fixed["mix3_a"] and fixed["mix1_a"] != fixed["mix0_a"]
    for palette in (yp.build_palette(s) for s in ("t_spread0", "t_grau", "t_matt", "t_fest")):
        for a, b in _tile_colors(palette, yp):
            assert yp.contrast_ratio(palette["on_accent"], a) >= yp.CONTRAST_TEXT
            assert yp.contrast_ratio(palette["on_accent"], b) >= yp.CONTRAST_TEXT
    yp.THEME.set("t_fest")
    assert not yp.ArtFactory.cover("abc", 40, 40, 6).isNull()


def test_art_ink_choice_keeps_text_on_artwork_legible(yp, temp_skin):
    auto = yp.build_palette(yp.DEFAULT_SKIN)
    for choice in ("light", "dark", "accent", "accent_alt"):
        palette = temp_skin(f"t_ink_{choice}", art_ink=choice)
        ink = palette["art_ink"]
        for i in range(len(yp.MIX_TILE_HUES)):
            for stop in (palette[f"mix{i}_a"], palette[f"mix{i}_b"]):
                assert yp.contrast_ratio(stop, palette["on_accent"]) >= yp.CONTRAST_TEXT
                # auch dort, wo das Motiv mit voller erlaubter Deckkraft über der Fläche liegt
                covered = yp.mix_colors(stop, ink, yp.ART_INK_MAX_ALPHA)
                assert yp.contrast_ratio(covered, palette["on_accent"]) >= yp.CONTRAST_TEXT, (choice, stop)
    # Standard: unverändert der Gegenton zu on_accent
    assert auto["art_ink"] == yp._opposite_of(auto["on_accent"])


def test_painter_learns_context_through_ink_attributes(yp, qapp, temp_skin):
    seen = {}

    def painter(p, w, h, rng, ink):
        seen[ink.kind] = (ink(0.2).name(), ink.alt(0.2).name(), ink.is_dark)

    palette = temp_skin("t_kontext", art=painter, sidebar="motif", art_ink="dark")
    yp.THEME.set("t_kontext")
    yp.ArtFactory.hero(300, 100)
    yp.ArtFactory.mix_tile(0, 200, 100)
    yp.ArtFactory.cover("x", 40, 40, 4)
    yp.ArtFactory.sidebar(248, 150)
    assert set(seen) == {"hero", "tile", "cover", "sidebar"}
    assert seen["tile"] == ("#000000", palette["on_accent"], True)
    assert seen["sidebar"][0] == palette["accent"] and seen["sidebar"][1] == palette["accent_alt"]


def test_hero_surface_options(yp, temp_skin):
    plain = temp_skin("t_hero_a", hero="surface")
    strong = temp_skin("t_hero_b", hero="surface", hero_tint=0.4, hero_motif_color="accent_alt")
    assert plain["hero_ink"] == plain["accent"] and strong["hero_ink"] == strong["accent_alt"]
    assert plain["hero_a"] != strong["hero_a"]
    for palette in (plain, strong):
        assert yp.contrast_ratio(palette["hero_text"], palette["hero_a"]) >= yp.CONTRAST_TEXT
        assert yp.contrast_ratio(palette["hero_text"], palette["hero_b"]) >= yp.CONTRAST_TEXT


def test_accent_ui_and_groove_are_derived_to_be_visible(yp, temp_skin):
    # Ein Akzent, der sich kaum von den Flächen abhebt, wird für Bedienelemente nachgeschärft
    weak = temp_skin("t_schwach", colors={"accent": "#2b3550", "on_accent": "#ffffff"})
    assert weak["accent_ui"] != weak["accent"]
    for bg in yp.TEXT_BACKGROUND_TOKENS:
        assert yp.contrast_ratio(weak["accent_ui"], weak[bg]) >= yp.CONTRAST_UI
    # Reicht der Akzent aus, bleibt er unverändert
    default = yp.build_palette(yp.DEFAULT_SKIN)
    assert default["accent_ui"] == default["accent"]
    # Schwarzer Hintergrund: Rille und Scrollbalken bleiben erkennbar; eigene Rillenfarbe möglich
    black = temp_skin("t_schwarz", colors={"bg": "#000000", "bg_sidebar": "#000000", "bg_bar": "#000000"})
    assert yp.contrast_ratio(black["groove"], "#000000") >= yp.CONTRAST_UI
    assert yp.contrast_ratio(black["scrollbar"], "#000000") >= yp.CONTRAST_UI
    custom = temp_skin("t_rille", groove="#8090a0")
    assert custom["groove"] == "#8090a0"


def test_radius_scale_degrades_gracefully(yp, temp_skin):
    # Qt verwirft border-radius, sobald er die halbe Höhe überschreitet (das Element würde eckig)
    limits = {"r_nav": 15, "r_btn": 17, "r_btn_sm": 12, "r_tip": 13, "r_input": 21, "r_icon": 19, "r_item": 28, "r_card": 26}
    for radius in (0, 2, 8, 16, 24):
        palette = temp_skin(f"t_radius_{radius}", radius=radius)
        for token, limit in limits.items():
            assert 0 <= palette[token] <= limit, (radius, token)
        for size in yp.CONTROL_SIZES:
            assert palette[f"r_c{size}"] <= size // 2
        qss = yp.build_stylesheet(f"t_radius_{radius}")
        assert "$" not in qss


def test_skin_font_families(yp, qapp, window, temp_skin, monkeypatch):
    from PyQt6.QtGui import QFontInfo

    temp_skin("t_schrift", font_families=["DejaVu Sans Mono", 'Böse"; } * { color: red'])
    chain = yp.font_family_chain(yp.SKINS["t_schrift"]["font_families"])
    assert chain[0] == "DejaVu Sans Mono" and "Segoe UI" in chain
    assert all(re.fullmatch(r"[A-Za-z0-9 _.-]+", family) for family in chain)
    # Die Regel nennt jede Familie in Anführungszeichen, gefolgt von der Standard-Ersatzkette
    rule = yp._font_rule(yp.SKINS["t_schrift"]["font_families"])
    assert rule.startswith("QWidget") and rule.count("{") == rule.count("}") == 1
    assert re.search(r"font-family: (.*);", rule).group(1) == ", ".join(f'"{family}"' for family in chain)
    assert yp._font_rule(None) == "" and yp._font_rule([]) == ""

    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    window.history = [make_track(1)]
    window.show()
    window.switch_view(yp.PAGE_HISTORY)

    def families(win):
        """Tatsächlich verwendete Schrift echter Kind-Widgets samt Größe und Stärke aus dem Stylesheet."""
        for _ in range(10):
            qapp.processEvents()
        row = win.list_hist.itemWidget(win.list_hist.item(0))
        widgets = {"nav": win.btn_nav_home, "row": row.title_lbl, "now_playing": win.current_title_lbl,
                   "search": win.search_input, "eyebrow": win.lbl_design_count, "account": win.lbl_google_username}
        result = {}
        for name, widget in widgets.items():
            widget.ensurePolished()
            result[name] = (QFontInfo(widget.font()).family(), widget.font().pixelSize(), widget.font().weight())
        return result

    default = families(window)
    expected = QFontInfo(yp.app_font(families=["DejaVu Sans Mono"])).family()

    # Live-Wechsel in den Skin mit eigener Schrift: sie kommt in den Kind-Widgets an
    window.set_skin("t_schrift", persist=False)
    assert window.font().families()[0] == "DejaVu Sans Mono"
    assert 'font-family: "DejaVu Sans Mono"' in window.styleSheet()
    assert "color: red" not in window.styleSheet()
    live = families(window)
    assert {name: value[0] for name, value in live.items()} == dict.fromkeys(live, expected)
    # Größen und Stärken der übrigen Regeln gelten weiter
    assert {name: value[1:] for name, value in live.items()} == {name: value[1:] for name, value in default.items()}

    # ... und zurück: ohne Angabe gilt überall wieder die Schrift der Anwendung
    window.set_skin(yp.DEFAULT_SKIN, persist=False)
    assert window.font().families() == qapp.font().families()
    assert "font-family" not in window.styleSheet()
    assert families(window) == default

    # Start direkt im Skin mit eigener Schrift
    yp.SETTINGS_FILE.write_text(json.dumps({"skin": "t_schrift"}), encoding="utf-8")
    win2 = yp.YPlayerWindow()
    try:
        monkeypatch.setattr(win2.thumb_pool, "start", lambda task, *a: None, raising=False)
        win2.history = [make_track(1)]
        win2.show()
        win2.switch_view(yp.PAGE_HISTORY)
        assert families(win2) == live
        win2.set_skin(yp.DEFAULT_SKIN, persist=False)
        assert families(win2) == default
    finally:
        close_window(win2)
        yp.SETTINGS_FILE.unlink(missing_ok=True)
    if expected == default["nav"][0]:
        pytest.skip("keine zweite Schrift installiert: Unterschied nicht prüfbar")


def test_message_boxes_are_german_plain_text_and_themed(yp, qapp, window):
    box = yp.QMessageBox.build(
        "question", window, "Titel", "<b>Fremdtext</b>",
        yp.QMessageBox.StandardButton.Yes | yp.QMessageBox.StandardButton.No | yp.QMessageBox.StandardButton.Cancel,
        yp.QMessageBox.StandardButton.No)
    try:
        assert box.button(yp.QMessageBox.StandardButton.Yes).text() == "Ja"
        assert box.button(yp.QMessageBox.StandardButton.No).text() == "Nein"
        assert box.button(yp.QMessageBox.StandardButton.Cancel).text() == "Abbrechen"
        assert box.defaultButton() is box.button(yp.QMessageBox.StandardButton.No)
        assert box.textFormat() == Qt.TextFormat.PlainText and box.text() == "<b>Fremdtext</b>"
        assert not box.iconPixmap().isNull()
    finally:
        box.deleteLater()
    ok = yp.QMessageBox.build("warning", window, "Titel", "Text")
    try:
        assert ok.button(yp.QMessageBox.StandardButton.Ok).text() == "OK"
    finally:
        ok.deleteLater()


def test_cover_label_shows_placeholder_without_faking_a_pixmap(yp, qapp):
    from PyQt6.QtGui import QPixmap

    cover = yp.CoverLabel(40, 40)
    cover.set_seed("abc")
    assert cover.pixmap().isNull()
    assert not cover.grab().isNull()
    pix = QPixmap(120, 68)
    pix.fill(Qt.GlobalColor.red)
    cover.setPixmap(pix)
    image = cover.grab().toImage()
    assert image.pixelColor(20, 20).red() > 200


def test_elided_label_keeps_text_and_escapes_tooltip(yp, qapp):
    label = yp.ElidedLabel('<img src="http://evil.invalid/x.png"> ein ziemlich langer Titel')
    assert label.textFormat() == Qt.TextFormat.PlainText
    label.resize(60, 20)
    label.grab()
    assert label.text().startswith("<img")
    tip = label.toolTip()
    assert tip.startswith("<qt>") and "<img" not in tip and "&lt;img" in tip
    label.resize(2000, 20)
    label.grab()
    assert label.toolTip() == ""


def test_status_label_derives_state_from_text(yp, qapp):
    label = yp.StatusLabel()
    label.setText("SPIELT")
    assert label.property("state") == "playing"
    label.setText("FEHLER: kaputt")
    assert label.property("state") == "error"
    label.setText("BEREIT")
    assert label.property("state") == "idle"


# -----------------------------------------------------------------------------
# Einstellungen und Wechsel zur Laufzeit
# -----------------------------------------------------------------------------
def test_sanitize_settings_validates_skin(yp):
    fn = yp.YPlayerWindow._sanitize_settings
    other = next(s for s in yp.SKINS if s != yp.DEFAULT_SKIN)
    assert fn({"skin": other})["skin"] == other
    for bad in ("gibt-es-nicht", "", 7, None, ["neon"], {"a": 1}, True):
        assert fn({"skin": bad})["skin"] == yp.DEFAULT_SKIN
    assert fn(None)["skin"] == yp.DEFAULT_SKIN
    assert yp.sanitize_skin_id(other) == other


def test_skin_from_settings_is_applied_at_startup(yp, qapp, restore_theme):
    other = next(s for s in yp.SKINS if s != yp.DEFAULT_SKIN)
    yp.SETTINGS_FILE.write_text(json.dumps({"skin": other}), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert yp.THEME.skin_id == other
        assert win.settings["skin"] == other
        assert win.styleSheet() == yp.build_stylesheet(other)
    finally:
        close_window(win)

    yp.SETTINGS_FILE.write_text(json.dumps({"skin": "unbekannt"}), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert yp.THEME.skin_id == yp.DEFAULT_SKIN
        assert win.styleSheet() == yp.build_stylesheet(yp.DEFAULT_SKIN)
    finally:
        close_window(win)
        yp.SETTINGS_FILE.unlink(missing_ok=True)


def test_set_skin_updates_stylesheet_icons_and_settings_without_touching_playback(yp, qapp, window, restore_theme, monkeypatch):
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    tracks = [make_track(i) for i in range(4)]
    window.queue = list(tracks)
    window.current_index = 2
    window.is_shuffle = True
    window.repeat_mode = "one"
    window.switch_view(yp.PAGE_QUEUE)
    for _ in range(5):
        qapp.processEvents()
    rows_before = [window.list_queue.itemWidget(window.list_queue.item(i)) for i in range(4)]
    source_before = window.player.source()

    for skin_id in yp.SKINS:
        qss_before = window.styleSheet()
        icon_before = window.btn_play_pause.icon().cacheKey()
        nav_icon_before = window.btn_nav_queue.icon().cacheKey()
        row_icon_before = rows_before[0].play_btn.icon().cacheKey()
        changed = skin_id != yp.THEME.skin_id

        assert window.set_skin(skin_id) == skin_id
        assert yp.THEME.skin_id == skin_id
        assert window.styleSheet() == yp.build_stylesheet(skin_id)
        assert json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))["skin"] == skin_id
        if changed:
            assert window.styleSheet() != qss_before
            assert window.btn_play_pause.icon().cacheKey() != icon_before
            assert window.btn_nav_queue.icon().cacheKey() != nav_icon_before
            # Bereits erzeugte Listenzeilen werden mit umgefärbt, nicht neu gebaut
            assert rows_before[0].play_btn.icon().cacheKey() != row_icon_before

        # Wiedergabezustand und Warteschlange bleiben unberührt
        assert window.queue == tracks and window.current_index == 2
        assert window.is_shuffle is True and window.repeat_mode == "one"
        assert window.player.source() == source_before
        assert window.content_stack.currentIndex() == yp.PAGE_QUEUE
        assert [window.list_queue.itemWidget(window.list_queue.item(i)) for i in range(4)] == rows_before
        assert bool(window.btn_shuffle.property("active")) and bool(window.btn_repeat.property("active"))

    # Ein neues Fenster ("Neustart") übernimmt den gespeicherten Skin
    last = yp.THEME.skin_id
    yp.THEME.set(yp.DEFAULT_SKIN)
    win2 = yp.YPlayerWindow()
    try:
        assert yp.THEME.skin_id == last and win2.styleSheet() == yp.build_stylesheet(last)
    finally:
        close_window(win2)
        yp.SETTINGS_FILE.unlink(missing_ok=True)


def test_set_skin_with_invalid_value_falls_back(yp, window, restore_theme):
    assert window.set_skin("gibt-es-nicht", persist=False) == yp.DEFAULT_SKIN
    assert window.set_skin(None, persist=False) == yp.DEFAULT_SKIN
    assert window.settings["skin"] == yp.DEFAULT_SKIN


def test_states_are_expressed_as_properties_not_inline_styles(yp, window):
    from PyQt6.QtWidgets import QWidget

    window.toggle_shuffle()
    assert window.btn_shuffle.property("active") is True
    window.toggle_shuffle()
    assert window.btn_shuffle.property("active") is False
    window.toggle_repeat()
    assert window.repeat_mode == "all" and window.btn_repeat.property("active") is True
    window.toggle_repeat()
    assert window.repeat_mode == "one" and window.btn_repeat.property("active") is True
    window.toggle_repeat()
    assert window.repeat_mode == "off" and window.btn_repeat.property("active") is False
    window.update_current_fav_ui(True)
    assert window.btn_fav_current.property("active") is True
    row = yp.TrackRowWidget(make_track(1), is_playing=True, is_fav=True)
    assert row.property("playing") is True and row.fav_btn.property("active") is True
    row.update_fav_icon(False)
    assert row.fav_btn.property("active") is False
    # Kein Widget des Fensters trägt ein eigenes Stylesheet
    assert [w.objectName() for w in window.findChildren(QWidget) if w.styleSheet()] == []


def test_app_font_has_fallback_families(yp, qapp):
    font = yp.app_font()
    families = font.families()
    assert len(families) >= 5 and "Segoe UI" in families and "DejaVu Sans" in families
    assert font.pointSize() == 10


def test_buttons_are_keyboard_accessible(yp, qapp, window):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtGui import QFocusEvent, QKeyEvent

    clicks = []
    btn = window.btn_shuffle
    btn.clicked.connect(lambda: clicks.append(1))
    qapp.sendEvent(btn, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    assert clicks == [1]
    # Der Fokusrahmen erscheint nur bei Tastatur-Fokus
    qapp.sendEvent(btn, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason))
    assert not btn.property("kbfocus")
    qapp.sendEvent(btn, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert btn.property("kbfocus") is True
    qapp.sendEvent(btn, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
    assert btn.property("kbfocus") is False


def test_readme_lists_every_registered_skin(yp):
    """Der Abschnitt "Designs" der README nennt jedes angemeldete Design mit seiner Kennung."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Designs\n", 1)[1].split("\n## ", 1)[0]
    listed = re.findall(r"^\| `([a-z][a-z0-9_]*)` \|", section, flags=re.MULTILINE)
    assert sorted(listed) == sorted(yp.SKINS), "README-Abschnitt 'Designs' und Registry weichen voneinander ab"
    for skin_id, skin in yp.SKINS.items():
        assert f"| `{skin_id}` | {skin['name']} |" in section


# -----------------------------------------------------------------------------
# Ein fehlerhafter Motiv-Zeichner darf die Oberfläche nicht zum Absturz bringen
# -----------------------------------------------------------------------------
def _distinct_pixels(pixmap):
    from PyQt6.QtGui import QImage

    image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    return {image.pixel(x, y) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)}


def test_broken_art_painter_falls_back_to_a_plain_fill_and_logs_once(yp, qapp, temp_skin, caplog):
    import logging

    calls = []

    def broken(painter, w, h, rng, ink):
        calls.append((w, h))
        painter.save()                                  # unausgeglichen: der Painter bleibt verstellt zurück
        painter.fillRect(0, 0, int(w), int(h // 2), ink(1.0))       # halb gemalt ...
        raise ZeroDivisionError("kaputter Zeichner")    # ... und dann gescheitert

    temp_skin("t_kaputt", art=broken, sidebar="motif", hero="surface")
    temp_skin("t_heil", sidebar="tint", hero="surface", art=lambda painter, w, h, rng, ink: None)
    yp.ArtFactory._failed_painters.clear()
    caplog.set_level(logging.WARNING, logger="yplayer")

    yp.THEME.set("t_heil")
    plain = {
        "hero": yp.ArtFactory.hero(600, 148), "mix": yp.ArtFactory.mix_tile(2, 300, 104),
        "cover": yp.ArtFactory.cover("abc", 64, 64, 6), "sidebar": yp.ArtFactory.sidebar(248, 150),
    }
    yp.THEME.set("t_kaputt")
    broken_art = {
        "hero": yp.ArtFactory.hero(600, 148), "mix": yp.ArtFactory.mix_tile(2, 300, 104),
        "cover": yp.ArtFactory.cover("abc", 64, 64, 6), "sidebar": yp.ArtFactory.sidebar(248, 150),
    }
    assert len(calls) == 4, "der Zeichner wurde für jede Fläche versucht"
    for name, pixmap in broken_art.items():
        assert not pixmap.isNull(), name
        # Nichts vom halb gemalten Motiv bleibt stehen: dasselbe Bild wie ohne Motiv
        assert pixmap.toImage() == plain[name].toImage(), name
    assert len(_distinct_pixels(broken_art["hero"])) > 1       # der Verlauf ist noch da

    warnings = [r for r in caplog.records if "t_kaputt" in r.getMessage()]
    assert len(warnings) == 1 and "ZeroDivisionError" in warnings[0].getMessage()

    # Auch die Miniatur der Design-Auswahl und ein ganzes Fenster überstehen den Skin
    assert not yp.SkinPreview.render("t_kaputt", 240, 150).isNull()
    assert len([r for r in caplog.records if "t_kaputt" in r.getMessage()]) == 1


def test_window_survives_a_skin_with_a_broken_painter(yp, qapp, window, temp_skin, monkeypatch):
    def broken(painter, w, h, rng, ink):
        raise RuntimeError("kaputt")

    temp_skin("t_kaputt2", art=broken, sidebar="motif", hero="accent")
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    window.history = [make_track(1), make_track(2)]
    window.resize(1100, 720)
    window.show()
    window.set_skin("t_kaputt2", persist=False)
    window.switch_view(yp.PAGE_HOME)
    window.refresh_home_view()
    assert not window.grab().isNull()
    window.switch_view(yp.PAGE_DESIGN)
    qapp.processEvents()
    assert not window.grab().isNull()
    assert yp.THEME.skin_id == "t_kaputt2"
    window.set_skin(yp.DEFAULT_SKIN, persist=False)
