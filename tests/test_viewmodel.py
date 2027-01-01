import importlib
import tkinter as tk

import pytest

from yuanxi_api.config import Settings
from yuanxi_api.viewmodel import Editor, access_urls, window_geometry


def test_headless_gui_import(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected window")

    monkeypatch.setattr(tk, "Tk", forbidden)
    assert importlib.import_module("yuanxi_api.gui").Layout


@pytest.mark.parametrize("value", ["", "larger", "10x10+30+120", "800x620+0+30", "980x500+60+90",
                                   "780x520-12+30", "1180x760+0+0"])
def test_geometry_fallback(value):
    assert window_geometry(value, 1024, 640) == "942x576+41+32"


def test_geometry_restore_and_cap():
    assert window_geometry("800x600+1+20", 1024, 640) == "800x600+1+20"
    assert window_geometry("", 1920, 1080) == "1180x760+370+160"


def test_access_urls():
    assert access_urls(["10.0.0.1", "10.8.0.1"], 8888) == [
        "http://10.0.0.1:8888/v1", "http://10.8.0.1:8888/v1",
    ]
    assert access_urls([], 9999) == ["http://127.0.0.1:9999/v1"]


def test_profile_edit_selection_and_delete():
    state = Settings(default_model="previous")
    editor = Editor(state)
    editor.set_mode("custom")
    assert not state.default_model and state.profile is None
    editor.add_profile()
    editor.edit_profile("one", "http://one", "first")
    state.default_model = "saved"
    editor.edit_profile("renamed", "http://one", "first")
    assert state.default_model == "saved"
    editor.add_profile()
    assert not state.default_model and state.selected_profile == 1
    editor.edit_profile("two", "http://two", "second")
    editor.select_profile(0)
    assert state.profile.name == "renamed" and state.profile.key == "first"
    editor.delete_profile()
    assert state.profile.name == "two"
    editor.delete_profile()
    assert not state.profiles and state.profile is None


def test_filter_and_ignore_outdated_results():
    editor = Editor(Settings())
    results = [{"id": "Beta"}, {"id": "alpha"}, {"id": "Beta"}, {"id": None}, {"id": ""}, {}]
    assert editor.set_models(results, 0)
    assert editor.filtered(" a ") == ["alpha", "Beta"]
    assert editor.filtered("beTA") == ["Beta"]
    editor.set_mode("custom")
    assert not editor.set_models(results, 0)
    assert not editor.models
    editor.add_profile()
    revision = editor.revision
    editor.edit_profile("test", "http://host", "new")
    assert not editor.set_models(results, revision)
