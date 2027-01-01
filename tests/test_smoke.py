def test_module_imports(yp):
    assert callable(yp.main)


def test_window_constructs(window):
    assert window.windowTitle()
