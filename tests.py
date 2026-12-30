# Тесты AleievPlay Now Playing 2.0.0: чистые функции без живой музыки и окна.
import importlib.util
import json
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from importlib.machinery import SourceFileLoader

spec = importlib.util.spec_from_loader(
    "nowplaying", SourceFileLoader("nowplaying", "app.pyw")
)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
src = Path("app.pyw").read_text(encoding="utf-8")

assert app.VERSION == "2.0.0"

# Темы: 8 штук, главная чёрно-болотная, графита и янтаря нет.
assert len(app.THEMES) == 8
assert next(iter(app.THEMES)) == "swamp"
assert app.THEMES["swamp"]["bg"] == "#0E1A13"
assert app.DEFAULT_SETTINGS["theme"] == "swamp"
assert "#D98E4A" not in src and "#14161A" not in src
assert all("графит" not in t["label"].lower() for t in app.THEMES.values())

# Старый конфиг 1.x: тема-графит превращается в болотную, новые ключи
# (трей/автозапуск/появление/время) получают безопасные значения.
old = app.sanitize_settings({
    "theme": "warm_graphite", "size": 32, "visible": 10,
    "bg": "#14161A", "accent": "#D98E4A",
})
assert old["theme"] == "swamp"
assert old["size"] == 32 and old["visible"] == 10
assert old["close_to_tray"] is False and old["autostart"] is False
assert old["fade_in"] == app.DEFAULT_SETTINGS["fade_in"]
assert old["show_time"] is True
assert old["custom_presets"] == {}

# Мусор не ломает программу, значения ограничиваются.
clean = app.sanitize_settings({
    "theme": "forest", "size": 999, "opacity": -2, "visible": "bad",
    "fade": 99, "fade_in": 99, "align": "diagonal",
    "bg": "not-a-color", "show_cover": 0, "close_to_tray": 1,
})
assert clean["theme"] == "forest"
assert clean["size"] == 56 and clean["opacity"] == 0.15
assert clean["visible"] == app.DEFAULT_SETTINGS["visible"]
assert clean["fade"] == 5 and clean["fade_in"] == 2
assert clean["align"] == "left"
assert clean["bg"] == app.THEMES["forest"]["bg"]
assert clean["show_cover"] is False and clean["close_to_tray"] is True

# Темы, свои цвета HEX и пресеты оформления.
themed = app.apply_theme(app.DEFAULT_SETTINGS, "ocean")
assert themed["accent"] == app.THEMES["ocean"]["accent"]
custom = app.sanitize_settings({**themed, "accent": "#abcdef"})
assert custom["accent"] == "#ABCDEF"
preset = app.style_preset({**app.DEFAULT_SETTINGS, "size": 40})
assert preset["size"] == 40 and "custom_presets" not in preset
with_presets = app.sanitize_settings({
    "custom_presets": {
        "Мой": {**preset, "size": 999, "bg": "bad"},
        "": preset,
        "Мусор": "не словарь",
    }
})
assert list(with_presets["custom_presets"]) == ["Мой"]
assert with_presets["custom_presets"]["Мой"]["size"] == 56
assert with_presets["custom_presets"]["Мой"]["bg"] == app.THEMES["swamp"]["bg"]

# План видимости/затухания.
plan = app.visibility_plan(app.DEFAULT_SETTINGS, "no_session")
assert plan["hidden"] is True and plan["visible_seconds"] == 8
plan = app.visibility_plan(
    {**app.DEFAULT_SETTINGS, "hide_when_paused": True, "visible": 0,
     "fade": 2.5, "fade_in": 0.5}, "paused")
assert plan == {"hidden": True, "visible_seconds": 0,
                "fade_in": 0.5, "fade_out": 2.5}
plan = app.visibility_plan(app.DEFAULT_SETTINGS, "playing")
assert plan["hidden"] is False

# Сохранение/загрузка настроек, включая трей и автозапуск.
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "config.json"
    saved = app.save_settings(
        {**app.DEFAULT_SETTINGS, "visible": 12, "close_to_tray": True,
         "custom_presets": {"Мой": preset}}, path)
    loaded = app.load_settings(path)
    assert saved["visible"] == loaded["visible"] == 12
    assert loaded["close_to_tray"] is True
    assert loaded["custom_presets"]["Мой"]["size"] == 40
    assert not path.with_suffix(".tmp").exists()

# Статусы Windows, прогресс, время.
assert app.playback_status_name(4) == "playing"
assert app.playback_status_name("Paused") == "paused"
assert app.playback_status_name("Something.Playing") == "playing"
assert app.progress_percent(30, 120) == 25
assert app.progress_percent(999, 120) == 100
assert app.progress_percent(10, 0) == 0
assert app.format_time(125) == "2:05"
assert app.format_time(3725) == "1:02:05"
pos, dur = app.live_position(
    {"position": 10, "duration": 100, "playing": True,
     "position_updated_at": 1000}, now=1015)
assert (pos, dur) == (25, 100)

# Трей: план закрытия окна.
assert app.close_plan(True, True) == "tray"
assert app.close_plan(True, False) == "exit"
assert app.close_plan(False, True) == "exit"
icon = app.make_tray_icon_image(64)
if icon is not None:  # Pillow есть в requirements
    assert icon.size == (64, 64)

# Автозапуск: команда для exe и для pythonw + app.pyw.
assert app.autostart_command(
    executable=r"C:\Apps\AleievPlayNowPlaying.exe", frozen=True
) == r'"C:\Apps\AleievPlayNowPlaying.exe"'
cmd = app.autostart_command(
    executable=r"C:\Python312\python.exe", frozen=False,
    script=r"C:\Apps\app.pyw")
assert cmd == r'"C:\Python312\pythonw.exe" "C:\Apps\app.pyw"'


class FakeRegistry:
    """Мок winreg: тот же интерфейс, что использует программа."""
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, root, path, reserved, access):
        assert root == self.HKEY_CURRENT_USER and path == app.RUN_KEY
        return ("key", path)

    def CreateKey(self, root, path):
        assert root == self.HKEY_CURRENT_USER and path == app.RUN_KEY
        return ("key", path)

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        assert kind == self.REG_SZ
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]

    def CloseKey(self, key):
        pass


fake = FakeRegistry()
assert app.get_autostart(registry=fake) is False
assert app.set_autostart(True, registry=fake, command='"C:\\NP.exe"') is True
assert fake.values[app.AUTOSTART_NAME] == '"C:\\NP.exe"'
assert app.get_autostart(registry=fake) is True
assert app.set_autostart(False, registry=fake) is True
assert app.get_autostart(registry=fake) is False
# Повторное выключение не падает.
assert app.set_autostart(False, registry=fake) is True

# Регрессия лампы 2.0.0: свои методы не перекрывают методы Tk/CTk
# (def state(self) ронял exe при старте на Windows).
forbidden = {"state", "config", "configure", "title", "geometry", "destroy",
             "update", "bind", "bind_all", "focus", "focus_get", "withdraw",
             "deiconify", "lift", "mainloop", "after", "protocol",
             "clipboard_clear", "clipboard_append", "winfo_width"}
own_methods = {name for name, value in vars(app.App).items()
               if callable(value)}
assert not (own_methods & forbidden), own_methods & forbidden
assert app.App.state.__qualname__.split(".")[0] in ("CTk", "Tk", "Misc", "Wm")

# Плашка содержит обложку, исполнителя, появление/затухание и прогресс.
for marker in ["cover", "artist", "visible", "fade", "fade_in", "show_time",
               "progressBar", "show_nonce", "hide_when_paused",
               "hide_when_stopped"]:
    assert marker in app.OVERLAY_HTML, marker

# HTTP: плашка, состояние, здоровье и 404.
server = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler())
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
base = f"http://127.0.0.1:{server.server_port}"
try:
    with urllib.request.urlopen(base + "/", timeout=3) as response:
        assert response.status == 200
        assert "AleievPlay Now Playing" in response.read().decode()
    with urllib.request.urlopen(base + "/state", timeout=3) as response:
        state = json.loads(response.read())
        assert state["overlay_url"] == app.OVERLAY_URL
        assert state["version"] == "2.0.0"
        assert "source_status" in state and "cover" in state
        assert "fade_in" in state and "show_time" in state
    with urllib.request.urlopen(base + "/health", timeout=3) as response:
        health = json.loads(response.read())
        assert health["ok"] is True and health["version"] == "2.0.0"
    try:
        urllib.request.urlopen(base + "/missing", timeout=3)
        raise AssertionError("404 expected")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
finally:
    server.shutdown()
    server.server_close()

print("tests ok")
