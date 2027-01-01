from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile


def config_path() -> Path:
    override = os.getenv("YUANXI_API_CONFIG")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.getenv("APPDATA") or Path.home() / "AppData" / "Roaming"
        return Path(base) / "YuanxiAPI" / "config.json"
    base = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "yuanxi-api" / "config.json"


def generate_key() -> str:
    return "sk-yuanxi-" + secrets.token_urlsafe(32)


def parse_port(value: str | int) -> int:
    text = str(value).strip()
    if len(text) > 5 or not text.isascii() or not text.isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("端口必须是 1 到 65535 之间的整数")
    return int(text)


@dataclass
class Profile:
    name: str = "新上游"
    url: str = ""
    key: str = field(default="", repr=False)


@dataclass
class Settings:
    mode: str = "builtin"
    profiles: list[Profile] = field(default_factory=list)
    selected_profile: int = 0
    port: int = 8888
    local_key: str = field(default_factory=generate_key, repr=False)
    default_model: str = ""
    geometry: str = ""

    @property
    def profile(self) -> Profile | None:
        if 0 <= self.selected_profile < len(self.profiles):
            return self.profiles[self.selected_profile]
        return None

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        settings = cls(**data)
        if settings.mode not in ("builtin", "custom") or not isinstance(settings.profiles, list):
            raise ValueError("上游配置格式有误")
        settings.profiles = [Profile(**item) for item in settings.profiles]
        fields = [settings.local_key, settings.default_model, settings.geometry]
        for profile in settings.profiles:
            fields.extend((profile.name, profile.url, profile.key))
        if not all(isinstance(item, str) for item in fields) or not settings.local_key.strip():
            raise ValueError("配置字段格式有误")
        settings.port = parse_port(settings.port)
        if type(settings.selected_profile) is not int or settings.profile is None:
            settings.selected_profile = 0
        return settings


def save_config(settings: Settings, path: Path | None = None) -> None:
    target = path or config_path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = tempfile.NamedTemporaryFile(
        dir=target.parent, mode="w", encoding="utf-8", delete=False
    )
    temporary = Path(output.name)
    try:
        with output:
            json.dump(asdict(settings), output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def load_config(path: Path | None = None) -> Settings:
    target = path or config_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        settings = Settings.from_dict(data)
        if "local_key" in data:
            return settings
    except FileNotFoundError:
        settings = Settings()
    except (ValueError, TypeError, RecursionError):
        target.replace(target.with_suffix(target.suffix + ".bak"))
        settings = Settings()
    save_config(settings, target)
    return settings
