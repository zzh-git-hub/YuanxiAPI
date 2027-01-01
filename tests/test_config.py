import json
import re

import pytest

from yuanxi_api import config
from yuanxi_api.config import Profile, Settings, config_path, load_config, parse_port, save_config


def test_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("YUANXI_API_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(config.sys, "platform", "linux")
    assert config_path() == tmp_path / "yuanxi-api/config.json"
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(config.sys, "platform", "win32")
    assert config_path() == tmp_path / "YuanxiAPI/config.json"


def test_first_launch_and_edit(monkeypatch, tmp_path):
    path = tmp_path / "user" / "settings.json"
    monkeypatch.setenv("YUANXI_API_CONFIG", str(path))
    initial = load_config()
    assert initial.port == 8888 and initial.mode == "builtin"
    assert re.fullmatch(r"sk-yuanxi-[\w-]{32,}", initial.local_key)
    assert load_config() == initial
    edited = Settings("custom", [Profile(), Profile("家中", "http://home", "private")],
                      1, 9090, initial.local_key, "my-model", "920x600+10+30")
    save_config(edited)
    assert load_config() == edited
    assert load_config().profile.name == "家中"
    assert "private" not in repr(edited) and edited.local_key not in repr(edited)
    assert json.loads(path.read_text(encoding="utf-8"))["local_key"] == initial.local_key
    assert config.generate_key() != initial.local_key


@pytest.mark.parametrize("content", [b"{", b"\xff", b"[]", b'{"port":0}', b'{"profiles":[5]}',
                                     b'{"local_key":""}', b'{"mode":"other"}'])
def test_corrupt(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_bytes(content)
    settings = load_config(path)
    assert settings.mode == "builtin" and settings.local_key
    assert path.with_suffix(".json.bak").read_bytes() == content
    assert load_config(path) == settings


def test_incomplete_config_gets_persistent_key(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"port": 7777, "selected_profile": 42}')
    settings = load_config(path)
    assert settings.port == 7777 and settings.profile is None
    assert settings == load_config(path)


def test_write_failure_keeps_previous_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    before = load_config(path)

    def fail(*args):
        raise OSError("disk error")

    monkeypatch.setattr(config.os, "replace", fail)
    with pytest.raises(OSError):
        save_config(Settings(), path)
    assert load_config(path) == before and list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("value", [0, 65536, -1, "", "3.5", True, "0x80"])
def test_port(value):
    with pytest.raises(ValueError):
        parse_port(value)
    assert parse_port(" 65535 ") == 65535 and parse_port(1) == 1
