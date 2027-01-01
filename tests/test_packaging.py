import os
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_headless_help(monkeypatch, capsys):
    from yuanxi_api.__main__ import main

    monkeypatch.setattr(sys, "argv", ["yuanxi_api", "--help"])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 0
    assert "元析API" in capsys.readouterr().out


def test_packaged_entry_point_without_package_context(monkeypatch):
    from yuanxi_api import gui

    launch = Mock()
    monkeypatch.setattr(gui, "run", launch)
    monkeypatch.setattr(sys, "argv", ["元析API.exe"])
    runpy.run_path(str(ROOT / "yuanxi_api" / "__main__.py"), run_name="__main__")
    launch.assert_called_once_with()


@pytest.mark.parametrize("name", ["run.bat", "build.bat"])
def test_windows_batch_bytes(name):
    data = (ROOT / name).read_bytes()
    assert data.isascii()
    assert data.endswith(b"\r\n")
    assert data.count(b"\r\n") == data.count(b"\n") == data.count(b"\r")
    assert b"chcp" not in data.lower()


@pytest.mark.parametrize("name", ["run.bat", "build.bat"])
def test_windows_setup_and_failure_reporting(name):
    script = (ROOT / name).read_text(encoding="ascii")
    assert 'cd /d "%~dp0"' in script
    assert 'if exist "%PY%" goto ' in script
    commands = [line for line in script.splitlines() if line.endswith(" -m venv .venv")]
    assert commands == [f"{launcher} -m venv .venv" for launcher in ("py -3.12", "py -3", "python")]
    assert "-r requirements.txt" in script
    normal, failure = script.split("\n:fail\n")
    assert normal.rstrip().endswith("exit /b 0")
    assert failure.startswith('set "EXIT_CODE=%ERRORLEVEL%"')
    assert "%STEP% failed with exit code %EXIT_CODE%" in failure
    assert "pause\nexit /b %EXIT_CODE%" in failure


def test_windows_launch_skips_pip_when_imports_work():
    run = (ROOT / "run.bat").read_text(encoding="ascii")
    setup, launch = run.split("\n:launch\n")
    check = '"%PY%" -c "import fastapi, uvicorn, httpx, openai"'
    skip = 'if "%ERRORLEVEL%"=="0" goto launch'
    install = '"%PY%" -m pip install -r requirements.txt'
    assert setup.index(check) < setup.index(skip) < setup.index(install)
    assert run.count("-m pip install") == 1
    guard = 'if not "%ERRORLEVEL%"=="0" goto fail'
    assert f"{install}\n{guard}" in setup
    assert f'"%PY%" -m yuanxi_api\n{guard}\nexit /b 0' in launch
    assert "pause" not in run.split("\n:fail\n")[0]


def test_windows_build_contract():
    build = (ROOT / "build.bat").read_text(encoding="ascii")
    assert "--windowed" in build and "--onedir" in build
    assert "--name YuanxiAPI" in build
    for package in ("uvicorn", "fastapi", "openai"):
        assert "--collect-all " + package in build
    dependencies = (ROOT / "requirements.txt").read_text().splitlines()
    assert {line.split(">=")[0] for line in dependencies} == {"fastapi", "uvicorn", "httpx", "openai"}


def test_windows_build_renames_executable(tmp_path):
    build = (ROOT / "build.bat").read_text(encoding="ascii")
    prefix = '"%PY%" -c "'
    command, = [line for line in build.splitlines() if line.startswith(prefix)]
    assert command.endswith('"')
    folder = tmp_path / "dist" / "YuanxiAPI"
    folder.mkdir(parents=True)
    source = folder / "YuanxiAPI.exe"
    target = folder / "元析API.exe"
    source.write_bytes(b"new build")
    target.write_bytes(b"old build")
    subprocess.run([sys.executable, "-B", "-c", command[len(prefix):-1]], cwd=tmp_path,
                   env={**os.environ, "PYTHONPATH": str(ROOT)}, check=True)
    assert not source.exists()
    assert target.read_bytes() == b"new build"


def test_windows_build_optional_icon():
    build = (ROOT / "build.bat").read_text(encoding="ascii")
    setup, command = build.split("-m PyInstaller", 1)
    assert "DisableDelayedExpansion" in setup
    assert 'set "ICON_ARGS="' in setup
    assert r"for %%I in (YuanxiAPI.ico app.ico assets\YuanxiAPI.ico)" in setup
    assert 'if not defined ICON_ARGS if exist "%%I"' in setup
    assert '--icon "%%I" --add-data "%%I;."' in setup
    assert "if not defined ICON_ARGS echo No icon found" in setup
    assert "put YuanxiAPI.ico next to build.bat" in setup
    assert "%ICON_ARGS%" in command.split("\nif not", 1)[0]
