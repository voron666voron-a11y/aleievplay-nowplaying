# AleievPlay Now Playing 2.0.0 — плашка текущего трека для стрима.
# Читает системную медиа-сессию Windows (Spotify, браузер, плееры) и отдаёт
# плашку браузерным источником для Streamlabs/OBS: http://127.0.0.1:8766/
# Настройки хранятся только на этом компьютере:
#   %APPDATA%\AleievPlayNowPlaying\config.json  (совместимо с версиями 1.x)
import asyncio
import base64
import json
import ntpath
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import customtkinter as ctk
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox
    from tkinter import font as tkfont
except ImportError:  # понятная подсказка вместо трейсбека
    if __name__ != "__main__":
        raise
    import tkinter as tk
    from tkinter import messagebox
    _r = tk.Tk(); _r.withdraw()
    messagebox.showerror(
        "AleievPlay Now Playing",
        "Не хватает библиотеки интерфейса CustomTkinter.\n\n"
        "Запусти готовый AleievPlayNowPlaying.exe из релиза или установи зависимость:\n"
        "pip install customtkinter")
    raise SystemExit(1)

APP_NAME = "AleievPlay Now Playing"
VERSION = "2.0.0"
HOST = "127.0.0.1"
PORT = 8766
OVERLAY_URL = f"http://{HOST}:{PORT}/"
AUTOSTART_NAME = "AleievPlayNowPlaying"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# --- тема интерфейса: почти чёрный с зелёным подтоном, болотный акцент ---
# Та же палитра, что в AleievPlay Lamp 2.0.1: одна насыщенная зелень — только
# акцент и главные действия, остальное матовые тёмные поверхности.
BG = "#070E0A"; PANEL = "#0E1A13"; PANEL2 = "#122118"; PANEL3 = "#182A1E"
BORDER = "#1F3628"; TEXT = "#E7EEE8"; MUTED = "#9DB3A4"; FAINT = "#6E8577"
ACCENT = "#3A6B4E"; ACCENT_HOVER = "#47805E"; ACCENT_SOFT = "#17301F"; ON_ACCENT = "#EDF5EE"
GREEN = "#5FA37C"; GREEN_HOVER = "#4E8F6A"; RED = "#C65D4E"; RED_HOVER = "#AD4E40"
FONT = "Segoe UI"

# Темы плашки: 8 штук, все пересобраны в тёмно-зелёной гамме.
# Ключи сохранены от 1.x, чтобы старый конфиг подхватывался.
THEMES = {
    "swamp": {"label": "Чёрно-болотная", "bg": "#0E1A13", "fg": "#E7EEE8",
              "accent": "#5FA37C", "muted": "#9DB3A4"},
    "forest": {"label": "Мох", "bg": "#122118", "fg": "#EDF5EE",
               "accent": "#7FA98C", "muted": "#A9C7B4"},
    "neon_night": {"label": "Тёмная сосна", "bg": "#081410", "fg": "#E3EFE6",
                   "accent": "#3E8E63", "muted": "#8FAE9B"},
    "sunset": {"label": "Олива", "bg": "#1A2013", "fg": "#F0F2E4",
               "accent": "#93A95C", "muted": "#B9C29A"},
    "ocean": {"label": "Эвкалипт", "bg": "#0D1D1A", "fg": "#E6F2EE",
              "accent": "#4E9B8A", "muted": "#9ABDB2"},
    "sakura": {"label": "Тёмный нефрит", "bg": "#0B1F18", "fg": "#EAF6EF",
               "accent": "#2F9E74", "muted": "#93BCA6"},
    "light_studio": {"label": "Светлый шалфей", "bg": "#E9EFE7", "fg": "#14231A",
                     "accent": "#3A6B4E", "muted": "#5C7263"},
    "mono": {"label": "Монохром", "bg": "#0A0D0B", "fg": "#F2F5F2",
             "accent": "#9DB3A4", "muted": "#8A968D"},
}
THEME_ALIASES = {"warm_graphite": "swamp"}  # «Тёплый графит» 1.x больше не используется

DEFAULT_SETTINGS = {
    "theme": "swamp",
    "bg": THEMES["swamp"]["bg"], "fg": THEMES["swamp"]["fg"],
    "accent": THEMES["swamp"]["accent"], "muted": THEMES["swamp"]["muted"],
    "size": 28, "cover_size": 72, "max_width": 760, "radius": 16,
    "opacity": 0.94, "visible": 8, "fade": 1.0, "fade_in": 0.35,
    "align": "left",
    "show_cover": True, "show_artist": True, "show_status": True,
    "show_progress": True, "show_time": True,
    "hide_when_paused": False, "hide_when_stopped": True,
    "shadow": True, "border": True,
    "close_to_tray": False, "autostart": False,
    "custom_presets": {},
}
STYLE_KEYS = (
    "theme", "bg", "fg", "accent", "muted", "size", "cover_size", "max_width",
    "radius", "opacity", "align", "show_cover", "show_artist", "show_status",
    "show_progress", "show_time", "shadow", "border",
)
BOOL_KEYS = (
    "show_cover", "show_artist", "show_status", "show_progress", "show_time",
    "hide_when_paused", "hide_when_stopped", "shadow", "border",
    "close_to_tray", "autostart",
)

MEDIA_DEFAULTS = {
    "title": "Ничего не играет", "artist": "", "album": "",
    "playing": False, "playback_status": "no_session",
    "source": "", "source_status": "waiting",
    "source_message": "Жду медиа-сессию Windows",
    "cover": "", "position": 0, "duration": 0,
    "position_updated_at": 0, "updated_at": 0, "show_nonce": 0, "demo": False,
}

_lock = threading.Lock()
_settings = dict(DEFAULT_SETTINGS)
_media = dict(MEDIA_DEFAULTS)
_server_error = ""
_demo_until = 0.0


def config_dir():
    """Папка настроек: AppData на Windows, ~/.config на других системах."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "AleievPlayNowPlaying"
    return Path.home() / ".config" / "AleievPlayNowPlaying"


def config_path():
    return config_dir() / "config.json"


def _clamp_number(value, low, high, default, integer=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    number = max(low, min(high, number))
    return int(round(number)) if integer else round(number, 3)


def _clean_color(value, default):
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip().upper()
    return default


def sanitize_settings(raw, _depth=0):
    """Безопасно приводит настройки из файла/интерфейса к рабочим значениям."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULT_SETTINGS)
    out["custom_presets"] = {}
    theme = THEME_ALIASES.get(raw.get("theme"), raw.get("theme"))
    if theme in THEMES:
        out["theme"] = theme
        for key in ("bg", "fg", "accent", "muted"):
            out[key] = THEMES[theme][key]
    for key in ("bg", "fg", "accent", "muted"):
        if key in raw:
            out[key] = _clean_color(raw.get(key), out[key])
    out["size"] = _clamp_number(raw.get("size"), 14, 56, out["size"], True)
    out["cover_size"] = _clamp_number(raw.get("cover_size"), 40, 160, out["cover_size"], True)
    out["max_width"] = _clamp_number(raw.get("max_width"), 320, 1600, out["max_width"], True)
    out["radius"] = _clamp_number(raw.get("radius"), 0, 48, out["radius"], True)
    out["opacity"] = _clamp_number(raw.get("opacity"), 0.15, 1.0, out["opacity"])
    out["visible"] = _clamp_number(raw.get("visible"), 0, 60, out["visible"], True)
    out["fade"] = _clamp_number(raw.get("fade"), 0, 5, out["fade"])
    out["fade_in"] = _clamp_number(raw.get("fade_in"), 0, 2, out["fade_in"])
    if raw.get("align") in ("left", "center", "right"):
        out["align"] = raw["align"]
    for key in BOOL_KEYS:
        if key in raw:
            out[key] = bool(raw[key])
    if _depth == 0 and isinstance(raw.get("custom_presets"), dict):
        presets = {}
        for name, value in list(raw["custom_presets"].items())[:30]:
            name = str(name).strip()[:40]
            if name and isinstance(value, dict):
                clean = sanitize_settings(value, _depth=1)
                presets[name] = {k: clean[k] for k in STYLE_KEYS}
        out["custom_presets"] = presets
    return out


def load_settings(path=None):
    path = Path(path) if path else config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return sanitize_settings({})
    return sanitize_settings(data)


def save_settings(settings, path=None):
    """Атомарно сохраняет только настройки, без данных текущего трека."""
    path = Path(path) if path else config_path()
    clean = sanitize_settings(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return clean


def apply_theme(settings, theme_name):
    out = sanitize_settings(settings)
    theme_name = THEME_ALIASES.get(theme_name, theme_name)
    if theme_name in THEMES:
        out["theme"] = theme_name
        for key in ("bg", "fg", "accent", "muted"):
            out[key] = THEMES[theme_name][key]
    return out


def style_preset(settings):
    clean = sanitize_settings(settings)
    return {k: clean[k] for k in STYLE_KEYS}


def visibility_plan(settings, playback_status):
    """План показа плашки: скрыта ли, сколько видна, длительности анимаций."""
    s = sanitize_settings(settings)
    hidden = False
    if s["hide_when_stopped"] and playback_status in ("no_session", "stopped", "closed"):
        hidden = True
    if s["hide_when_paused"] and playback_status == "paused":
        hidden = True
    return {"hidden": hidden, "visible_seconds": s["visible"],
            "fade_in": s["fade_in"], "fade_out": s["fade"]}


# ---------- трей и автозапуск (чистая логика, её проверяют tests.py) ----------
def close_plan(close_to_tray, tray_ready):
    """Что делает крестик окна: прячет в трей или завершает программу."""
    return "tray" if (close_to_tray and tray_ready) else "exit"


def autostart_command(executable=None, frozen=None, script=None):
    """Команда для реестра Run: готовый exe или pythonw + app.pyw."""
    executable = executable or sys.executable
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        return f'"{executable}"'
    pythonw = executable
    base = ntpath.basename(executable).lower()
    if base in ("python.exe", "python3.exe"):
        pythonw = ntpath.join(ntpath.dirname(executable), "pythonw.exe")
    script = script or os.path.abspath(__file__)
    return f'"{pythonw}" "{script}"'


def _winreg(registry=None):
    if registry is not None:
        return registry
    import winreg  # только Windows
    return winreg


def get_autostart(registry=None):
    """True/False по реальному реестру, None если реестр недоступен."""
    try:
        reg = _winreg(registry)
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_READ)
        try:
            value, _ = reg.QueryValueEx(key, AUTOSTART_NAME)
            return bool(value)
        except FileNotFoundError:
            return False
        finally:
            reg.CloseKey(key)
    except Exception:
        return None


def set_autostart(enabled, registry=None, command=None):
    """Включает/выключает автозапуск в HKCU\\...\\Run. True при успехе."""
    try:
        reg = _winreg(registry)
        key = reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY)
        try:
            if enabled:
                reg.SetValueEx(key, AUTOSTART_NAME, 0, reg.REG_SZ,
                               command or autostart_command())
            else:
                try:
                    reg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        finally:
            reg.CloseKey(key)
        return True
    except Exception:
        return False


def tray_modules():
    """(pystray, PIL.Image, PIL.ImageDraw) или (None, None, None)."""
    try:
        import pystray
        from PIL import Image, ImageDraw
        return pystray, Image, ImageDraw
    except Exception:
        return None, None, None


def make_tray_icon_image(size=64):
    """Иконка трея кодом: тёмно-зелёная плашка и болотная нота."""
    _pystray, Image, ImageDraw = tray_modules()
    if Image is None:
        return None
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, size - 3, size - 3], radius=size // 5,
                        fill="#0E1A13", outline="#3A6B4E", width=max(2, size // 24))
    # нота: головка, ножка и флажок
    cx, cy = size * 0.40, size * 0.68
    rx, ry = size * 0.17, size * 0.13
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill="#5FA37C")
    stem_x = cx + rx - max(2, size // 20)
    d.rectangle([stem_x, size * 0.22, stem_x + max(3, size // 16), cy],
                fill="#5FA37C")
    d.polygon([(stem_x, size * 0.22), (size * 0.78, size * 0.32),
               (size * 0.78, size * 0.48), (stem_x, size * 0.38)],
              fill="#7FA98C")
    return img


def playback_status_name(value):
    """Нормализует enum Windows в понятный статус."""
    if value is None:
        return "unknown"
    text = str(value).strip().lower()
    mapping = {
        "0": "closed", "1": "opened", "2": "changing", "3": "stopped",
        "4": "playing", "5": "paused",
        "closed": "closed", "opened": "opened", "changing": "changing",
        "stopped": "stopped", "playing": "playing", "paused": "paused",
    }
    tail = text.rsplit(".", 1)[-1]  # winsdk: "...PlaybackStatus.PLAYING"
    return mapping.get(tail, mapping.get(text, "unknown"))


def progress_percent(position, duration):
    try:
        position = float(position)
        duration = float(duration)
    except (TypeError, ValueError):
        return 0.0
    if duration <= 0 or position <= 0:
        return 0.0
    return max(0.0, min(100.0, position / duration * 100.0))


def format_time(seconds):
    try:
        seconds = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        seconds = 0
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes}:{sec:02d}"


def live_position(media, now=None):
    pos = float(media.get("position") or 0)
    dur = float(media.get("duration") or 0)
    if media.get("playing") and media.get("position_updated_at"):
        pos += max(0.0, (now or time.time()) - float(media["position_updated_at"]))
    if dur > 0:
        pos = min(pos, dur)
    return pos, dur


def snapshot():
    with _lock:
        data = dict(_settings)
        data.update(_media)
        data["server_error"] = _server_error
        data["version"] = VERSION
        data["overlay_url"] = OVERLAY_URL
        return data


def update_settings(values):
    global _settings
    with _lock:
        merged = dict(_settings)
        merged.update(values or {})
        _settings = sanitize_settings(merged)
        return dict(_settings)


def update_media(values):
    with _lock:
        _media.update(values or {})
        _media["updated_at"] = time.time()
        return dict(_media)


def show_again():
    with _lock:
        _media["show_nonce"] = int(_media.get("show_nonce") or 0) + 1
        return _media["show_nonce"]


def start_demo(seconds=12):
    """Тестовый трек: проверить плашку без музыки и стрима."""
    global _demo_until
    _demo_until = time.time() + max(3, float(seconds))
    update_media({
        "title": "Тестовый трек AleievPlay", "artist": "Проверка плашки",
        "album": "Now Playing", "playing": True, "playback_status": "playing",
        "source": "Тест программы", "source_status": "demo",
        "source_message": "Тестовый режим", "cover": "",
        "position": 42, "duration": 180,
        "position_updated_at": time.time(), "demo": True,
    })
    show_again()


OVERLAY_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AleievPlay Now Playing</title>
<style>
  *{box-sizing:border-box}
  html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent;
    font-family:"Segoe UI",Arial,sans-serif}
  body{display:flex;align-items:flex-start;padding:18px}
  .card{display:flex;align-items:center;gap:16px;min-width:280px;padding:14px 18px;
    opacity:0;transform:translateY(10px);will-change:opacity,transform}
  .card.visible{transform:translateY(0)}
  .cover-wrap{flex:0 0 auto;display:flex;align-items:center;justify-content:center;
    overflow:hidden;background:rgba(255,255,255,.07)}
  .cover{width:100%;height:100%;object-fit:cover;display:block}
  .cover-fallback{line-height:1}
  .text{min-width:0;flex:1}
  .topline{display:flex;align-items:center;gap:8px;min-height:1em}
  .dot{width:.42em;height:.42em;border-radius:50%;flex:0 0 auto}
  .dot.playing{animation:pulse 1.6s ease-in-out infinite}
  @keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
  .status{font-size:.42em;font-weight:700;letter-spacing:.14em;text-transform:uppercase;
    white-space:nowrap}
  .title{font-weight:800;line-height:1.12;white-space:nowrap;overflow:hidden;
    text-overflow:ellipsis;letter-spacing:.01em}
  .artist{font-size:.62em;line-height:1.25;margin-top:.18em;white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis}
  .progress{height:5px;border-radius:99px;background:rgba(255,255,255,.16);
    overflow:hidden;margin-top:.45em}
  .progress-bar{height:100%;width:0;border-radius:99px;transition:width .7s linear}
  .times{display:flex;justify-content:space-between;font-size:.38em;margin-top:.25em;
    font-variant-numeric:tabular-nums}
</style></head>
<body>
  <main class="card" id="card" aria-live="polite">
    <div class="cover-wrap" id="coverWrap">
      <img class="cover" id="cover" alt="">
      <div class="cover-fallback" id="coverFallback">♪</div>
    </div>
    <section class="text">
      <div class="topline" id="topline">
        <span class="dot" id="dot"></span><span class="status" id="status"></span>
      </div>
      <div class="title" id="title">Ничего не играет</div>
      <div class="artist" id="artist"></div>
      <div class="progress" id="progress"><div class="progress-bar" id="progressBar"></div></div>
      <div class="times" id="times"><span id="pos">0:00</span><span id="dur">0:00</span></div>
    </section>
  </main>
<script>
const $=id=>document.getElementById(id);
const card=$('card'),cover=$('cover'),coverWrap=$('coverWrap'),
  coverFallback=$('coverFallback'),titleEl=$('title'),artistEl=$('artist'),
  statusEl=$('status'),dot=$('dot'),topline=$('topline'),
  progress=$('progress'),progressBar=$('progressBar'),times=$('times');
let lastKey='',lastPlaying=false,hideTimer=null,visibleNow=false,lastState=null;
function fmt(sec){sec=Math.max(0,Math.floor(Number(sec)||0));
  const h=Math.floor(sec/3600),m=Math.floor(sec%3600/60),s=sec%60;
  return h?h+':'+String(m).padStart(2,'0')+':'+String(s).padStart(2,'0')
          :m+':'+String(s).padStart(2,'0')}
function shouldHide(s){
  if(s.hide_when_stopped && ['no_session','stopped','closed'].includes(s.playback_status))return true;
  if(s.hide_when_paused && s.playback_status==='paused')return true;
  return false;
}
function setVisible(show,s){
  const fadeIn=Math.max(0,Number(s.fade_in)||0);
  const fadeOut=Math.max(0,Number(s.fade)||0);
  card.style.transition='opacity '+(show?fadeIn:fadeOut)+'s ease, transform .35s ease';
  card.style.opacity=show?String(s.opacity):'0';
  card.classList.toggle('visible',show);
  visibleNow=show;
}
function scheduleHide(s){
  clearTimeout(hideTimer);
  if(Number(s.visible)>0){
    hideTimer=setTimeout(()=>{if(lastState)setVisible(false,lastState)},
      Number(s.visible)*1000);
  }
}
function show(s){setVisible(true,s);scheduleHide(s)}
function apply(s){
  lastState=s;
  document.body.style.justifyContent=
    s.align==='center'?'center':(s.align==='right'?'flex-end':'flex-start');
  card.style.background=s.bg;card.style.color=s.fg;
  card.style.borderRadius=s.radius+'px';card.style.fontSize=s.size+'px';
  card.style.maxWidth=s.max_width+'px';card.style.width='min('+s.max_width+'px,calc(100vw - 36px))';
  card.style.border=s.border?'1px solid '+s.accent+'55':'1px solid transparent';
  card.style.boxShadow=s.shadow?'0 14px 38px rgba(0,0,0,.42)':'none';
  coverWrap.style.width=s.cover_size+'px';coverWrap.style.height=s.cover_size+'px';
  coverWrap.style.borderRadius=Math.max(6,Math.round(s.radius*.65))+'px';
  coverWrap.style.display=s.show_cover?'flex':'none';
  coverFallback.style.color=s.accent;coverFallback.style.fontSize=Math.round(s.cover_size*.52)+'px';
  if(s.cover){if(cover.src!==s.cover)cover.src=s.cover;cover.style.display='block';coverFallback.style.display='none'}
  else{cover.removeAttribute('src');cover.style.display='none';coverFallback.style.display='block'}
  titleEl.textContent=s.title||'Без названия';
  artistEl.textContent=s.artist||'';
  artistEl.style.color=s.muted;
  artistEl.style.display=(s.show_artist&&s.artist)?'block':'none';
  topline.style.display=s.show_status?'flex':'none';
  dot.style.background=s.playing?s.accent:s.muted;
  dot.classList.toggle('playing',!!s.playing);
  statusEl.style.color=s.muted;
  statusEl.textContent=s.playing?'Сейчас играет':
    (s.playback_status==='paused'?'Пауза':'Не играет');
  let pos=Number(s.position)||0;const dur=Number(s.duration)||0;
  if(s.playing&&s.position_updated_at){
    pos+=Math.max(0,Date.now()/1000-Number(s.position_updated_at));
  }
  if(dur>0)pos=Math.min(pos,dur);
  const pct=dur>0?Math.max(0,Math.min(100,pos/dur*100)):0;
  progress.style.display=(s.show_progress&&dur>0)?'block':'none';
  times.style.display=(s.show_progress&&s.show_time&&dur>0)?'flex':'none';
  times.style.color=s.muted;progressBar.style.background=s.accent;
  progressBar.style.width=pct+'%';
  $('pos').textContent=fmt(pos);$('dur').textContent=fmt(dur);
  const key=[s.title,s.artist,s.source,s.show_nonce].join('|');
  const resumed=!!s.playing&&!lastPlaying;
  if(shouldHide(s)){
    clearTimeout(hideTimer);setVisible(false,s);
  }else if(key!==lastKey||resumed){
    show(s);
  }else if(visibleNow){
    card.style.opacity=String(s.opacity);
  }
  lastKey=key;lastPlaying=!!s.playing;
}
async function update(){
  try{
    const r=await fetch('/state',{cache:'no-store'});
    if(r.ok)apply(await r.json());
  }catch(e){/* Источник мог перезапускаться; следующий опрос всё восстановит. */}
}
setInterval(update,700);update();
</script></body></html>"""


def make_handler():
    class Handler(BaseHTTPRequestHandler):
        server_version = f"AleievPlayNowPlaying/{VERSION}"

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/state":
                body = json.dumps(snapshot(), ensure_ascii=False).encode("utf-8")
                content_type = "application/json; charset=utf-8"
                status = 200
            elif path == "/health":
                data = snapshot()
                body = json.dumps(
                    {"ok": True, "version": VERSION,
                     "source_status": data["source_status"],
                     "source": data["source"],
                     "playback_status": data["playback_status"]},
                    ensure_ascii=False).encode("utf-8")
                content_type = "application/json; charset=utf-8"
                status = 200
            elif path in ("/", "/index.html", "/overlay"):
                body = OVERLAY_HTML.encode("utf-8")
                content_type = "text/html; charset=utf-8"
                status = 200
            elif path == "/favicon.ico":
                body = b""
                content_type = "image/x-icon"
                status = 204
            else:
                body = "Не найдено".encode("utf-8")
                content_type = "text/plain; charset=utf-8"
                status = 404
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, *_args):
            pass

    return Handler


def start_server():
    global _server_error
    try:
        server = ThreadingHTTPServer((HOST, PORT), make_handler())
    except OSError as exc:
        _server_error = f"Порт {PORT} занят. Возможно, программа уже запущена. ({exc})"
        update_media({"source_status": "server_error",
                      "source_message": _server_error})
        return None
    _server_error = ""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def _read_cover(properties):
    """Читает обложку; отсутствие картинки не должно ломать плашку."""
    try:
        thumbnail = properties.thumbnail
        if thumbnail is None:
            return ""
        stream = await thumbnail.open_read_async()
        size = int(stream.size)
        if size <= 0 or size > 3_000_000:
            return ""
        from winsdk.windows.storage.streams import Buffer, InputStreamOptions

        buffer = Buffer(size)
        await stream.read_async(buffer, size, InputStreamOptions.READ_AHEAD)
        raw = bytes(buffer)
        if not raw:
            return ""
        content_type = getattr(stream, "content_type", "") or "image/jpeg"
        if not str(content_type).startswith("image/"):
            content_type = "image/jpeg"
        return f"data:{content_type};base64," + base64.b64encode(raw).decode("ascii")
    except Exception:
        return ""


def _seconds(value):
    try:
        if hasattr(value, "total_seconds"):
            return max(0.0, float(value.total_seconds()))
        return max(0.0, float(value))
    except Exception:
        return 0.0


async def poll_media():
    """Следит за медиа-сессией Windows и не падает при её смене.

    Без winsdk (не Windows) честно сообщает, что медиа недоступно,
    а интерфейс и браузерный источник продолжают работать.
    """
    global _demo_until
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except Exception as exc:
        update_media({
            "source_status": "unavailable",
            "source_message": (
                "Медиа Windows недоступно. Программа рассчитана на Windows; "
                f"подробности: {exc}"),
        })
        return

    manager = None
    last_cover_key = None
    last_cover = ""
    while True:
        try:
            if time.time() < _demo_until:
                await asyncio.sleep(0.5)
                continue
            if _media.get("demo"):
                update_media({"demo": False})
            if manager is None:
                manager = await Manager.request_async()
            session = manager.get_current_session()
            if session is None:
                sessions = list(manager.get_sessions() or [])
                session = sessions[0] if sessions else None
                for candidate in sessions:
                    try:
                        info = candidate.get_playback_info()
                        if playback_status_name(info.playback_status) == "playing":
                            session = candidate
                            break
                    except Exception:
                        continue
            if session is None:
                last_cover_key = None
                last_cover = ""
                update_media({
                    "title": "Ничего не играет", "artist": "", "album": "",
                    "playing": False, "playback_status": "no_session",
                    "source": "", "source_status": "no_session",
                    "source_message": "Нет активной медиа-сессии. Включи музыку в Spotify, браузере или плеере.",
                    "cover": "", "position": 0, "duration": 0,
                    "position_updated_at": time.time(),
                })
                await asyncio.sleep(1)
                continue

            properties = await session.try_get_media_properties_async()
            playback = session.get_playback_info()
            status = playback_status_name(playback.playback_status)
            title = (getattr(properties, "title", "") or "Без названия").strip()
            artist = (getattr(properties, "artist", "")
                      or getattr(properties, "album_artist", "") or "").strip()
            album = (getattr(properties, "album_title", "") or "").strip()
            source = str(getattr(session, "source_app_user_model_id", "") or "Windows")
            cover_key = (source, title, artist, album)
            if cover_key != last_cover_key:
                last_cover = await _read_cover(properties)
                last_cover_key = cover_key

            position = 0.0
            duration = 0.0
            try:
                timeline = session.get_timeline_properties()
                position = _seconds(getattr(timeline, "position", 0))
                duration = _seconds(getattr(timeline, "end_time", 0))
            except Exception:
                pass

            update_media({
                "title": title, "artist": artist, "album": album,
                "playing": status == "playing", "playback_status": status,
                "source": source, "source_status": "connected",
                "source_message": "Источник подключён", "cover": last_cover,
                "position": position, "duration": duration,
                "position_updated_at": time.time(), "demo": False,
            })
            await asyncio.sleep(0.8)
        except Exception as exc:
            manager = None
            update_media({
                "source_status": "error",
                "source_message": f"Не удалось прочитать медиа Windows: {exc}",
            })
            await asyncio.sleep(2.5)


# ================= интерфейс =================
def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=14,
                        border_width=1, border_color=BORDER, **kw)


def label(parent, text, size=13, color=TEXT, weight="normal", **kw):
    return ctk.CTkLabel(parent, text=text, font=font(size, weight),
                        text_color=color, **kw)


def button(parent, text, command, primary=False, danger=False, width=None, size=13):
    if primary:
        fg, hover, tc = ACCENT, ACCENT_HOVER, ON_ACCENT
    elif danger:
        fg, hover, tc = "#3A1F1A", RED_HOVER, "#F0C9C2"
    else:
        fg, hover, tc = PANEL3, "#20382A", TEXT
    return ctk.CTkButton(parent, text=text, command=command,
                         font=font(size, "bold" if primary else "normal"),
                         fg_color=fg, hover_color=hover, text_color=tc,
                         corner_radius=10, height=38, width=width or 0,
                         border_width=0 if primary else 1, border_color=BORDER)


def entry(parent, width=120, show=""):
    return ctk.CTkEntry(parent, width=width, height=38, show=show, font=font(13),
                        fg_color=BG, border_color=BORDER, text_color=TEXT,
                        corner_radius=10)


def slider_widget(parent, frm, to, command, steps=None):
    return ctk.CTkSlider(parent, from_=frm, to=to, command=command, width=110,
                         number_of_steps=steps, height=22, corner_radius=8,
                         fg_color=PANEL3, progress_color=ACCENT,
                         button_color="#7FA98C", button_hover_color="#93BC9F")


def switch_widget(parent, text, command):
    return ctk.CTkSwitch(parent, text=text, command=command, font=font(13),
                         fg_color=PANEL3, progress_color=ACCENT,
                         button_color=TEXT, button_hover_color=TEXT,
                         text_color=TEXT)


def blend(hex_color, other, ratio):
    """Смешивает два #RRGGBB: ratio=1 — первый цвет, 0 — второй."""
    def rgb(h):
        h = h.lstrip("#")
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    a, b = rgb(hex_color), rgb(other)
    return "#" + "".join(
        f"{round(a[i] * ratio + b[i] * (1 - ratio)):02X}" for i in range(3))


# key: (заголовок, подсказка, мин, макс, шаг, масштаб хранения, единица, знаков)
SLIDER_SPECS = {
    "visible": ("Видимо секунд", "0 — всегда на экране", 0, 60, 1, 1, "сек", 0),
    "fade_in": ("Появление", "плавность появления", 0, 2, 0.05, 1, "сек", 2),
    "fade": ("Затухание", "плавность исчезновения", 0, 5, 0.1, 1, "сек", 1),
    "size": ("Размер текста", "заголовок трека", 14, 56, 1, 1, "px", 0),
    "cover_size": ("Размер обложки", "квадрат слева", 40, 160, 2, 1, "px", 0),
    "max_width": ("Ширина плашки", "максимум в источнике", 320, 1600, 10, 1, "px", 0),
    "radius": ("Скругление", "углы плашки", 0, 48, 1, 1, "px", 0),
    "opacity": ("Непрозрачность", "100% — плотная", 15, 100, 5, 100, "%", 0),
}
COLOR_TARGETS = [("bg", "Фон"), ("fg", "Текст"), ("accent", "Акцент"),
                 ("muted", "Второй текст")]
SWATCHES = ["#0E1A13", "#122118", "#1A2013", "#0D1D1A", "#E7EEE8",
            "#9DB3A4", "#5FA37C", "#7FA98C", "#3E8E63", "#93A95C"]


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.ui_q = queue.Queue()
        self._syncing = False
        self._save_job = None
        self._toast_id = None
        self.pages = {}
        self.nav_btns = {}
        self.theme_btns = {}
        self.color_chips = {}
        self.slider_rows = {}
        self.switches = {}
        self.color_target = "accent"
        self.tray_icon = None
        self._preview_cover_key = None
        self._preview_photo = None
        self._last_track_key = None
        self._last_playing = None
        self._last_source_status = None

        self.title(f"{APP_NAME} {VERSION}")
        self.geometry("1120x740")
        self.minsize(1000, 660)
        self.configure(fg_color=BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind_all("<Control-s>", lambda e: self.save_now())
        for i, page in enumerate(["plaque", "style", "settings"], 1):
            self.bind_all(f"<Control-Key-{i}>",
                          lambda e, p=page: self.show_page(p))

        self._build_header()
        body = ctk.CTkFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self._build_sidebar(body)
        self.content = ctk.CTkFrame(body, fg_color=BG)
        self.content.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self._build_plaque_page()
        self._build_style_page()
        self._build_settings_page()
        self.show_page("plaque")
        self.sync_controls()
        self.log("Программа запущена, версия " + VERSION)
        if _server_error:
            self.log("Ошибка: " + _server_error)
        self.after(100, self._poll_ui)
        self.after(300, self.tick_refresh)

    # ---------- шапка и навигация ----------
    def _build_header(self):
        head = ctk.CTkFrame(self, fg_color=BG, height=62)
        head.pack(fill="x", padx=18, pady=(12, 4))
        left = ctk.CTkFrame(head, fg_color=BG)
        left.pack(side="left")
        label(left, "A L E I E V", 20, TEXT, "bold").pack(side="left")
        label(left, "  •  NOW PLAYING", 20, GREEN, "bold").pack(side="left")
        label(left, f"  v{VERSION}", 12, FAINT).pack(side="left", pady=(6, 0))
        right = ctk.CTkFrame(head, fg_color=BG)
        right.pack(side="right")
        self.status_dot = tk.Canvas(right, width=14, height=14, bg=BG,
                                    highlightthickness=0)
        self.status_dot.pack(side="left", padx=(0, 6))
        self._dot = self.status_dot.create_oval(2, 2, 12, 12, fill=FAINT, outline="")
        self.status_label = label(right, "Проверяю источник…", 13, MUTED)
        self.status_label.pack(side="left")

    def _build_sidebar(self, body):
        side = card(body, width=176)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        label(side, "РАЗДЕЛЫ", 11, FAINT, "bold").pack(anchor="w", padx=16, pady=(16, 8))
        for key, text in [("plaque", "Плашка"), ("style", "Оформление"),
                          ("settings", "Настройки")]:
            b = ctk.CTkButton(side, text=text, anchor="w", height=44,
                              corner_radius=10, font=font(14),
                              fg_color="transparent", text_color=MUTED,
                              hover_color=PANEL2,
                              command=lambda k=key: self.show_page(k))
            b.pack(fill="x", padx=10, pady=2)
            self.nav_btns[key] = b
        label(side, "ЖУРНАЛ", 11, FAINT, "bold").pack(anchor="w", padx=16, pady=(18, 6))
        self.journal = ctk.CTkTextbox(side, width=148, height=210, font=font(10),
                                      fg_color=BG, text_color=MUTED,
                                      corner_radius=10, border_width=1,
                                      border_color=BORDER, wrap="word")
        self.journal.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.journal.configure(state="disabled")
        label(side, "● Источник 127.0.0.1:8766", 10, GREEN).pack(
            anchor="w", padx=16, pady=(0, 6))
        label(side, "Ctrl+S — сохранить\nCtrl+1..3 — разделы", 10, FAINT,
              justify="left").pack(anchor="w", padx=16, pady=(0, 14))

    def show_page(self, key):
        for k, page in self.pages.items():
            page.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        for k, b in self.nav_btns.items():
            if k == key:
                b.configure(fg_color=ACCENT_SOFT, text_color=TEXT)
            else:
                b.configure(fg_color="transparent", text_color=MUTED)
        if key == "settings":
            self.refresh_system_switches()

    # ---------- общие строительные блоки ----------
    def _slider_card_row(self, parent, key):
        title, hint_text, low, high, step, scale, unit, decimals = SLIDER_SPECS[key]
        top = ctk.CTkFrame(parent, fg_color=PANEL)
        top.pack(fill="x", padx=16, pady=(10, 0))
        label(top, title, 14, TEXT, "bold").pack(side="left")
        label(top, "  " + hint_text, 11, FAINT).pack(side="left", pady=(3, 0))
        val = label(top, "", 15, GREEN, "bold")
        val.pack(side="right")
        row = ctk.CTkFrame(parent, fg_color=PANEL)
        row.pack(fill="x", padx=16, pady=(2, 8))
        button(row, "−", lambda k=key: self.nudge_slider(k, -1),
               width=40).pack(side="left")
        steps = int(round((high - low) / step))
        sld = slider_widget(row, low, high,
                            lambda v, k=key: self.on_slider(k, v), steps=steps)
        sld.pack(side="left", padx=8, fill="x", expand=True)
        button(row, "+", lambda k=key: self.nudge_slider(k, 1),
               width=40).pack(side="left", padx=(0, 8))
        ent = entry(row, width=56)
        ent.pack(side="left")
        label(row, unit, 13, MUTED).pack(side="left", padx=(4, 0))
        ent.bind("<Return>", lambda e, k=key: self.commit_slider_entry(k))
        ent.bind("<FocusOut>", lambda e, k=key: self.commit_slider_entry(k))
        self.slider_rows[key] = {"slider": sld, "entry": ent, "val": val}

    def _switch_row(self, parent, key, text):
        sw = switch_widget(parent, text,
                           lambda k=key: self.on_switch(k))
        sw.pack(anchor="w", padx=16, pady=5)
        self.switches[key] = sw
        return sw

    # ---------- страница «Плашка» ----------
    def _build_plaque_page(self):
        page = ctk.CTkFrame(self.content, fg_color=BG)
        self.pages["plaque"] = page
        left = card(page, width=544)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        label(left, "Предпросмотр", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(14, 0))
        label(left, "так плашка выглядит в Streamlabs/OBS", 11, FAINT).pack(
            anchor="w", padx=16, pady=(0, 8))
        self.preview = tk.Canvas(left, width=508, height=308, bg=PANEL,
                                 highlightthickness=0)
        self.preview.pack(padx=16)
        self.preview_note = label(left, "", 11, FAINT, justify="center")
        self.preview_note.pack(pady=(6, 2))
        label(left, "Положение в источнике", 12, MUTED, "bold").pack(
            anchor="w", padx=16, pady=(8, 4))
        self.align_seg = ctk.CTkSegmentedButton(
            left, values=["Слева", "По центру", "Справа"],
            command=self.on_align, font=font(13, "bold"), height=38,
            corner_radius=10, fg_color=PANEL2, selected_color=ACCENT,
            selected_hover_color=ACCENT_HOVER, unselected_color=PANEL2,
            unselected_hover_color=PANEL3, text_color=TEXT)
        self.align_seg.pack(fill="x", padx=16, pady=(0, 14))

        right = ctk.CTkFrame(page, fg_color=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))

        now = card(right)
        now.pack(fill="x", pady=(0, 10))
        label(now, "Сейчас", 15, TEXT, "bold").pack(anchor="w", padx=16, pady=(12, 0))
        self.now_title = label(now, "Ничего не играет", 16, TEXT, "bold",
                               justify="left", wraplength=320)
        self.now_title.pack(anchor="w", padx=16, pady=(2, 0))
        self.now_meta = label(now, "", 12, MUTED, justify="left", wraplength=320)
        self.now_meta.pack(anchor="w", padx=16, pady=(0, 10))
        btns = ctk.CTkFrame(now, fg_color=PANEL)
        btns.pack(fill="x", padx=16, pady=(0, 8))
        button(btns, "Копировать ссылку", self.copy_url, primary=True).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(btns, "Открыть плашку", self.open_overlay).pack(
            side="left", fill="x", expand=True, padx=(6, 0))
        btns2 = ctk.CTkFrame(now, fg_color=PANEL)
        btns2.pack(fill="x", padx=16, pady=(0, 14))
        button(btns2, "Тест плашки", self.run_demo).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(btns2, "Показать снова", self.show_plaque_again).pack(
            side="left", fill="x", expand=True, padx=(6, 0))

        behavior = card(right)
        behavior.pack(fill="x", pady=(0, 10))
        for key in ("visible", "fade_in", "fade"):
            self._slider_card_row(behavior, key)

        hide = card(right)
        hide.pack(fill="x")
        label(hide, "Скрывать плашку", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 4))
        self._switch_row(hide, "hide_when_stopped", "Когда музыки нет")
        self._switch_row(hide, "hide_when_paused", "На паузе")
        label(hide, "", 4).pack(pady=(0, 6))

    # ---------- страница «Оформление» ----------
    def _build_style_page(self):
        page = ctk.CTkFrame(self.content, fg_color=BG)
        self.pages["style"] = page
        left = ctk.CTkFrame(page, fg_color=BG, width=452)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        themes = card(left)
        themes.pack(fill="x", pady=(0, 10))
        label(themes, "Тема плашки", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 8))
        grid = ctk.CTkFrame(themes, fg_color=PANEL)
        grid.pack(fill="x", padx=12, pady=(0, 12))
        for i, (name, theme) in enumerate(THEMES.items()):
            b = ctk.CTkButton(
                grid, text=theme["label"], height=42, corner_radius=10,
                font=font(12, "bold"), fg_color=theme["bg"],
                hover_color=theme["bg"], text_color=theme["fg"],
                border_width=2, border_color=BORDER,
                command=lambda n=name: self.choose_theme(n))
            b.grid(row=i // 2, column=i % 2, sticky="ew", padx=4, pady=4)
            grid.columnconfigure(i % 2, weight=1)
            self.theme_btns[name] = b

        colors = card(left)
        colors.pack(fill="x", pady=(0, 10))
        label(colors, "Свои цвета", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 8))
        chips = ctk.CTkFrame(colors, fg_color=PANEL)
        chips.pack(fill="x", padx=12)
        for i, (key, title) in enumerate(COLOR_TARGETS):
            b = ctk.CTkButton(
                chips, text=title, height=40, corner_radius=10,
                font=font(12, "bold"), border_width=2,
                command=lambda k=key: self.choose_color_target(k))
            b.grid(row=0, column=i, sticky="ew", padx=4)
            chips.columnconfigure(i, weight=1)
            self.color_chips[key] = b
        sw = ctk.CTkFrame(colors, fg_color=PANEL)
        sw.pack(fill="x", padx=16, pady=(10, 4))
        label(sw, "Быстрые:", 12, MUTED).pack(side="left", padx=(0, 6))
        for hex_color in SWATCHES:
            ctk.CTkButton(
                sw, text="", width=26, height=26, corner_radius=8,
                fg_color=hex_color, hover_color=hex_color,
                border_width=1, border_color=BORDER,
                command=lambda h=hex_color: self.apply_color(h),
            ).pack(side="left", padx=2)
        hex_row = ctk.CTkFrame(colors, fg_color=PANEL)
        hex_row.pack(fill="x", padx=16, pady=(6, 14))
        label(hex_row, "HEX", 12, MUTED, "bold").pack(side="left", padx=(0, 8))
        self.hex_entry = entry(hex_row, width=110)
        self.hex_entry.pack(side="left")
        self.hex_entry.bind("<Return>", lambda e: self.commit_hex())
        button(hex_row, "Применить", self.commit_hex, primary=True,
               width=110).pack(side="left", padx=(8, 0))
        button(hex_row, "Пипетка…", self.pick_color, width=100).pack(
            side="left", padx=(8, 0))

        presets = card(left)
        presets.pack(fill="x")
        label(presets, "Мои пресеты", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 8))
        prow = ctk.CTkFrame(presets, fg_color=PANEL)
        prow.pack(fill="x", padx=16, pady=(0, 8))
        self.preset_name_entry = entry(prow, width=180)
        self.preset_name_entry.pack(side="left", fill="x", expand=True)
        self.preset_name_entry.insert(0, "Название пресета")
        button(prow, "+ Сохранить текущий", self.save_custom_preset,
               width=170).pack(side="left", padx=(8, 0))
        self.preset_list = ctk.CTkFrame(presets, fg_color=PANEL)
        self.preset_list.pack(fill="x", padx=16, pady=(0, 12))

        right = ctk.CTkFrame(page, fg_color=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        sizes = card(right)
        sizes.pack(fill="x", pady=(0, 10))
        for key in ("size", "cover_size", "max_width", "radius", "opacity"):
            self._slider_card_row(sizes, key)
        show = card(right)
        show.pack(fill="x")
        label(show, "Что показывать", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 4))
        cols = ctk.CTkFrame(show, fg_color=PANEL)
        cols.pack(fill="x", padx=(8, 0), pady=(0, 10))
        col_a = ctk.CTkFrame(cols, fg_color=PANEL)
        col_a.pack(side="left", fill="both", expand=True)
        col_b = ctk.CTkFrame(cols, fg_color=PANEL)
        col_b.pack(side="left", fill="both", expand=True)
        for key, text in [("show_cover", "Обложку"),
                          ("show_artist", "Исполнителя"),
                          ("show_status", "Статус"),
                          ("show_progress", "Прогресс")]:
            self._switch_row(col_a, key, text)
        for key, text in [("show_time", "Время трека"),
                          ("shadow", "Тень"),
                          ("border", "Рамку")]:
            self._switch_row(col_b, key, text)

    # ---------- страница «Настройки» ----------
    def _build_settings_page(self):
        page = ctk.CTkFrame(self.content, fg_color=BG)
        self.pages["settings"] = page
        left = ctk.CTkFrame(page, fg_color=BG, width=452)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        source = card(left)
        source.pack(fill="x", pady=(0, 10))
        label(source, "Источник для Streamlabs/OBS", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 4))
        label(source, "Browser Source, удобный размер 900×220", 12, MUTED).pack(
            anchor="w", padx=16, pady=(0, 8))
        self.url_entry = entry(source, width=400)
        self.url_entry.pack(fill="x", padx=16)
        self.url_entry.insert(0, OVERLAY_URL)
        self.url_entry.configure(state="readonly")
        sbtns = ctk.CTkFrame(source, fg_color=PANEL)
        sbtns.pack(fill="x", padx=16, pady=(10, 14))
        button(sbtns, "Копировать ссылку", self.copy_url, primary=True).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(sbtns, "Открыть плашку", self.open_overlay).pack(
            side="left", fill="x", expand=True, padx=(6, 0))

        system = card(left)
        system.pack(fill="x")
        label(system, "Программа", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 4))
        self.tray_switch = switch_widget(
            system, "Убирать в трей при закрытии окна", self.on_tray_toggle)
        self.tray_switch.pack(anchor="w", padx=16, pady=5)
        self.tray_hint = label(
            system, "Крестик прячет окно, плашка продолжает работать. "
                    "Выход — из меню трея.", 11, FAINT, justify="left",
            wraplength=400)
        self.tray_hint.pack(anchor="w", padx=16, pady=(0, 8))
        self.autostart_switch = switch_widget(
            system, "Автозапуск с Windows", self.on_autostart_toggle)
        self.autostart_switch.pack(anchor="w", padx=16, pady=5)
        self.autostart_hint = label(
            system, "Программа сама запустится при входе в Windows.",
            11, FAINT, justify="left", wraplength=400)
        self.autostart_hint.pack(anchor="w", padx=16, pady=(0, 14))

        right = ctk.CTkFrame(page, fg_color=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        help_card = card(right)
        help_card.pack(fill="x", pady=(0, 10))
        label(help_card, "Если что-то не так", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 6))
        label(help_card,
              "• «Нет активной медиа-сессии» — включи трек и проверь, что "
              "Windows показывает его в медиа-панели (кнопки громкости).\n"
              "• Нет обложки — сайт или плеер её не отдал, покажется нота.\n"
              "• Плашка исчезла — закончилось время видимости; «Показать "
              "снова» или видимость 0 секунд.\n"
              "• В Streamlabs пусто — программа должна быть запущена, ссылка "
              "источника именно та, что слева.\n"
              "• «Порт 8766 занят» — программа уже запущена второй копией.\n"
              "• Прогресс не движется — сайт не отдаёт Windows позицию трека.",
              12, MUTED, justify="left", wraplength=390).pack(
            anchor="w", padx=16, pady=(0, 14))

        files = card(right)
        files.pack(fill="x")
        label(files, "Настройки", 15, TEXT, "bold").pack(
            anchor="w", padx=16, pady=(12, 4))
        label(files, f"Файл: {config_path()}", 11, FAINT, justify="left",
              wraplength=390).pack(anchor="w", padx=16, pady=(0, 10))
        fbtns = ctk.CTkFrame(files, fg_color=PANEL)
        fbtns.pack(fill="x", padx=16, pady=(0, 8))
        button(fbtns, "Экспорт", self.export_settings).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(fbtns, "Импорт", self.import_settings).pack(
            side="left", fill="x", expand=True, padx=(6, 0))
        fbtns2 = ctk.CTkFrame(files, fg_color=PANEL)
        fbtns2.pack(fill="x", padx=16, pady=(0, 14))
        button(fbtns2, "Папка настроек", self.open_config_folder).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(fbtns2, "Сбросить оформление", self.reset_style,
               danger=True).pack(side="left", fill="x", expand=True, padx=(6, 0))

    # ---------- журнал, тост, статус ----------
    def log(self, text):
        self.ui_q.put(("log", time.strftime("%H:%M:%S") + "  " + text))

    def _log_now(self, line):
        self.journal.configure(state="normal")
        self.journal.insert("end", line + "\n")
        lines = self.journal.get("1.0", "end").splitlines()
        if len(lines) > 80:
            self.journal.delete("1.0", f"{len(lines) - 80 + 1}.0")
        self.journal.see("end")
        self.journal.configure(state="disabled")

    def toast(self, text, ok=True):
        self.ui_q.put(("toast", (text, ok)))

    def _toast_now(self, text, ok):
        if not hasattr(self, "_toast"):
            self._toast = ctk.CTkLabel(self, text="", font=font(13, "bold"),
                                       corner_radius=12, height=42)
        self._toast.configure(text="  " + text + "  ",
                              fg_color=ACCENT_SOFT if ok else "#3A1F1A",
                              text_color=TEXT if ok else "#F0C9C2")
        self._toast.place(relx=0.5, rely=1.0, y=-24, anchor="s")
        self._toast.lift()
        if self._toast_id:
            self.after_cancel(self._toast_id)
        self._toast_id = self.after(3400, self._toast.place_forget)

    def _poll_ui(self):
        try:
            while True:
                kind, payload = self.ui_q.get_nowait()
                if kind == "log":
                    self._log_now(payload)
                elif kind == "toast":
                    self._toast_now(*payload)
                elif kind == "tray_open":
                    self.show_window()
                elif kind == "tray_show":
                    self.show_plaque_again()
                elif kind == "tray_exit":
                    self.exit_app()
        except queue.Empty:
            pass
        self.after(100, self._poll_ui)

    # ---------- настройки ----------
    def change_settings(self, values):
        update_settings(values)
        self.draw_preview()
        self.schedule_save()

    def schedule_save(self):
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(350, self.persist_settings)

    def persist_settings(self):
        self._save_job = None
        try:
            save_settings(_settings)
        except Exception as exc:
            self.log("Не сохранилось: " + str(exc)[:120])

    def save_now(self):
        self.persist_settings()
        self.log("Настройки сохранены")
        self.toast("Сохранено ✓")

    def sync_controls(self):
        self._syncing = True
        try:
            for key in self.slider_rows:
                self._sync_slider(key)
            for key, sw in self.switches.items():
                if _settings.get(key):
                    sw.select()
                else:
                    sw.deselect()
            align_text = {"left": "Слева", "center": "По центру",
                          "right": "Справа"}[_settings["align"]]
            self.align_seg.set(align_text)
            self.refresh_theme_buttons()
            self.refresh_color_chips()
            self.refresh_custom_presets()
            self.refresh_system_switches()
        finally:
            self._syncing = False
        self.draw_preview()

    def _format_slider_value(self, key, raw):
        _t, _h, _lo, _hi, _step, _scale, unit, decimals = SLIDER_SPECS[key]
        return f"{raw:.{decimals}f} {unit}" if decimals else f"{int(round(raw))} {unit}"

    def _sync_slider(self, key):
        row = self.slider_rows[key]
        scale = SLIDER_SPECS[key][5]
        raw = float(_settings[key]) * scale
        row["slider"].set(raw)
        row["val"].configure(text=self._format_slider_value(key, raw))
        decimals = SLIDER_SPECS[key][7]
        text = f"{raw:.{decimals}f}" if decimals else str(int(round(raw)))
        if self.focus_get() is not row["entry"]:
            row["entry"].delete(0, "end")
            row["entry"].insert(0, text)

    def on_slider(self, key, raw):
        if self._syncing:
            return
        scale = SLIDER_SPECS[key][5]
        self.change_settings({key: float(raw) / scale})
        row = self.slider_rows[key]
        row["val"].configure(text=self._format_slider_value(key, float(raw)))
        decimals = SLIDER_SPECS[key][7]
        if self.focus_get() is not row["entry"]:
            row["entry"].delete(0, "end")
            row["entry"].insert(
                0, f"{float(raw):.{decimals}f}" if decimals
                else str(int(round(float(raw)))))

    def nudge_slider(self, key, direction):
        step = SLIDER_SPECS[key][4]
        scale = SLIDER_SPECS[key][5]
        raw = float(_settings[key]) * scale + direction * step
        self.change_settings({key: raw / scale})
        self._syncing = True
        self._sync_slider(key)
        self._syncing = False

    def commit_slider_entry(self, key):
        if self._syncing:
            return
        row = self.slider_rows[key]
        try:
            raw = float(row["entry"].get().strip().replace(",", "."))
        except ValueError:
            self._sync_slider(key)
            return
        scale = SLIDER_SPECS[key][5]
        self.change_settings({key: raw / scale})
        self._syncing = True
        self._sync_slider(key)
        self._syncing = False

    def on_switch(self, key):
        if self._syncing:
            return
        self.change_settings({key: bool(self.switches[key].get())})

    def on_align(self, text):
        if self._syncing:
            return
        align = {"Слева": "left", "По центру": "center",
                 "Справа": "right"}.get(text, "left")
        self.change_settings({"align": align})

    # ---------- темы, цвета, пресеты ----------
    def choose_theme(self, name):
        update_settings(apply_theme(_settings, name))
        self.refresh_theme_buttons()
        self.refresh_color_chips()
        self.draw_preview()
        self.schedule_save()
        self.log("Тема: " + THEMES[name]["label"])

    def refresh_theme_buttons(self):
        for name, b in self.theme_btns.items():
            selected = _settings["theme"] == name
            b.configure(border_color=THEMES[name]["accent"] if selected else BORDER,
                        border_width=3 if selected else 1)

    def choose_color_target(self, key):
        self.color_target = key
        self.refresh_color_chips()

    def refresh_color_chips(self):
        for key, b in self.color_chips.items():
            selected = self.color_target == key
            b.configure(fg_color=_settings[key], hover_color=_settings[key],
                        text_color=blend(_settings[key], "#000000", 0.25)
                        if key in ("fg", "muted") else TEXT,
                        border_color=GREEN if selected else BORDER,
                        border_width=3 if selected else 1)
        if hasattr(self, "hex_entry") and self.focus_get() is not self.hex_entry:
            self.hex_entry.delete(0, "end")
            self.hex_entry.insert(0, _settings[self.color_target])

    def apply_color(self, hex_color):
        clean = _clean_color(hex_color, "")
        if not clean:
            self.toast("Нужен HEX вида #5FA37C", ok=False)
            return
        self.change_settings({self.color_target: clean})
        self.refresh_color_chips()

    def commit_hex(self):
        self.apply_color(self.hex_entry.get().strip())

    def pick_color(self):
        _rgb, chosen = colorchooser.askcolor(
            color=_settings[self.color_target], title="Цвет плашки", parent=self)
        if chosen:
            self.apply_color(chosen)

    def save_custom_preset(self):
        name = self.preset_name_entry.get().strip()
        if not name or name == "Название пресета":
            name = "Мой пресет " + str(len(_settings["custom_presets"]) + 1)
        presets = dict(_settings["custom_presets"])
        presets[name[:40]] = style_preset(_settings)
        update_settings({"custom_presets": presets})
        self.refresh_custom_presets()
        self.schedule_save()
        self.log("Пресет сохранён: " + name)
        self.toast("Пресет «" + name + "» сохранён ✓")

    def apply_custom_preset(self, name):
        preset = _settings["custom_presets"].get(name)
        if not preset:
            return
        update_settings(dict(preset))
        self.sync_controls()
        self.schedule_save()
        self.log("Пресет применён: " + name)

    def delete_custom_preset(self, name):
        presets = dict(_settings["custom_presets"])
        presets.pop(name, None)
        update_settings({"custom_presets": presets})
        self.refresh_custom_presets()
        self.schedule_save()
        self.log("Пресет удалён: " + name)

    def refresh_custom_presets(self):
        if not hasattr(self, "preset_list"):
            return
        for child in self.preset_list.winfo_children():
            child.destroy()
        names = list(_settings["custom_presets"])
        if not names:
            label(self.preset_list, "Пока пусто — настрой оформление и сохрани.",
                  11, FAINT).pack(anchor="w", pady=2)
            return
        for name in names:
            row = ctk.CTkFrame(self.preset_list, fg_color=PANEL)
            row.pack(fill="x", pady=2)
            button(row, name, lambda n=name: self.apply_custom_preset(n),
                   size=12).pack(side="left", fill="x", expand=True)
            button(row, "✕", lambda n=name: self.delete_custom_preset(n),
                   width=38, size=12).pack(side="left", padx=(6, 0))

    # ---------- предпросмотр ----------
    def _rounded_rect(self, x1, y1, x2, y2, radius, **kw):
        radius = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
        points = [
            x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        ]
        return self.preview.create_polygon(points, smooth=True, **kw)

    def _truncate(self, text, font_obj, max_width):
        if font_obj.measure(text) <= max_width:
            return text
        while text and font_obj.measure(text + "…") > max_width:
            text = text[:-1]
        return text + "…" if text else "…"

    def _cover_photo(self, cover, size):
        if cover == self._preview_cover_key:
            return self._preview_photo
        self._preview_cover_key = cover
        self._preview_photo = None
        if cover and cover.startswith("data:image/") and ";base64," in cover:
            try:
                raw = base64.b64decode(cover.split(",", 1)[1])
                from io import BytesIO
                from PIL import Image, ImageTk
                image = Image.open(BytesIO(raw)).convert("RGB")
                image.thumbnail((size, size))
                self._preview_photo = ImageTk.PhotoImage(image)
            except Exception:
                self._preview_photo = None
        return self._preview_photo

    def draw_preview(self):
        if not hasattr(self, "preview"):
            return
        data = snapshot()
        c = self.preview
        c.delete("all")
        W, H = 508, 308
        # сцена: тёмный фон с редкими точками, как пустой источник
        c.create_rectangle(0, 0, W, H, fill="#0A120D", outline="")
        for x in range(24, W, 36):
            for y in range(24, H, 36):
                c.create_oval(x, y, x + 2, y + 2, fill="#16241B", outline="")

        plan = visibility_plan(data, data["playback_status"])
        opacity = float(data["opacity"]) * (0.45 if plan["hidden"] else 1.0)
        bg = blend(data["bg"], "#0A120D", opacity)
        fg = blend(data["fg"], "#0A120D", opacity)
        muted = blend(data["muted"], "#0A120D", opacity)
        accent = blend(data["accent"], "#0A120D", opacity)

        plaque_w = min(468, max(300, int(data["max_width"] * 0.62)))
        cover_px = int(max(48, min(112, data["cover_size"] * 0.9)))
        plaque_h = max(132, cover_px + 52)
        if data["align"] == "center":
            x1 = (W - plaque_w) // 2
        elif data["align"] == "right":
            x1 = W - plaque_w - 18
        else:
            x1 = 18
        y1 = (H - plaque_h) // 2
        x2, y2 = x1 + plaque_w, y1 + plaque_h
        radius = min(28, data["radius"])
        if data["shadow"]:
            self._rounded_rect(x1 + 3, y1 + 7, x2 + 3, y2 + 7, radius,
                               fill="#050806", outline="")
        self._rounded_rect(
            x1, y1, x2, y2, radius, fill=bg,
            outline=accent if data["border"] else bg, width=1)

        text_x = x1 + 18
        if data["show_cover"]:
            cx1, cy1 = x1 + 16, y1 + (plaque_h - cover_px) // 2
            cx2, cy2 = cx1 + cover_px, cy1 + cover_px
            photo = self._cover_photo(data.get("cover") or "", cover_px)
            if photo is not None:
                c.create_image(cx1, cy1, anchor="nw", image=photo)
            else:
                self._rounded_rect(cx1, cy1, cx2, cy2, max(6, radius * 0.65),
                                   fill=blend(accent, bg, 0.22), outline="")
                c.create_text((cx1 + cx2) / 2, (cy1 + cy2) / 2, text="♪",
                              fill=accent,
                              font=(FONT, int(cover_px * 0.5), "bold"))
            text_x = cx2 + 16
        text_w = x2 - text_x - 18
        ty = y1 + 16
        if data["show_status"]:
            status_text = ("СЕЙЧАС ИГРАЕТ" if data["playing"]
                           else "ПАУЗА" if data["playback_status"] == "paused"
                           else "НЕ ИГРАЕТ")
            c.create_oval(text_x, ty + 3, text_x + 8, ty + 11,
                          fill=accent if data["playing"] else muted, outline="")
            c.create_text(text_x + 14, ty, anchor="nw", text=status_text,
                          fill=muted, font=(FONT, 9, "bold"))
            ty += 20
        title_font = tkfont.Font(family=FONT, size=max(14, int(data["size"] * 0.66)),
                                 weight="bold")
        c.create_text(text_x, ty, anchor="nw",
                      text=self._truncate(data["title"] or "Без названия",
                                          title_font, text_w),
                      fill=fg, font=title_font)
        ty += int(data["size"] * 0.66) + 10
        if data["show_artist"] and data["artist"]:
            artist_font = tkfont.Font(family=FONT,
                                      size=max(10, int(data["size"] * 0.46)))
            c.create_text(text_x, ty, anchor="nw",
                          text=self._truncate(data["artist"], artist_font, text_w),
                          fill=muted, font=artist_font)
            ty += int(data["size"] * 0.48) + 8
        pos, dur = live_position(data)
        if data["show_progress"] and dur > 0:
            bar_y = y2 - 30 if data["show_time"] else y2 - 18
            self._rounded_rect(text_x, bar_y, x2 - 18, bar_y + 5, 2,
                               fill=blend(fg, bg, 0.18), outline="")
            fill_w = (x2 - 18 - text_x) * progress_percent(pos, dur) / 100
            if fill_w > 4:
                self._rounded_rect(text_x, bar_y, text_x + fill_w, bar_y + 5, 2,
                                   fill=accent, outline="")
            if data["show_time"]:
                c.create_text(text_x, bar_y + 9, anchor="nw",
                              text=format_time(pos), fill=muted, font=(FONT, 9))
                c.create_text(x2 - 18, bar_y + 9, anchor="ne",
                              text=format_time(dur), fill=muted, font=(FONT, 9))
        if plan["hidden"]:
            note = ("В эфире плашка сейчас скрыта: музыки нет"
                    if data["playback_status"] != "paused"
                    else "В эфире плашка сейчас скрыта: пауза")
        elif data["visible"]:
            note = f"Новый трек виден {data['visible']} сек, потом плавно исчезает"
        else:
            note = "Плашка всегда на экране"
        self.preview_note.configure(text=note)

    # ---------- живой статус ----------
    def tick_refresh(self):
        data = snapshot()
        if data["demo"] and time.time() >= _demo_until:
            update_media({"demo": False, "source_status": "waiting",
                          "source_message": "Жду медиа-сессию Windows"})
            data = snapshot()
        if data["server_error"]:
            dot, text = RED, data["server_error"]
        elif data["source_status"] == "demo":
            dot, text = GREEN, "Тестовый режим"
        elif data["source_status"] == "connected":
            if data["playing"]:
                dot, text = GREEN, "Играет · " + (data["source"] or "Windows")
            elif data["playback_status"] == "paused":
                dot, text = "#C9A86A", "Пауза · " + (data["source"] or "Windows")
            else:
                dot, text = FAINT, "Источник подключён, музыки нет"
        elif data["source_status"] in ("error", "unavailable"):
            dot, text = RED, data["source_message"]
        else:
            dot, text = FAINT, data["source_message"]
        self.status_dot.itemconfig(self._dot, fill=dot)
        self.status_label.configure(text=text[:72])

        artist = f" — {data['artist']}" if data["artist"] else ""
        self.now_title.configure(text=(data["title"] + artist)[:90])
        meta = []
        if data["album"]:
            meta.append(data["album"])
        if data["source"]:
            meta.append(data["source"])
        pos, dur = live_position(data)
        if dur > 0:
            meta.append(f"{format_time(pos)} / {format_time(dur)}")
        self.now_meta.configure(text=" · ".join(meta))

        track_key = (data["title"], data["artist"], data["source"])
        if (track_key != self._last_track_key
                and data["playback_status"] not in ("no_session",)
                and self._last_track_key is not None):
            self.log("Трек: " + data["title"] + artist)
        self._last_track_key = track_key
        if self._last_playing is not None and data["playing"] != self._last_playing:
            if data["playback_status"] == "paused":
                self.log("Пауза")
            elif data["playing"]:
                self.log("Воспроизведение")
        self._last_playing = bool(data["playing"])
        if (data["source_status"] != self._last_source_status
                and data["source_status"] in ("error", "unavailable", "server_error")
                and self._last_source_status is not None):
            self.log("Ошибка источника: " + data["source_message"][:110])
        self._last_source_status = data["source_status"]

        self.draw_preview()
        self.after(700, self.tick_refresh)

    # ---------- действия ----------
    def copy_url(self):
        self.clipboard_clear()
        self.clipboard_append(OVERLAY_URL)
        self.log("Ссылка источника скопирована")
        self.toast("Ссылка скопирована ✓")

    def open_overlay(self):
        webbrowser.open(OVERLAY_URL)
        self.log("Плашка открыта в браузере")

    def run_demo(self):
        start_demo()
        self.draw_preview()
        self.log("Тест плашки на 12 секунд")
        self.toast("Тестовый трек в плашке ✓")

    def show_plaque_again(self):
        show_again()
        self.log("Плашка показана снова")
        self.toast("Плашка показана ✓")

    def export_settings(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON", "*.json")],
            initialfile="aleievplay-nowplaying-settings.json")
        if not path:
            return
        try:
            save_settings(_settings, Path(path))
            self.log("Настройки экспортированы")
            self.toast("Экспортировано ✓")
        except Exception as exc:
            self.toast("Не экспортировалось: " + str(exc)[:80], ok=False)

    def import_settings(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            imported = load_settings(Path(path))
            keep = {k: _settings[k] for k in ("close_to_tray", "autostart")}
            imported.update(keep)
            update_settings(imported)
            self.sync_controls()
            self.schedule_save()
            self.log("Настройки импортированы")
            self.toast("Импортировано ✓")
        except Exception as exc:
            self.toast("Не импортировалось: " + str(exc)[:80], ok=False)

    def open_config_folder(self):
        folder = config_dir()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(folder)  # Windows
        except Exception:
            webbrowser.open(folder.as_uri())

    def reset_style(self):
        if not messagebox.askyesno(
                APP_NAME, "Сбросить тему и оформление плашки?\n"
                          "Мои пресеты, трей и автозапуск останутся.",
                parent=self):
            return
        keep = {k: _settings[k]
                for k in ("custom_presets", "close_to_tray", "autostart",
                          "visible", "fade", "fade_in",
                          "hide_when_paused", "hide_when_stopped")}
        fresh = sanitize_settings({})
        fresh.update(keep)
        update_settings(fresh)
        self.sync_controls()
        self.schedule_save()
        self.log("Оформление сброшено")
        self.toast("Оформление сброшено ✓")

    # ---------- трей и автозапуск ----------
    def refresh_system_switches(self):
        if not hasattr(self, "tray_switch"):
            return
        self._syncing = True
        try:
            pystray, _img, _draw = tray_modules()
            if pystray is None:
                self.tray_switch.deselect()
                self.tray_switch.configure(state="disabled")
                self.tray_hint.configure(
                    text="Трей недоступен: не хватает pystray/Pillow. "
                         "В готовом exe он работает.")
            else:
                self.tray_switch.configure(state="normal")
                if _settings["close_to_tray"]:
                    self.tray_switch.select()
                else:
                    self.tray_switch.deselect()
            real = get_autostart()
            if real is None:
                self.autostart_switch.deselect()
                self.autostart_switch.configure(state="disabled")
                self.autostart_hint.configure(
                    text="Автозапуск доступен только на Windows.")
            else:
                self.autostart_switch.configure(state="normal")
                if real:
                    self.autostart_switch.select()
                else:
                    self.autostart_switch.deselect()
                if bool(_settings["autostart"]) != real:
                    update_settings({"autostart": real})
        finally:
            self._syncing = False

    def on_tray_toggle(self):
        if self._syncing:
            return
        enabled = bool(self.tray_switch.get())
        update_settings({"close_to_tray": enabled})
        self.schedule_save()
        self.log("Трей при закрытии: " + ("включён" if enabled else "выключен"))
        self.toast("Крестик будет прятать в трей ✓" if enabled
                   else "Крестик будет закрывать программу ✓")

    def on_autostart_toggle(self):
        if self._syncing:
            return
        enabled = bool(self.autostart_switch.get())
        if set_autostart(enabled):
            update_settings({"autostart": enabled})
            self.schedule_save()
            self.log("Автозапуск с Windows: "
                     + ("включён" if enabled else "выключен"))
            self.toast("Автозапуск включён ✓" if enabled
                       else "Автозапуск выключен ✓")
        else:
            self.refresh_system_switches()
            self.toast("Не удалось изменить автозапуск", ok=False)

    def start_tray(self):
        if self.tray_icon is not None:
            return True
        pystray, _img, _draw = tray_modules()
        image = make_tray_icon_image()
        if pystray is None or image is None:
            return False
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Открыть",
                                 lambda icon, item: self.ui_q.put(("tray_open", None)),
                                 default=True),
                pystray.MenuItem("Показать плашку снова",
                                 lambda icon, item: self.ui_q.put(("tray_show", None))),
                pystray.MenuItem("Выход",
                                 lambda icon, item: self.ui_q.put(("tray_exit", None))),
            )
            self.tray_icon = pystray.Icon(
                "AleievPlayNowPlaying", image, APP_NAME, menu)
            self.tray_icon.run_detached()
            return True
        except Exception as exc:
            self.tray_icon = None
            self.log("Трей не запустился: " + str(exc)[:100])
            return False

    def stop_tray(self):
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None

    def hide_to_tray(self):
        self.persist_settings()
        self.withdraw()
        self.log("Окно убрано в трей, плашка работает")

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def exit_app(self):
        self.persist_settings()
        self.stop_tray()
        self.destroy()

    def on_close(self):
        pystray, _img, _draw = tray_modules()
        plan = close_plan(bool(_settings["close_to_tray"]), pystray is not None)
        if plan == "tray" and self.start_tray():
            self.hide_to_tray()
        else:
            self.exit_app()


def main():
    global _settings
    _settings = load_settings()
    start_server()
    threading.Thread(target=lambda: asyncio.run(poll_media()),
                     daemon=True).start()
    App().mainloop()


if __name__ == "__main__":
    main()
