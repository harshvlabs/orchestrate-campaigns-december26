import json
import os
import re
from pathlib import Path
from threading import RLock


class AppConfig:
    _instance = None
    _lock = RLock()

    def __new__(cls, *args, **kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
            return cls._instance

    def __init__(self, config_path=None):
        with self._lock:
            if getattr(self, "_initialized", False):
                return

            if config_path is None:
                config_path = Path(__file__).resolve().parent / "config" / "appsettings.json"
            elif not os.path.isabs(config_path):
                config_path = Path(__file__).resolve().parent.parent / config_path

            self.config_path = str(config_path)
            self.settings = {}
            self.load_config()
            self._initialized = True

    def load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    self.settings = self._resolve_environment_values(json.load(f))
            except (OSError, json.JSONDecodeError) as error:
                print(f"Error loading config: {error}")
        else:
            print(f"Config file not found: {self.config_path}")

    @classmethod
    def _resolve_environment_values(cls, value):
        if isinstance(value, dict):
            return {
                key: cls._resolve_environment_values(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [cls._resolve_environment_values(item) for item in value]
        if isinstance(value, str):
            match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value)
            if match:
                return os.getenv(match.group(1))
        return value

    def get(self, key, default=None):
        with self._lock:
            keys = key.split(".")
            data = self.settings
            for k in keys:
                if isinstance(data, dict) and k in data:
                    data = data[k]
                else:
                    return default
            return data if data is not None else default
    