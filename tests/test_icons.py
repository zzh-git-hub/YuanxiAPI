from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from yuanxi_api import gui


def test_source_icon_order_and_missing(tmp_path, monkeypatch):
    project = tmp_path / "source"
    (project / "assets").mkdir(parents=True)
    monkeypatch.setattr(gui, "__file__", str(project / "yuanxi_api" / "gui.py"))
    monkeypatch.setattr(gui, "sys", SimpleNamespace(frozen=False, _MEIPASS=str(tmp_path)))
    (tmp_path / "YuanxiAPI.ico").touch()
    assert gui.find_icon() is None

    for name in ("assets/YuanxiAPI.ico", "app.ico", "YuanxiAPI.ico"):
        icon = project / name
        icon.touch()
        assert gui.find_icon() == icon


def test_frozen_icon_prefers_executable_directory(tmp_path, monkeypatch):
    folder = tmp_path / "程序 目录!"
    bundle = folder / "_internal"
    bundle.mkdir(parents=True)
    runtime = SimpleNamespace(frozen=True, executable=str(folder / "元析API.exe"), _MEIPASS=str(bundle))
    monkeypatch.setattr(gui, "sys", runtime)
    (folder / "YuanxiAPI.ico").mkdir()
    assert gui.find_icon() is None
    (bundle / "YuanxiAPI.ico").touch()
    assert gui.find_icon() == bundle / "YuanxiAPI.ico"
    (folder / "app.ico").touch()
    assert gui.find_icon() == folder / "app.ico"
    del runtime._MEIPASS
    assert gui.find_icon() == folder / "app.ico"
    (folder / "app.ico").unlink()
    assert gui.find_icon() is None


def test_windows_icon_missing_invalid_and_valid(tmp_path, monkeypatch):
    runtime = SimpleNamespace(platform="win32", frozen=True, executable=str(tmp_path / "app.exe"))
    monkeypatch.setattr(gui, "sys", runtime)
    monkeypatch.setattr(gui, "ctypes", Mock())
    root = Mock()
    gui.set_window_icon(root)
    root.iconbitmap.assert_not_called()

    icon = tmp_path / "app.ico"
    icon.touch()
    root.iconbitmap.side_effect = gui.tk.TclError("invalid icon")
    gui.set_window_icon(root)
    root.iconbitmap.assert_called_once_with(default=str(icon))

    root.iconbitmap.reset_mock(side_effect=True)
    gui.ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID.side_effect = OSError
    gui.set_window_icon(root)
    root.iconbitmap.assert_called_once_with(default=str(icon))


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_non_windows_skips_icon(platform, monkeypatch):
    monkeypatch.setattr(gui, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(gui, "find_icon", Mock())
    root = Mock()
    gui.set_window_icon(root)
    gui.find_icon.assert_not_called()
    root.iconbitmap.assert_not_called()
