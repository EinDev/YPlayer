from test_skin_chooser import build_audit_window, close_window, frozen_clock, grab_pages, pump  # noqa: F401


def fontinfo(w):
    f = w.font()
    return (f.family(), f.pixelSize(), f.pointSizeF(), f.weight(), f.styleName())


def test_zz_debug(yp, qapp, frozen_clock):
    out = []
    live = build_audit_window(yp, qapp, None, False)
    try:
        live.select_skin("wald")
        pump(qapp)
        lf = {n: fontinfo(getattr(live, n)) for n in ("list_search", "list_queue", "list_history")}
        lshots = grab_pages(yp, qapp, live)
        lqss = len(live.styleSheet())
    finally:
        close_window(live)
    pump(qapp, 5)
    yp.THEME.set(yp.DEFAULT_SKIN)
    fresh = build_audit_window(yp, qapp, "wald", False)
    try:
        ff = {n: fontinfo(getattr(fresh, n)) for n in ("list_search", "list_queue", "list_history")}
        fshots = grab_pages(yp, qapp, fresh)
        fqss = len(fresh.styleSheet())
    finally:
        close_window(fresh)
    out.append(f"qss live={lqss} fresh={fqss}")
    for n in lf:
        out.append(f"font {n}: live={lf[n]} fresh={ff[n]}")
    for page in ("PAGE_SEARCH", "PAGE_QUEUE"):
        a, b = lshots[page], fshots[page]
        xs, ys = [], []
        for y in range(a.height()):
            for x in range(a.width()):
                if a.pixel(x, y) != b.pixel(x, y):
                    xs.append(x)
                    ys.append(y)
        box = f"x{min(xs)}-{max(xs)} y{min(ys)}-{max(ys)}" if xs else "none"
        out.append(f"{page} size={a.width()}x{a.height()} diffpix={len(xs)} bbox={box}")
    raise AssertionError("DEBUG\n" + "\n".join(out))
