"""Configuration persistante : config.json (sauvegarde automatique)."""
import json
import sys
from pathlib import Path

PROFILES = ["Performance (latence minimale)", "Équilibré", "Qualité (netteté + upscaling GPU)"]
SOURCE_MODES = ["Auto", "30 FPS fixe"]
TARGET_FPS = ["60", "75", "100", "120", "144"]
DISPLAY_MODES = ["Plein écran sans bordure", "Fenêtré"]
HOTKEYS = ["F10", "Ctrl+Alt+Space"]

DEFAULTS = {
    "window_title": "PS Remote Play",
    "monitor_index": -1,          # -1 = auto (moniteur de la fenêtre cible)
    "enabled": True,
    "profile": PROFILES[0],
    "source_fps": SOURCE_MODES[0],
    "target_fps": "120",
    "upscaling": False,
    "sharpness": 0.5,
    "display_mode": DISPLAY_MODES[0],
    "hotkey": HOTKEYS[0],
    "hide_ui_on_start": True,
    "click_through": True,        # la fenêtre de rendu laisse passer clics/focus vers Remote Play
}
CHOICES = {"profile": PROFILES, "source_fps": SOURCE_MODES, "target_fps": TARGET_FPS,
           "display_mode": DISPLAY_MODES, "hotkey": HOTKEYS}
# Réglages qui imposent de redémarrer le moteur (les autres sont appliqués à chaud)
RESTART_KEYS = {"window_title", "monitor_index", "display_mode", "click_through"}


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


CONFIG_PATH = app_dir() / "config.json"


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key, default in DEFAULTS.items():
            if key not in raw:
                continue
            val = raw[key]
            if isinstance(default, bool):
                ok = isinstance(val, bool)
            elif isinstance(default, float):
                ok = isinstance(val, (int, float)) and not isinstance(val, bool)
            elif isinstance(default, int):
                ok = isinstance(val, int) and not isinstance(val, bool)
            else:
                ok = isinstance(val, str)
            if ok and (key not in CHOICES or val in CHOICES[key]):
                self.data[key] = val

    def save(self):
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def get(self, key):
        return self.data[key]

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def as_dict(self) -> dict:
        return dict(self.data)
