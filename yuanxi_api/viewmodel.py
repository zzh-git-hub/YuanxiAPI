import re

from .config import Profile, Settings


MODES = {"builtin": "免费内置网关", "custom": "自定义上游"}


def window_geometry(saved: str, width: int, height: int) -> str:
    match = re.fullmatch(r"(\d{1,5})x(\d{1,5})\+(\d{1,5})\+(\d{1,5})", saved)
    if match:
        wide, tall, left, top = map(int, match.groups())
        if wide >= 640 and tall >= 400 and left + wide <= width and top + tall <= height:
            return saved
    wide, tall = min(1180, int(width * 0.92)), min(760, int(height * 0.90))
    return f"{wide}x{tall}+{(width - wide) // 2}+{(height - tall) // 2}"


def access_urls(ips: list[str], port: int) -> list[str]:
    return [f"http://{ip}:{port}/v1" for ip in ips or ["127.0.0.1"]]


class Editor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.models: list[str] = []
        self.revision = 0

    def _change_source(self) -> None:
        self.models.clear()
        self.settings.default_model = ""
        self.revision += 1

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("未知上游模式")
        if mode != self.settings.mode:
            self.settings.mode = mode
            self._change_source()

    def add_profile(self) -> None:
        profiles = self.settings.profiles
        profiles.append(Profile(name=f"上游 {len(profiles) + 1}"))
        self.select_profile(len(profiles) - 1)

    def select_profile(self, index: int) -> None:
        if not 0 <= index < len(self.settings.profiles):
            raise IndexError("未找到上游")
        if index != self.settings.selected_profile:
            self.settings.selected_profile = index
            self._change_source()

    def edit_profile(self, name: str, url: str, key: str) -> None:
        profile = self.settings.profile
        if profile is not None:
            if (url, key) != (profile.url, profile.key):
                self._change_source()
            profile.name, profile.url, profile.key = name, url, key

    def delete_profile(self) -> None:
        if self.settings.profile is not None:
            self.settings.profiles.pop(self.settings.selected_profile)
            self.settings.selected_profile = max(0, self.settings.selected_profile - 1)
            self._change_source()

    def set_models(self, models: list[dict], revision: int) -> bool:
        if revision != self.revision:
            return False
        names = (model.get("id") for model in models if isinstance(model, dict))
        self.models = sorted({name for name in names if isinstance(name, str) and name.strip()},
                             key=str.casefold)
        return True

    def filtered(self, query: str) -> list[str]:
        text = query.strip().casefold()
        return [name for name in self.models if text in name.casefold()]
