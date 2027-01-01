from test_skin_chooser import (  # noqa: F401
    audit_skins,
    build_audit_window,
    close_window,
    frozen_clock,
    grab_pages,
    pump,
)

LISTS = ("list_search", "list_queue", "list_hist")


def fontinfo(w):
    f = w.font()
    return (f.family(), f.pixelSize(), round(f.pointSizeF(), 2), f.weight(), f.styleName())


def bbox(a, b):
    xs, ys = [], []
    for y in range(a.height()):
        for x in range(a.width()):
            if a.pixel(x, y) != b.pixel(x, y):
                xs.append(x)
                ys.append(y)
    return (len(xs), min(xs), max(xs), min(ys), max(ys)) if xs else (0,)


def test_zz_debug(yp, qapp, frozen_clock):  # noqa: F811
    out = []
    picks = audit_skins(yp)
    sequence = picks[1:] + picks[:2]
    live = build_audit_window(yp, qapp, None, False)
    shots, fonts = [], []
    try:
        for skin_id in sequence:
            live.select_skin(skin_id)
            pump(qapp)
            shots.append(grab_pages(yp, qapp, live))
            fonts.append({n: fontinfo(getattr(live, n)) for n in LISTS})
    finally:
        close_window(live)
    pump(qapp, 5)
    for skin_id, s, lf in zip(sequence, shots, fonts, strict=True):
        yp.THEME.set(yp.DEFAULT_SKIN)
        fresh = build_audit_window(yp, qapp, skin_id, False)
        try:
            fshots = grab_pages(yp, qapp, fresh)
            ff = {n: fontinfo(getattr(fresh, n)) for n in LISTS}
        finally:
            close_window(fresh)
        pump(qapp, 5)
        out.append(f"SKIN {skin_id}")
        for n in LISTS:
            out.append(f"  font {n}: live={lf[n]} fresh={ff[n]}")
        for page in ("PAGE_SEARCH", "PAGE_PLAYLISTS", "PAGE_QUEUE", "PAGE_HISTORY"):
            a, b = s[page], fshots[page]
            out.append(f"  {page} size={a.width()}x{a.height()} diff(count,x0,x1,y0,y1)={bbox(a, b)}")
    raise AssertionError("DEBUGOUT\n" + "\n".join(out))
