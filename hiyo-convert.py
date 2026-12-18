#!/usr/bin/env python3
"""HiyoConvert - batch audio converter (multithreaded, ffmpeg backend).

Design notes:
  - One file on purpose. No modules, no registries. Menu and CLI share
    every function below the UI layer.
  - Originals are kept by default and deleted ONLY after ffmpeg exits 0 and
    the output file exists with non-zero size. Anything else keeps the original.
  - Quality is one number 1-10, mapped per codec by quality_params().
"""

__version__ = "2.3.0"

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def _fix_stdout():
    """Force UTF-8 output. Guarded: pythonw.exe / IDLE have no .buffer."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        buf = getattr(stream, "buffer", None)
        enc = (getattr(stream, "encoding", "") or "").lower()
        if buf is not None and enc not in ("utf-8", "utf8"):
            try:
                setattr(sys, name, io.TextIOWrapper(buf, encoding="utf-8", errors="replace"))
            except Exception:
                pass


_fix_stdout()


L = None


class C:
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    RST = "\033[0m"
    RED = "\033[91m"
    GRN = "\033[92m"
    YLW = "\033[93m"
    BLU = "\033[94m"
    MAG = "\033[95m"
    CYN = "\033[96m"
    WHT = "\033[97m"
    LG = "\033[90m"


def _init_console():
    """Enable ANSI on Windows TTYs, drop colours when output is redirected."""
    if sys.platform == "win32" and sys.stdout.isatty():
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VT
        except Exception:
            pass
    if not sys.stdout.isatty():
        for name in ("BOLD", "DIM", "ITALIC", "RST", "RED", "GRN", "YLW",
                     "BLU", "MAG", "CYN", "WHT", "LG"):
            setattr(C, name, "")


_init_console()


_lock = threading.Lock()


def cprint(text, color="", end="\n"):
    with _lock:
        sys.stdout.write(f"{color}{text}{C.RST}{end}" if color else f"{text}{end}")
        sys.stdout.flush()


def ask(prompt=""):
    """input() that survives EOF (piped stdin) and Ctrl+C."""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        return "\x03"


class Abort(Exception):
    pass


def clear_screen():
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def fade_out():
    for i in range(1, 4):
        cprint(f"\r  {C.DIM}{'─' * i}{C.RST}", "", "")
        time.sleep(0.05)
    cprint("")


def bounce_arrow(n=3):
    for _ in range(n):
        cprint(f"\r  {C.CYN}↳{C.RST}  ", "", "")
        time.sleep(0.08)
        cprint(f"\r  {C.CYN}  ↳{C.RST}", "", "")
        time.sleep(0.08)


def press_enter():
    cprint(f"\n  {C.ITALIC}{C.LG}{tr('press_enter')}{C.RST}", end="")
    ask()


def spinner_task(msg, task_fn, *args):
    """Run task_fn while showing a spinner. Rethrows the real exception."""
    done = threading.Event()
    box = {}

    def worker():
        try:
            box["r"] = task_fn(*args)
        except Exception as e:  # noqa: BLE001 - surfaced below
            box["e"] = e
        finally:
            done.set()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    frames = "|/-\\"
    i = 0
    cprint(f"  {msg} ", C.DIM, "")
    while not done.is_set():
        cprint(f"\r  {frames[i]} {msg} ", C.DIM, "")
        i = (i + 1) % 4
        time.sleep(0.08)
    if "e" in box:
        cprint(f"\r  {C.RED}✗{C.RST} {msg}  ")
        raise box["e"]
    cprint(f"\r  {C.GRN}✓{C.RST} {msg}  ")
    return box.get("r")


# --------------------------------------------------------------------------
# i18n
# --------------------------------------------------------------------------

LANG = {
    "en": {
        "title": "=== HiyoConvert ===",
        "quit": "Quit",
        "all": "All",
        "ok": "OK",
        "skip": "SKIP",
        "fail": "FAIL",
        "done": "Done",
        "time": "Time",
        "threads": "Threads",
        "no_ffmpeg": "ffmpeg not found.",
        "no_files": "No files found",
        "converting": "Converting",
        "files": "files",
        "scanning": "Scanning",
        "found": "Found",
        "lossless": "lossless",
        "original": "Original",
        "none": "None",
        "yes": "YES",
        "no": "NO",
        "press_enter": "Press Enter...",
        "back_to_menu": "Back to menu",
        "current_src": "Current source",
        "target": "Target",
        "change_dir": "Change source dir",
        "settings_hdr": "Settings",
        "quality": "Quality",
        "output_dir": "Output dir",
        "sample_rate": "Sample rate",
        "channels": "Channels",
        "normalize": "Normalize",
        "strip_meta": "Strip metadata",
        "simplify": "Simplify names",
        "strip_diacritics": "Strip diacritics",
        "keep": "Keep originals",
        "dry_run": "Dry-run",
        "start_now": "START",
        "choose_dir_title": "Select directory",
        "choose_dir_curr": "Use current directory",
        "choose_dir_enter": "Enter path manually",
        "choose_dir_browse": "Browse",
        "choose_dir_path": "Full path",
        "choose_dir_invalid": "Invalid path",
        "enter_urls": "Enter URLs (comma or space separated, blank line to finish)",
        "no_urls": "No URLs entered",
        "invalid_url": "Invalid URL",
        "confirm_title": "CONFIRM",
        "confirm_warn_keep": "Originals are KEPT",
        "confirm_warn_delete": "ORIGINALS WILL BE DELETED after each successful convert",
        "confirm_run": "Type y to run, q to go back",
        "summary_title": "SUMMARY",
        "interrupted": "Interrupted. Waiting for current file to finish...",
        "cancelled": "cancelled",
        "eta": "left",
        "per_sec": "files/s",
        "failed_list": "Failed files",
        "log_at": "Log",
        "to": "to",
        "size": "Size",
        "smaller": "smaller",
        "larger": "larger",
        "dry_run_title": "DRY-RUN",
        "would_convert": "Would convert",
        "src_local": "Local files",
        "src_url": "YouTube / Spotify URLs",
        "no_output": "no output produced",
        "deleted": "originals deleted",
        "downloading": "Downloading",
        "reused": "already in target format",
        "src_filter": "Source filter",
        "language": "Language",
    },
    "vi": {
        "title": "=== HiyoConvert ===",
        "quit": "Thoát",
        "all": "Tất cả",
        "ok": "OK",
        "skip": "BỎ QUA",
        "fail": "LỖI",
        "done": "Xong",
        "time": "Thời gian",
        "threads": "Luồng",
        "no_ffmpeg": "Chưa có ffmpeg.",
        "no_files": "Không tìm thấy file",
        "converting": "Đang chuyển đổi",
        "files": "tệp",
        "scanning": "Đang quét",
        "found": "Tìm thấy",
        "lossless": "không mất dữ liệu",
        "original": "Gốc",
        "none": "Không",
        "yes": "CÓ",
        "no": "KHÔNG",
        "press_enter": "Nhấn Enter...",
        "back_to_menu": "Quay lại menu",
        "current_src": "Nguồn hiện tại",
        "target": "Định dạng đích",
        "change_dir": "Đổi thư mục nguồn",
        "settings_hdr": "Cài đặt",
        "quality": "Chất lượng",
        "output_dir": "Thư mục đích",
        "sample_rate": "Tần số lấy mẫu",
        "channels": "Kênh",
        "normalize": "Chuẩn hoá âm lượng",
        "strip_meta": "Xoá metadata",
        "simplify": "Rút gọn tên",
        "strip_diacritics": "Bỏ dấu tiếng Việt",
        "keep": "Giữ file gốc",
        "dry_run": "Chạy thử",
        "start_now": "BẮT ĐẦU",
        "choose_dir_title": "Chọn thư mục",
        "choose_dir_curr": "Dùng thư mục hiện tại",
        "choose_dir_enter": "Nhập đường dẫn thủ công",
        "choose_dir_browse": "Duyệt thư mục",
        "choose_dir_path": "Đường dẫn",
        "choose_dir_invalid": "Đường dẫn không hợp lệ",
        "enter_urls": "Nhập URL (cách nhau bằng dấu phẩy hoặc khoảng trắng, dòng trống để kết thúc)",
        "no_urls": "Chưa nhập URL",
        "invalid_url": "URL không hợp lệ",
        "confirm_title": "XÁC NHẬN",
        "confirm_warn_keep": "File gốc được GIỮ LẠI",
        "confirm_warn_delete": "FILE GỐC SẼ BỊ XOÁ sau mỗi lần chuyển đổi thành công",
        "confirm_run": "Nhập y để chạy, q để quay lại",
        "summary_title": "TÓM TẮT",
        "interrupted": "Đã dừng. Đang chờ file hiện tại hoàn tất...",
        "cancelled": "bị huỷ",
        "eta": "còn lại",
        "per_sec": "tệp/giây",
        "failed_list": "File lỗi",
        "log_at": "Log",
        "to": "thành",
        "size": "Dung lượng",
        "smaller": "nhỏ hơn",
        "larger": "lớn hơn",
        "dry_run_title": "CHẠY THỬ / DRY-RUN",
        "would_convert": "Sẽ chuyển đổi",
        "src_local": "File trên máy",
        "src_url": "URL YouTube / Spotify",
        "no_output": "không tạo được file đích",
        "deleted": "đã xoá file gốc",
        "downloading": "Đang tải",
        "reused": "đã đúng định dạng đích",
        "src_filter": "Lọc nguồn",
        "language": "Ngôn ngữ",
    },
}


def tr(key):
    """Translate. Missing key falls back to English, then to the key itself."""
    if L is None:
        return LANG["en"].get(key, key)
    return L.get(key) or LANG["en"].get(key, key)


def ffmpeg_hint():
    if sys.platform == "win32":
        return "winget install Gyan.FFmpeg"
    if sys.platform == "darwin":
        return "brew install ffmpeg"
    return "sudo apt install ffmpeg"


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

CONFIG_DIR = (
    Path(os.environ["APPDATA"]) / "HiyoConvert"
    if sys.platform == "win32" and os.environ.get("APPDATA")
    else Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hiyoconvert"
)
CONFIG_PATH = CONFIG_DIR / "config.json"


# --------------------------------------------------------------------------
# Codecs
# --------------------------------------------------------------------------

CODECS = {
    ".mp3":  {"name": "MP3 (LAME)",            "codec": "libmp3lame", "quality": ("inv_vbr", 0, 9),   "max_sr": 48000,
              "max_channels": 2},
    ".ogg":  {"name": "OGG (Vorbis)",          "codec": "libvorbis",  "quality": ("vbr", 0, 10),     "max_sr": 96000},
    ".flac": {"name": "FLAC (Lossless)",       "codec": "flac",       "quality": ("level", 0, 8),    "max_sr": 192000},
    ".wav":  {"name": "WAV (PCM 16-bit)",      "codec": "pcm_s16le",  "quality": None,               "max_sr": 192000},
    ".m4a":  {"name": "AAC (M4A)",             "codec": "aac",        "quality": ("cbr", 96, 320),  "max_sr": 96000,
              "max_channels": 8},
    # Opus only accepts 8/12/16/24/48 kHz. Asking for 44100 used to fail 100%.
    # libopus also rejects bitrates above 256 kbps.
    ".opus": {"name": "Opus",                  "codec": "libopus",    "quality": ("cbr", 64, 256),  "max_sr": 48000,
              "supported_sr": [8000, 12000, 16000, 24000, 48000], "max_channels": 2},
    ".wma":  {"name": "WMA (Windows Media)",   "codec": "wmav2",      "quality": ("cbr", 64, 320),  "max_sr": 48000,
              "max_channels": 2},
    ".ac3":  {"name": "AC3 (Dolby Digital)",   "codec": "ac3",        "quality": ("cbr", 64, 640),  "max_sr": 48000,
              "max_channels": 6},
    # ALAC only exists inside an MP4 container. Writing to "*.alac" makes ffmpeg
    # fail with "Unable to choose an output format". The "ipod" muxer is
    # ffmpeg's name for .m4a; passing the .m4a extension as-is does not work.
    ".alac": {"name": "ALAC (Apple Lossless)", "codec": "alac",       "quality": None,               "max_sr": 96000,
              "container": "ipod", "max_channels": 8},
    # MP2 only accepts discrete bitrates; anything else fails with
    # "bitrate N is not allowed in mp2". quality_params snaps to this table.
    ".mp2":  {"name": "MP2 (MPEG Audio)",      "codec": "mp2",        "quality": ("cbr", 64, 384),  "max_sr": 48000,
              "allowed": [32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
              "max_channels": 2},
}

ALL_AUDIO_EXTS = {".mp3", ".ogg", ".flac", ".wav", ".m4a", ".opus",
                  ".wma", ".aiff", ".alac", ".ac3", ".dts", ".amr",
                  ".au", ".mp2", ".wv", ".tta", ".ape", ".spx"}

SRC_FORMATS = [
    ("All audio formats / Tất cả", None),
    ("MP3", ".mp3"), ("FLAC", ".flac"), ("OGG (Vorbis)", ".ogg"),
    ("WAV (PCM)", ".wav"), ("AAC (M4A)", ".m4a"), ("Opus", ".opus"),
    ("WMA", ".wma"), ("AIFF", ".aiff"), ("ALAC", ".alac"),
    ("AC3", ".ac3"), ("DTS", ".dts"), ("AMR", ".amr"), ("AU", ".au"),
    ("MP2", ".mp2"), ("WavPack", ".wv"), ("TTA", ".tta"),
    ("Monkey's Audio", ".ape"), ("Speex", ".spx"),
]

TGT_FORMATS = [(v["name"], k, k, v["codec"]) for k, v in CODECS.items()]

SAMPLE_RATES = [0, 44100, 48000, 96000, 192000]
CHANNELS = [0, 2, 1]


class Settings:
    FIELDS = ("quality", "output_dir", "sample_rate", "channels", "normalize",
              "strip_meta", "simplify", "keep", "dry_run", "strip_diacritics")
    EXTRA_FIELDS = ("force",)

    def __init__(self, **kw):
        self.quality = 5
        self.output_dir = None
        self.sample_rate = 0
        self.channels = 0
        self.normalize = False
        self.strip_meta = False
        self.simplify = False
        self.keep = True
        self.dry_run = False
        self.strip_diacritics = False
        self.force = False
        for k, v in kw.items():
            if k in self.FIELDS or k in self.EXTRA_FIELDS:
                setattr(self, k, v)

    def to_dict(self):
        d = {f: getattr(self, f) for f in self.FIELDS}
        d["output_dir"] = str(self.output_dir) if self.output_dir else None
        return d

    @classmethod
    def from_dict(cls, d):
        """Build from saved JSON, ignoring values of the wrong type.

        config.json is user-editable; a stray string used to crash the app
        with TypeError on startup.
        """
        if not isinstance(d, dict):
            return cls()
        kw = {}
        for field in cls.FIELDS:
            if field not in d:
                continue
            value = d[field]
            if field == "output_dir":
                if isinstance(value, (str, Path)) and str(value):
                    kw[field] = Path(value)
                elif value is None:
                    kw[field] = None
            elif field == "quality":
                if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 10:
                    kw[field] = value
            elif field == "sample_rate":
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    kw[field] = value
            elif field == "channels":
                if isinstance(value, int) and not isinstance(value, bool) and value in (0, 1, 2):
                    kw[field] = value
            elif isinstance(value, bool):
                kw[field] = value
        return cls(**kw)

    def save(self, lang=None):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            payload = self.to_dict()
            if lang:
                payload["lang"] = lang
            tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, CONFIG_PATH)
            return True
        except OSError:
            return False

    @staticmethod
    def load():
        data = load_config()
        return Settings.from_dict(data) if data else None


def load_config():
    """Raw saved config, or an empty dict when missing/corrupt."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_saved_lang():
    lang = load_config().get("lang")
    return lang if lang in LANG else None


# --------------------------------------------------------------------------
# Pure helpers (unit-tested)
# --------------------------------------------------------------------------

def quality_params(codec_info, level):
    """Map 1-10 quality to ffmpeg args. Returns (args, human_label)."""
    q = codec_info.get("quality")
    if q is None:
        return [], tr("lossless")
    mode, lo, hi = q
    if mode == "inv_vbr":
        v = int(round(lo + (hi - lo) * (10 - level) / 9))
        return ["-q:a", str(v)], f"VBR q={v}"
    frac = (level - 1) / 9
    if mode == "vbr":
        v = int(round(lo + (hi - lo) * frac))
        return ["-q:a", str(v)], f"VBR q={v}"
    if mode == "cbr":
        v = max(lo, min(hi, int(round(lo + (hi - lo) * frac))))
        allowed = codec_info.get("allowed")
        if allowed:
            v = min(allowed, key=lambda a: (abs(a - v), a))
        return ["-b:a", f"{v}k"], f"{v}kbps"
    if mode == "level":
        v = int(round(lo + (hi - lo) * frac))
        return ["-compression_level", str(v)], f"level {v}"
    return [], ""


def strip_diacritics(text):
    # Đ/đ are single codepoints, not base+combining, so NFKD leaves them alone.
    text = text.replace("Đ", "D").replace("đ", "d")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


_BRACKET_NOISE = re.compile(
    r'[\(\[][^\)\]]*'
    r'(?:official\s+(?:music\s+)?video|official\s+lyric\s+video|'
    r'lyric\s+video|lyrics\s+video|official\s+audio|'
    r'official\s+visualizer|lyric\s+visualizer|'
    r'lyrics|lyric|official|'
    r'remaster(?:ed)?|remix|rmx|edit|radio\s+edit|extended|'
    r'instrumental|acapella|demo|live|version|'
    r'explicit|clean|hd|hq|4k|kbps|'
    r'youtube|vevo|topic)'
    r'[^\)\]]*[\)\]]', re.IGNORECASE
)

_TRAIL_NOISE = re.compile(
    r'\s*[-–—]?\s*\b(?:official\s+(?:music\s+)?video|official\s+audio|'
    r'lyric\s+video|lyrics|lyric|official|hd|hq|4k|'
    r'remaster(?:ed)?|remix|edit|live|instrumental|audio|topic|'
    r'youtube|vevo)\b\s*$', re.IGNORECASE
)

_JUNK_CHARS = re.compile(
    r'[\u2500-\u257f\u2580-\u259f\u25a0-\u25ff\u2600-\u26ff'
    r'\u2700-\u27bf\u2b00-\u2bff\u2000-\u206f'
    r'\u2100-\u214f\u2190-\u21ff\u2300-\u23ff'
    r'\u2400-\u243f\u2440-\u245f\u2460-\u24ff'
    r'\u3000-\u303f\u3200-\u33ff'
    r'\ufe30-\ufe4f\ufe50-\ufe6f'
    r'\U0001F300-\U0001F9FF\U0001FA00-\U0001FA6F]'
)


def simplify_name(name):
    name = unicodedata.normalize("NFKC", name)
    name = _BRACKET_NOISE.sub("", name)
    prev = None
    while prev != name:
        prev = name
        name = _TRAIL_NOISE.sub("", name).strip()
    name = re.sub(r'\s*\[[\w-]{11}\]\s*', '', name)
    name = re.sub(r'\s*[-–—]\s*YouTube\s*$', '', name, flags=re.IGNORECASE)
    name = re.sub(
        r'\s*[-–—]?\s*[\(\[\{]?\s*(?:feat\.?|ft\.?|featuring|f\.)\s*'
        r'[^\]\)\}]*[\]\)\}]?\s*', ' ', name, flags=re.IGNORECASE
    )
    # "Artist - Song Title" -> "Song Title": the artist prefix is noise,
    # the song title is what identifies the file.
    idx = name.find(" - ")
    if idx > 0:
        name = name[idx + 3:]
    name = _JUNK_CHARS.sub("", name)
    name = re.sub(r'[\[\](){}#&,;:!?@$%^*+=<>"\'/\\|~`]', '', name)
    name = re.sub(r'[–—]', '-', name)
    name = re.sub(r'\s+', ' ', name).strip().strip('. ')
    if len(name) > 60:
        name = name[:60]
        cut = name.rfind(' ')
        if cut > 30:
            name = name[:cut]
    return name.strip() or "untitled"


# Windows refuses CON, PRN, AUX, NUL and COM1-9 / LPT1-9 as filenames, with any
# extension. Rename rather than fail the whole batch on one bad track name.
_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} \
            | {f"lpt{i}" for i in range(1, 10)}


def safe_stem(name):
    stem = name.rstrip(". ")
    if not stem:
        return "_"
    # Windows treats "CON.foo" as the CON device too: only the part before
    # the first dot matters.
    if stem.split(".", 1)[0].lower() in _RESERVED:
        return f"_{stem}"
    return stem


_INVALID_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


def safe_filename(name, max_len=120):
    """Make a remote title safe as a single path component.

    Download titles are untrusted: they can contain '/', ':', '?' or be
    longer than the filesystem limit. Keep the readable text, replace
    forbidden characters, and never return an empty or reserved name.
    """
    name = unicodedata.normalize("NFKC", str(name or ""))
    name = _INVALID_FS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip().strip(". ")
    if len(name) > max_len:
        name = name[:max_len].rstrip(". ")
    return safe_stem(name) if name else "untitled"


def unique_path(parent, stem, ext, reserved, allow_existing=False):
    """Collision-free destination, also reserving names planned this run.

    allow_existing hands back a path that already exists (convert_file then
    reports it as skipped) instead of renaming the job to *_1. This keeps a
    second run into --out from piling up duplicates.
    """
    path = parent / f"{stem}{ext}"
    key = str(path).lower()
    if allow_existing and path.exists() and key not in reserved:
        reserved.add(key)
        return path
    n = 1
    while path.exists() or key in reserved:
        path = parent / f"{stem}_{n}{ext}"
        key = str(path).lower()
        n += 1
    reserved.add(key)
    return path


def output_parent(src, settings, root=None):
    """Where the converted file goes. Preserves the source's subfolder."""
    if not settings.output_dir:
        return src.parent
    if root:
        try:
            return settings.output_dir / src.relative_to(root).parent
        except ValueError:
            pass
    return settings.output_dir


def get_output_path(src, dst_ext, settings, root=None, create=True, reserved=None,
                    allow_existing=False):
    name = src.stem
    if settings.simplify:
        name = simplify_name(name)
    if settings.strip_diacritics:
        name = strip_diacritics(name)
    name = safe_stem(name)
    parent = output_parent(src, settings, root)
    if create:
        parent.mkdir(parents=True, exist_ok=True)
    if reserved is None:
        reserved = set()
    return unique_path(parent, name, dst_ext, reserved, allow_existing=allow_existing)


def plan_jobs(files, dst_ext, settings, root=None):
    """Build (src, dst, display) jobs without racing on duplicate names.

    Collisions are reserved in memory. This matters when simplify or
    strip-diacritics maps two different source names onto one destination:
    checking only dst.exists() would hand both jobs the same path.
    Dry-run must not create directories, so create is disabled there.
    With an explicit output dir, an existing destination is kept so the
    job is reported as skipped instead of becoming name_1, name_2, ...
    """
    reserved = set()
    jobs = []
    for f in files:
        dst = get_output_path(f, dst_ext, settings, root,
                              create=not settings.dry_run, reserved=reserved,
                              allow_existing=bool(settings.output_dir))
        jobs.append((f, dst, get_short_name(f.stem)))
    return jobs


def plan_download_jobs(got, tgt_ext, settings):
    """Turn downloaded (path, title) pairs into safe, collision-free jobs."""
    parent = settings.output_dir or Path.cwd()
    parent.mkdir(parents=True, exist_ok=True)
    reserved = set()
    jobs = []
    for path, title in got:
        name = title
        if settings.simplify:
            name = simplify_name(name)
        if settings.strip_diacritics:
            name = strip_diacritics(name)
        dst = unique_path(parent, safe_filename(name), tgt_ext, reserved)
        jobs.append((path, dst, title))
    return jobs


def get_short_name(name):
    idx = name.find(" - ")
    return name[idx + 3:] if idx > 0 else name


def format_size(n):
    if n < 1024:
        return f"{n}B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f}KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f}MB"
    return f"{n / 1024 ** 3:.2f}GB"


def fmt_dur(sec):
    sec = int(max(0, sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"


def _match(f, src_ext):
    try:
        if not f.is_file():
            return False
    except OSError:
        return False
    return f.suffix.lower() in (ALL_AUDIO_EXTS if src_ext is None else {src_ext})


def _iter_files(d, recursive):
    """Yield files under d, ignoring unreadable dirs and broken symlinks."""
    if recursive:
        for base, _dirs, names in os.walk(d, onerror=lambda _e: None, followlinks=False):
            for n in names:
                p = Path(base) / n
                try:
                    if p.is_file():
                        yield p
                except OSError:
                    continue
    else:
        try:
            entries = list(d.iterdir())
        except OSError:
            return
        for p in entries:
            try:
                if p.is_file():
                    yield p
            except OSError:
                continue


def _first_match(d, src_ext, recursive):
    return next((f for f in _iter_files(d, recursive) if _match(f, src_ext)), None)


def scan_dirs(root, src_ext):
    """Directories under root that hold audio. root included if it has audio."""
    dirs = []
    if _first_match(root, src_ext, recursive=False) is not None:
        dirs.append(root)
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return dirs
    for d in entries:
        try:
            if d.is_dir() and _first_match(d, src_ext, recursive=True) is not None:
                dirs.append(d)
        except OSError:
            continue
    return dirs


def collect_files(dirs, src_ext, exclude=None):
    """Flatten selected dirs into a deduped, sorted file list.

    Selected dirs often nest (Album and Album/Disc1). rglob from both yields
    the same file twice; converting it twice races two ffmpeg processes onto
    one destination. Dedupe here so every caller is safe.

    Files under `exclude` (the output dir, when it sits inside the source
    tree) are skipped, otherwise each run would re-convert its own output.
    """
    exc = os.path.normcase(str(exclude.resolve())) if exclude else None
    seen = set()
    out = []
    for d in dirs:
        for f in _iter_files(d, recursive=True):
            if not _match(f, src_ext):
                continue
            try:
                key = os.path.normcase(str(f.resolve()))
            except OSError:
                continue
            if exc and key.startswith(exc + os.sep):
                continue
            if key in seen:
                continue
            seen.add(key)
            out.append(f)
    return sorted(out)


# --------------------------------------------------------------------------
# Conversion core
# --------------------------------------------------------------------------

def clamp_sample_rate(codec_info, rate):
    """Clamp a requested rate to the codec's max and its allowed set."""
    if rate <= 0:
        return 0
    rate = min(int(rate), codec_info["max_sr"])
    allowed = codec_info.get("supported_sr")
    if allowed and rate not in allowed:
        # nearest allowed rate; prefer the higher one on a tie
        rate = min(allowed, key=lambda r: (abs(r - rate), -r))
    return rate


def probe_audio(path):
    """Return (sample_rate, channels) for the first audio stream.

    (None, None) when ffprobe is missing or the file cannot be read; ffmpeg
    then reports the real error later.
    """
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=sample_rate,channels",
             "-of", "json", str(path)],
            capture_output=True, text=True, errors="replace", timeout=30,
        )
        if p.returncode == 0:
            data = json.loads(p.stdout or "{}")
            stream = (data.get("streams") or [{}])[0]
            sr = int(stream.get("sample_rate") or 0) or None
            ch = int(stream.get("channels") or 0) or None
            return sr, ch
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None, None


def _needs_probe(codec_info, settings):
    """Only pay for ffprobe when the source's rate/channels can matter."""
    return bool(
        settings.normalize
        or settings.sample_rate
        or settings.channels
        or codec_info.get("supported_sr")
        or codec_info.get("max_channels")
        or codec_info["max_sr"] < 192000
    )


def build_ffmpeg_cmd(src, dst, codec, codec_info, settings, src_sr=None, src_channels=None):
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
           # file-level parallelism is the bottleneck; one thread per process
           # avoids oversubscribing cores and is measurably faster in batches
           "-threads", "1", "-i", str(src)]
    # Always take the first audio stream only. Without this an m4a with cover
    # art maps the picture as video and the mp3 muxer rejects it.
    cmd += ["-map", "0:a:0", "-vn"]
    cmd += ["-map_metadata", "-1"] if settings.strip_meta else ["-map_metadata", "0"]
    cmd += ["-c:a", codec]
    cmd += quality_params(codec_info, settings.quality)[0]

    # loudnorm resamples internally (up to 192 kHz), so without -ar the output
    # balloons and wmav2 refuses anything above 48 kHz. Pin the rate whenever
    # the filter runs, and clamp anything the codec cannot take.
    rate = settings.sample_rate
    if rate <= 0 and settings.normalize:
        rate = src_sr or min(48000, codec_info["max_sr"])
    if rate <= 0 and src_sr and src_sr > codec_info["max_sr"]:
        rate = src_sr
    if rate > 0:
        cmd += ["-ar", str(clamp_sample_rate(codec_info, rate))]

    max_ch = codec_info.get("max_channels")
    channels = settings.channels
    if channels > 0 and max_ch:
        channels = min(channels, max_ch)
    elif channels <= 0 and max_ch and src_channels and src_channels > max_ch:
        channels = max_ch
    if channels > 0:
        cmd += ["-ac", str(channels)]

    if settings.normalize:
        # single pass only: loudnorm's integrated loudness is an estimate here.
        # Two-pass is exact but doubles process count.
        cmd += ["-af", "loudnorm=I=-16:LRA=11:TP=-1.5"]
    # ALAC needs an explicit muxer: its menu extension is not a container.
    fmt = codec_info.get("container")
    if fmt:
        cmd += ["-f", fmt]
    cmd += [str(dst)]
    return cmd


def same_format(src, dst, settings):
    """True when re-encoding would only lose quality.

    Same-extension conversions are pointless unless the user asks for a
    real change (sample rate, channels, normalize) or passes --force.
    """
    if settings.force or settings.sample_rate or settings.channels or settings.normalize:
        return False
    return src.suffix.lower() == dst.suffix.lower()


def convert_file(src, dst, codec, codec_info, settings, display=None):
    """Convert one file. Returns (status, name, orig_size, new_size, detail).

    The original is unlinked only after ffmpeg exits 0 AND dst is non-empty,
    and only when settings.keep is off. An in-place re-encode writes a
    temporary sibling first and replaces the source atomically.
    """
    name = display or get_short_name(src.stem)
    try:
        same_path = src.resolve() == dst.resolve()
    except OSError:
        same_path = False
    if same_path:
        if same_format(src, dst, settings):
            return "skip", name, 0, 0, ""
        work_dst = dst.with_name(f".{dst.stem}.hiyoconvert.tmp{dst.suffix}")
    else:
        if dst.exists():
            return "skip", name, 0, 0, ""
        if same_format(src, dst, settings):
            return "skip", name, 0, 0, "same format (use --force to re-encode)"
        work_dst = dst
    try:
        orig_size = src.stat().st_size
    except OSError as e:
        return "fail", name, 0, 0, str(e)

    src_sr = src_ch = None
    if _needs_probe(codec_info, settings):
        src_sr, src_ch = probe_audio(src)
    cmd = build_ffmpeg_cmd(src, work_dst, codec, codec_info, settings, src_sr, src_ch)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    except OSError as e:
        return "fail", name, orig_size, 0, str(e)

    if p.returncode != 0:
        try:
            work_dst.unlink(missing_ok=True)
        except OSError:
            pass
        return "fail", name, orig_size, 0, _ff_error(p, "ffmpeg")
    if not work_dst.exists():
        return "fail", name, orig_size, 0, tr("no_output")
    new_size = work_dst.stat().st_size
    if new_size == 0:
        try:
            work_dst.unlink()
        except OSError:
            pass
        return "fail", name, orig_size, 0, tr("no_output")

    if same_path:
        try:
            os.replace(work_dst, src)
        except OSError as e:
            try:
                work_dst.unlink()
            except OSError:
                pass
            return "fail", name, orig_size, 0, str(e)
        return "ok", name, orig_size, new_size, ""
    # Same-dir same-format re-encode: the planner had to pick name_1 because
    # name.ext was the source. Keep the original name instead of renaming it.
    replace_src = (not settings.keep and src.parent == dst.parent
                   and src.suffix.lower() == dst.suffix.lower()
                   and dst.stem.startswith(src.stem + "_"))
    if replace_src:
        try:
            os.replace(dst, src)
        except OSError:
            pass
    elif not settings.keep:
        try:
            src.unlink()
        except OSError:
            pass
    return "ok", name, orig_size, new_size, ""


def _ff_error(proc, label):
    err = (proc.stderr or "").strip().splitlines()
    return f"{label} {proc.returncode}: {err[-1]}" if err else f"{label} {proc.returncode}"


# --------------------------------------------------------------------------
# Batch runner with progress
# --------------------------------------------------------------------------

class Stats:
    def __init__(self, total):
        self.lock = threading.Lock()
        self.total = total
        self.done = self.ok = self.skip = self.fail = 0
        self.cur = ""
        self.stop = False

    def tick(self, status, name=""):
        with self.lock:
            self.done += 1
            self.cur = name
            if status == "ok":
                self.ok += 1
            elif status == "skip":
                self.skip += 1
            else:
                self.fail += 1

    def snapshot(self):
        with self.lock:
            return self.done, self.total, self.ok, self.skip, self.fail, self.cur


def _progress_loop(st, start):
    width = 34
    printed = False
    while not st.stop:
        d, t, ok, sk, fl, cur = st.snapshot()
        pct = (d / t * 100) if t else 100.0
        filled = int(width * pct / 100)
        el = time.time() - start
        rate = d / el if el > 0.01 and d else 0.0
        eta = (t - d) / rate if rate > 0 else 0.0
        bar = "█" * filled + "░" * (width - filled)
        line1 = (f"  {bar} {pct:5.1f}%  {d}/{t}  "
                 f"{fmt_dur(eta)} {tr('eta')}  {rate:.1f} {tr('per_sec')}")
        short = cur if len(cur) <= 52 else cur[:49] + "..."
        line2 = f"  {C.CYN}↳{C.RST} {C.LG}{short}{C.RST}"
        if printed:
            sys.stdout.write("\033[2A")
        sys.stdout.write("\r" + line1 + "\033[K\n")
        sys.stdout.write("\r" + line2 + "\033[K\n")
        sys.stdout.flush()
        printed = True
        time.sleep(0.1)
    if printed:
        # clear both lines and leave the cursor at the start of the first one
        sys.stdout.write("\033[2A\r\033[K\n\r\033[K\033[1A\r")
        sys.stdout.flush()


def run_batch(jobs, codec, codec_info, settings, threads=None):
    """jobs: list of (src, dst, display). Returns a summary dict."""
    total = len(jobs)
    threads = threads or max(1, (os.cpu_count() or 2) - 1)
    threads = max(1, min(threads, total))
    st = Stats(total)
    errors = []
    total_orig = total_new = 0
    interrupted = False
    start = time.time()

    cprint(f"\n  {C.BOLD}{C.CYN}╒ {tr('converting')} {total} {tr('files')} "
           f"({tr('threads')}: {threads}){C.RST}")

    pool = ThreadPoolExecutor(max_workers=threads)
    render = threading.Thread(target=_progress_loop, args=(st, start), daemon=True)
    fut = {}
    try:
        for src, dst, disp in jobs:
            fut[pool.submit(convert_file, src, dst, codec, codec_info, settings, disp)] = src
        if sys.stdout.isatty():
            render.start()
        for f in as_completed(fut):
            try:
                status, name, osz, nsz, detail = f.result()
            except Exception as e:  # noqa: BLE001 - one bad file must not kill the batch
                src = fut[f]
                status, name, osz, nsz, detail = "fail", src.stem, 0, 0, repr(e)
            st.tick(status, name)
            if status == "ok":
                total_orig += osz
                total_new += nsz
            elif status == "fail":
                errors.append((fut[f], detail))
    except KeyboardInterrupt:
        interrupted = True
        st.stop = True
        cprint(f"\n  {C.YLW}[!] {tr('interrupted')}{C.RST}")
        for f in fut:
            f.cancel()
    finally:
        st.stop = True
        pool.shutdown(wait=True)
        if render.is_alive():
            render.join(timeout=1)

    d, t, ok, sk, fl, _ = st.snapshot()
    elapsed = time.time() - start

    cprint(f"\n  {C.BOLD}{C.CYN}╕ {tr('summary_title')} / {tr('done')} {C.RST}")
    cprint(f"  {C.GRN}{ok} {tr('ok')}{C.RST}   "
           f"{C.YLW}{sk} {tr('skip')}{C.RST}   "
           f"{C.RED}{fl} {tr('fail')}{C.RST}   "
           f"{C.LG}{t - d} {tr('cancelled')}{C.RST}")
    cprint(f"  {tr('time')}: {fmt_dur(elapsed)}")
    if total_orig and total_new:
        delta = total_orig - total_new
        word = tr("smaller") if delta >= 0 else tr("larger")
        cprint(f"  {tr('size')}: {format_size(total_orig)} → {format_size(total_new)} "
               f"({format_size(abs(delta))} {word})")
    if not settings.keep:
        cprint(f"  {C.LG}{tr('deleted')}: {ok}{C.RST}")

    if errors:
        # cwd may be read-only (System32, /usr/local/bin); fall back to the
        # config dir and then the temp dir instead of silently dropping the log.
        log = None
        for directory in (Path.cwd(), CONFIG_DIR, Path(tempfile.gettempdir())):
            candidate = directory / "hiyo-convert_errors.log"
            try:
                directory.mkdir(parents=True, exist_ok=True)
                with open(candidate, "w", encoding="utf-8") as fh:
                    for path, detail in errors:
                        fh.write(f"{path}\t{detail}\n")
                log = candidate
                break
            except OSError:
                continue
        cprint(f"\n  {C.YLW}{tr('failed_list')} ({len(errors)}):{C.RST}")
        for path, detail in errors[:10]:
            cprint(f"    {C.RED}✗{C.RST} {path.name}  {C.LG}{detail}{C.RST}")
        if len(errors) > 10:
            cprint(f"    {C.LG}... +{len(errors) - 10}{C.RST}")
        if log:
            cprint(f"  {C.LG}{tr('log_at')}: {log}{C.RST}")

    return {"ok": ok, "skip": sk, "fail": fl, "cancelled": t - d,
            "elapsed": elapsed, "errors": errors, "interrupted": interrupted}


# --------------------------------------------------------------------------
# YouTube / Spotify
# --------------------------------------------------------------------------

SPOTIFY_PAGE = "https://open.spotify.com/embed/{kind}/{sid}"
_SPOTIFY_URL = re.compile(
    r"^https?://(?:open\.)?spotify\.com/(?:intl-[a-z-]+/)?"
    r"(track|album|playlist|episode|show)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_SHORT = re.compile(r"^https?://spotify\.link/", re.IGNORECASE)
_YT_URL = re.compile(r"^https?://(?:[\w-]+\.)?(?:youtube\.com|youtu\.be)/", re.IGNORECASE)
_USER_AGENT = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) HiyoConvert/{__version__}"
_HTTP_MAX = 8 * 1024 * 1024  # embed pages and redirects are small; don't OOM on a huge body


def classify_url(url):
    """Return 'youtube', 'spotify' or None. Pure, so it is unit-tested."""
    if _YT_URL.match(url):
        return "youtube"
    if _SPOTIFY_URL.match(url) or _SPOTIFY_SHORT.match(url):
        return "spotify"
    return None


def _http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(_HTTP_MAX + 1)
        if len(body) > _HTTP_MAX:
            raise OSError(f"response larger than {_HTTP_MAX} bytes: {url}")
        return body.decode("utf-8", "replace"), resp.geturl()


def _spotify_parts(url):
    """Extract (kind, id) from a Spotify URL, following spotify.link."""
    if _SPOTIFY_SHORT.match(url):
        try:
            _, final = _http_get(url)
        except (urllib.error.URLError, OSError):
            return None, None
        url = final
    m = _SPOTIFY_URL.match(url)
    return (m.group(1), m.group(2)) if m else (None, None)


def _split_artists(subtitle):
    # Spotify's embed separates artists with a thin space (U+2009), often
    # after a real comma: "A,\u2009B". Normalize both forms to "A, B".
    text = (subtitle or "").strip()
    text = re.sub(r"\s*,\s*[\u2009\u00a0]\s*", ", ", text)
    return re.sub(r"[\u2009\u00a0]+", ", ", text)


def parse_spotify_embed(html):
    """Parse the __NEXT_DATA__ blob in a Spotify embed page.

    Works without an API key. Track pages carry one entity; album and
    playlist pages carry a trackList. Pure, so fixtures can test it.
    """
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        re.S,
    )
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
        entity = data["props"]["pageProps"]["state"]["data"]["entity"]
    except (ValueError, KeyError, TypeError):
        return []

    if entity.get("type") == "track":
        title = entity.get("title") or entity.get("name") or ""
        artists = [a.get("name") for a in entity.get("artists") or [] if a.get("name")]
        return [{"title": title, "artist": ", ".join(artists)}] if title else []

    tracks = []
    for item in entity.get("trackList") or []:
        title = item.get("title") or ""
        if title:
            tracks.append({"title": title, "artist": _split_artists(item.get("subtitle"))})
    return tracks


def spotify_metadata(url):
    """Resolve a track/album/playlist URL to [{title, artist}]."""
    kind, sid = _spotify_parts(url)
    if not kind:
        cprint(f"  {C.RED}[!] {tr('invalid_url')}: {url}{C.RST}")
        return []
    if kind in ("episode", "show"):
        cprint(f"  {C.RED}[!] Spotify {kind} URLs are not supported{C.RST}")
        return []
    try:
        html, _ = _http_get(SPOTIFY_PAGE.format(kind=kind, sid=sid))
    except (urllib.error.URLError, OSError) as e:
        cprint(f"  {C.RED}[{tr('fail')}]{C.RST} {url}  {C.LG}{e}{C.RST}")
        return []
    tracks = parse_spotify_embed(html)
    if not tracks:
        cprint(f"  {C.RED}[{tr('fail')}]{C.RST} {url}  {C.LG}no tracks in embed{C.RST}")
    return tracks


def _entry_filepath(info, temp_dir):
    """Find the file yt-dlp wrote for one video entry."""
    if not info:
        return None
    # ytsearch1: returns a playlist-shaped wrapper; unwrap its first video.
    entries = info.get("entries")
    if entries:
        for entry in entries:
            if entry:
                return _entry_filepath(entry, temp_dir)
        return None
    for item in info.get("requested_downloads") or []:
        path = item.get("filepath") or item.get("_filename")
        if path and Path(path).is_file():
            return Path(path)
    vid = info.get("id") or ""
    ext = info.get("ext") or ""
    if vid and ext:
        path = temp_dir / f"{vid}.{ext}"
        if path.is_file():
            return path
    if vid:
        # Exact stem only: a prefix match can pick another video's file or a
        # leftover .part / .ytdl / .info.json from a parallel download.
        try:
            for f in temp_dir.iterdir():
                if not f.is_file() or f.suffix.lower() in (".part", ".ytdl", ".json", ".temp"):
                    continue
                if f.stem == vid:
                    return f
        except OSError:
            return None
    return None


def download_youtube(url, temp_dir):
    """Download a video or every entry of a playlist. Returns [(path, title)]."""
    try:
        import yt_dlp
    except ImportError:
        cprint(f"  {C.RED}[!] pip install yt-dlp{C.RST}")
        return []
    # One directory per download: two URLs (or two Spotify tracks resolving to
    # the same video) must never write the same file or .part concurrently.
    job_dir = Path(tempfile.mkdtemp(prefix="yt_", dir=temp_dir))
    out = str(job_dir / "%(id)s.%(ext)s")
    opts = {"format": "bestaudio/best", "outtmpl": out, "quiet": True,
            "no_warnings": True, "noprogress": True, "noplaylist": False}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:  # noqa: BLE001 - yt_dlp raises many types
        cprint(f"  {C.RED}[{tr('fail')}]{C.RST} {url}  {C.LG}{e}{C.RST}")
        return []

    entries = list(info.get("entries") or [info]) if info else []
    got = []
    for entry in entries:
        if not entry:
            continue
        path = _entry_filepath(entry, job_dir)
        if path:
            got.append((path, entry.get("title") or path.stem))
    if not got:
        cprint(f"  {C.RED}[{tr('fail')}]{C.RST} {url}  {C.LG}{tr('no_files')}{C.RST}")
    return got


def download_spotify(url, temp_dir, threads=None):
    """Resolve Spotify metadata, then fetch the best YouTube match per track.

    Spotify has no public audio API. The embed page gives title/artists;
    yt-dlp searches YouTube for each one. NOT Spotify's audio.
    """
    try:
        import yt_dlp
    except ImportError:
        cprint(f"  {C.RED}[!] pip install yt-dlp{C.RST}")
        return []

    tracks = spotify_metadata(url)
    if not tracks:
        return []
    if len(tracks) >= 100:
        cprint(f"  {C.YLW}[!] Spotify embed returns at most 100 tracks; "
               f"only the first 100 of this playlist are used{C.RST}")
    cprint(f"  {C.LG}[Spotify] {len(tracks)}{C.RST}")

    base_opts = {"format": "bestaudio/best", "quiet": True,
                 "no_warnings": True, "noprogress": True}
    errors = []
    lock = threading.Lock()

    def one(track):
        title = track.get("title") or ""
        artist = track.get("artist") or ""
        query = f"{artist} - {title}" if artist else title
        job_dir = Path(tempfile.mkdtemp(prefix="sp_", dir=temp_dir))
        opts = dict(base_opts, outtmpl=str(job_dir / "%(id)s.%(ext)s"))
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearch1:{query}", download=True)
            path = _entry_filepath(info, job_dir)
            if path:
                return (path, query)
            with lock:
                errors.append((query, tr("no_files")))
            return None
        except Exception as e:  # noqa: BLE001 - one track must not kill the list
            with lock:
                errors.append((query, str(e)[:200]))
            return None

    workers = threads or max(1, min(4, len(tracks)))
    workers = max(1, min(workers, len(tracks)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, tracks))
    got = [r for r in results if r]
    failed = len(results) - len(got)
    if failed:
        cprint(f"  {C.YLW}[!] {failed}/{len(results)} {tr('fail')}{C.RST}")
        for query, detail in errors[:3]:
            cprint(f"    {C.RED}✗{C.RST} {query}  {C.LG}{detail}{C.RST}")
    return got


def download_urls(urls, temp_dir, threads=None):
    got = []
    lock = threading.Lock()

    def one(item):
        kind, url = item
        if kind == "spotify":
            res = download_spotify(url, temp_dir, threads)
        else:
            res = download_youtube(url, temp_dir)
        for path, title in res:
            with lock:
                got.append((path, title))

    if not urls:
        return got
    cprint(f"\n  {C.BOLD}{C.CYN}╒ {tr('downloading')} ({len(urls)}){C.RST}")
    workers = threads or max(1, min(os.cpu_count() or 2, len(urls)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, urls))
    return got


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

def pick_menu(items, prompt=""):
    for i, (label, *_) in enumerate(items, 1):
        cprint(f"  {C.BOLD}[{i}]{C.RST} {label}")
    cprint(f"  {C.BOLD}[Q]{C.RST} {tr('quit')}")
    while True:
        sel = ask(f"  {C.CYN}›{C.RST} {prompt}").strip().lower()
        if sel in ("q", "\x03"):
            raise Abort
        try:
            n = int(sel)
            if 1 <= n <= len(items):
                return items[n - 1]
        except ValueError:
            pass


def pick_directory():
    items = [(tr("choose_dir_curr"), 1), (tr("choose_dir_enter"), 2)]
    if sys.platform == "win32":
        items.append((tr("choose_dir_browse"), 3))
    cprint(f"\n  {C.BOLD}{C.CYN}╒ {tr('choose_dir_title')} {C.RST}")
    for i, (label, _) in enumerate(items, 1):
        cprint(f"  {C.BOLD}[{i}]{C.RST} {label}")
    cprint(f"  {C.BOLD}[Q]{C.RST} {tr('back_to_menu')}")
    while True:
        sel = ask(f"  {C.CYN}›{C.RST} ").strip().lower()
        if sel in ("q", "\x03"):
            raise Abort
        if sel == "1":
            return Path.cwd()
        if sel == "2":
            p = ask(f"  {C.CYN}›{C.RST} {tr('choose_dir_path')}: ").strip()
            if p and Path(p).expanduser().is_dir():
                return Path(p).expanduser().resolve()
            cprint(f"  {C.YLW}[!] {tr('choose_dir_invalid')}{C.RST}")
        elif sel == "3" and sys.platform == "win32":
            picked = _windows_folder_picker()
            if picked:
                return Path(picked).resolve()
            cprint(f"  {C.YLW}[!] {tr('choose_dir_invalid')}{C.RST}")


def _windows_folder_picker():
    script = (
        'Add-Type -AssemblyName System.Windows.Forms;'
        '$f=New-Object System.Windows.Forms.FolderBrowserDialog;'
        '$f.Description="Select a music folder";'
        'if($f.ShowDialog() -eq "OK"){Write-Output $f.SelectedPath}'
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                           capture_output=True, text=True, timeout=20)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def choose_language():
    clear_screen()
    cprint(f"\n  {C.BOLD}{C.CYN}╒ HiyoConvert{C.RST}\n")
    cprint(f"  {C.LG}{LANG['en']['choose_lang']}{C.RST}")
    cprint(f"  {C.BOLD}[1]{C.RST} English")
    cprint(f"  {C.BOLD}[2]{C.RST} Tiếng Việt")
    cprint(f"  {C.BOLD}[Q]{C.RST} {LANG['en']['quit']}")
    while True:
        sel = ask("  › ").strip().lower()
        if sel == "1":
            return "en"
        if sel == "2":
            return "vi"
        if sel in ("q", "\x03"):
            raise Abort


def input_urls():
    cprint(f"\n  {C.BOLD}{C.CYN}╒ {tr('enter_urls')}{C.RST}")
    urls = []
    while True:
        line = ask("  › ").strip()
        if line == "\x03":
            raise Abort
        if not line:
            break
        if line.lower() in ("q", "quit"):
            raise Abort
        for part in re.split(r"[,\s]+", line):
            kind = classify_url(part)
            if kind:
                urls.append((kind, part))
            else:
                cprint(f"  {C.YLW}[!] {tr('invalid_url')}: {part}{C.RST}")
    if not urls:
        cprint(f"  {C.YLW}[!] {tr('no_urls')}{C.RST}")
        raise Abort
    return urls


def toggle(value):
    return not value


def show_banner():
    banner = r"""
$$   $$\ $$                      $$$$$$\                                                     $$\
$$ |  $$ |\__|                    $$  __$$\                                                    $$ |
$$ |  $$ |$$\ $$\   $$\  $$$$$$\  $$ /  \__| $$$$$$\  $$$$$$$\ $$\    $$\  $$$$$$\   $$$$$$\ $$$$$$\
$$$$$$$$ |$$ |$$ |  $$ |$$  __$$\ $$ |      $$  __$$\ $$  __$$\\$$\  $$  |$$  __$$\ $$  __$$\\_$$  _|
$$  __$$ |$$ |$$ |  $$ |$$ /  $$ |$$ |      $$ /  $$ |$$ |  $$ |\$$\$$  / $$$$$$$$ |$$ |  \__| $$ |
$$ |  $$ |$$ |$$ |  $$ |$$ |  $$ |$$ |  $$\ $$ |  $$ |$$ |  $$ | \$$$  /  $$   ____|$$ |       $$ |$$\
$$ |  $$ |$$ |\$$$$$$$ |\$$$$$$  |\$$$$$$  |\$$$$$$  |$$ |  $$ |  \$  /   \$$$$$$$\ $$ |       \$$$$  |
\__|  \__|\__| \____$$ | \______/  \______/  \______/ \__|  \__|   \_/     \_______|\__|        \____/
              $$\   $$ |
              \$$$$$$  |
               \______/"""
    for line in banner.splitlines():
        cprint(line, C.CYN)
        time.sleep(0.025)
    time.sleep(0.35)


def _flag(on, invert=False):
    return tr("no") if (on == invert) else tr("yes")


def draw_menu(settings, root, src_type, src_ext, tgt_ext, codec_info):
    cprint(f"  {C.BOLD}{C.CYN}╒ {tr('title')}{C.RST}")
    src_label = tr("src_url") if src_type == "url" else tr("src_local")
    cprint(f"  {C.BOLD}[S]{C.RST} {tr('current_src')}: {C.WHT}{src_label}{C.RST}")
    cprint(f"  {C.BOLD}[T]{C.RST} {tr('target')}:        "
           f"{C.WHT}{codec_info['name']}{C.RST}")
    if src_type == "local":
        filt = tr("all") if src_ext is None else src_ext
        cprint(f"  {C.BOLD}[F]{C.RST} {tr('src_filter')}: {C.WHT}{filt}{C.RST}")
    cprint(f"  {C.BOLD}[D]{C.RST} {tr('change_dir')}:  {C.WHT}{root}{C.RST}")
    lang_name = "Tiếng Việt" if L is LANG["vi"] else "English"
    cprint(f"  {C.BOLD}[L]{C.RST} {tr('language')}: {C.WHT}{lang_name}{C.RST}")
    cprint(f"\n  {C.BOLD}{C.CYN}╘ {tr('settings_hdr')}{C.RST}")
    _, qlabel = quality_params(codec_info, settings.quality)
    od = str(settings.output_dir) if settings.output_dir else tr("none")
    sr = f"{settings.sample_rate} Hz" if settings.sample_rate else tr("original")
    ch = {0: tr("original"), 1: "Mono", 2: "Stereo"}.get(settings.channels, "?")
    rows = [
        ("1", tr("quality"), f"{settings.quality}/10 {C.LG}({qlabel}){C.RST}"),
        ("2", tr("output_dir"), f"{C.LG}{od}{C.RST}"),
        ("3", tr("sample_rate"), f"{C.LG}{sr}{C.RST}"),
        ("4", tr("channels"), f"{C.LG}{ch}{C.RST}"),
        ("5", tr("normalize"), f"{C.MAG}{_flag(settings.normalize)}{C.RST}"),
        ("6", tr("strip_meta"), f"{C.MAG}{_flag(settings.strip_meta)}{C.RST}"),
        ("7", tr("simplify"), f"{C.MAG}{_flag(settings.simplify)}{C.RST}"),
        ("8", tr("strip_diacritics"), f"{C.MAG}{_flag(settings.strip_diacritics)}{C.RST}"),
        ("9", tr("keep"), f"{C.MAG}{_flag(settings.keep)}{C.RST}"),
        ("0", tr("dry_run"), f"{C.MAG}{_flag(settings.dry_run)}{C.RST}"),
    ]
    for key, label, val in rows:
        cprint(f"  {C.BOLD}[{key}]{C.RST} {label:<22} {val}")
    cprint(f"  {C.BOLD}{'─' * 46}{C.RST}")
    cprint(f"  {C.BOLD}[Enter]{C.RST} {C.CYN}{C.BOLD}{tr('start_now')}{C.RST}"
           f"        {C.BOLD}[Q]{C.RST} {tr('quit')}")


def edit_setting(settings, key, codec_info):
    if key == "1":
        try:
            v = int(ask(f"  {C.CYN}›{C.RST} 1-10 (10=best): ").strip())
            settings.quality = max(1, min(10, v))
        except ValueError:
            pass
    elif key == "2":
        p = ask(f"  {C.CYN}›{C.RST} {tr('choose_dir_path')} (blank = {tr('none')}): ").strip()
        if p == "\x03":
            return
        if not p:
            settings.output_dir = None
            return
        try:
            out = Path(p).expanduser().resolve()
            if not settings.dry_run:
                out.mkdir(parents=True, exist_ok=True)
            settings.output_dir = out
        except OSError as e:
            cprint(f"  {C.YLW}[!] {e}{C.RST}")
    elif key == "3":
        item = pick_menu([(tr("original") if v == 0 else f"{v} Hz", v) for v in SAMPLE_RATES])
        settings.sample_rate = item[1]
    elif key == "4":
        item = pick_menu([(tr("original") if v == 0 else ("Mono" if v == 1 else "Stereo"), v)
                          for v in CHANNELS])
        settings.channels = item[1]
    elif key in ("5", "6", "7", "8", "9", "0"):
        attr = {"5": "normalize", "6": "strip_meta", "7": "simplify",
                "8": "strip_diacritics", "9": "keep", "0": "dry_run"}[key]
        setattr(settings, attr, toggle(getattr(settings, attr)))
    _ = codec_info


def confirm(total, src_ext, tgt_ext, codec_info, settings, warn_delete=None):
    cprint(f"\n  {C.BOLD}{C.CYN}╒═ {tr('confirm_title')}{C.RST}")
    srcs = tr("all") if src_ext is None else src_ext
    cprint(f"  {C.BOLD}{total}{C.RST} {tr('files')} {C.LG}{srcs}{C.RST} "
           f"→ {C.BOLD}{codec_info['name']}{C.RST}")
    _, qlabel = quality_params(codec_info, settings.quality)
    bits = [qlabel]
    if settings.sample_rate:
        sr = clamp_sample_rate(codec_info, settings.sample_rate)
        bits.append(f"{sr} Hz")
    if settings.channels:
        bits.append("Mono" if settings.channels == 1 else "Stereo")
    if settings.normalize:
        bits.append("loudnorm")
    cprint(f"  {C.LG}{' · '.join(bits)}{C.RST}")
    cprint(f"  {C.LG}→{C.RST} {settings.output_dir or tr('original')}")
    if warn_delete is None:
        warn_delete = not settings.keep
    if warn_delete:
        cprint(f"  {C.YLW}{C.BOLD}⚠  {tr('confirm_warn_delete')}{C.RST}")
    else:
        cprint(f"  {C.GRN}✓{C.RST} {tr('confirm_warn_keep')}")
    # Explicit y/yes: Enter and a stray Esc must never start a run that can
    # delete originals. input() cannot see Esc on Windows anyway.
    ans = ask(f"  {C.LG}{tr('confirm_run')}{C.RST} ").strip().lower()
    return ans in ("y", "yes")


def run_local(settings, root, src_ext, tgt_ext, codec, codec_info, threads=None):
    cprint(f"  {tr('scanning')}...", C.DIM)
    dirs = spinner_task(tr("scanning"), scan_dirs, root, src_ext)
    files = collect_files(dirs, src_ext, exclude=settings.output_dir)
    if not files:
        cprint(f"  {C.YLW}[!] {tr('no_files')}{C.RST}")
        return
    cprint(f"  {tr('found')} {C.BOLD}{len(files)}{C.RST} {tr('files')}")
    jobs = plan_jobs(files, tgt_ext, settings, root)
    if settings.dry_run:
        preview(jobs, tgt_ext, settings)
        return
    if not confirm(len(jobs), src_ext, tgt_ext, codec_info, settings):
        raise Abort
    run_batch(jobs, codec, codec_info, settings, threads)


def preview(jobs, tgt_ext, settings, interactive=True):
    if interactive:
        clear_screen()
    cprint(f"\n  {C.BOLD}{C.CYN}╒═ {tr('dry_run_title')}{C.RST}")
    cprint(f"  {tr('would_convert')} {len(jobs)} {tr('files')} {tr('to')} {tgt_ext}\n")
    for src, dst, _ in jobs[:400]:
        try:
            sz = format_size(src.stat().st_size)
        except OSError:
            sz = "?"
        try:
            rel = dst.relative_to(settings.output_dir) if settings.output_dir else dst
        except ValueError:
            rel = dst
        cprint(f"  {C.LG}[{sz:>8}]{C.RST} {src.name}  {C.LG}→{C.RST} {rel}")
    if len(jobs) > 400:
        cprint(f"  {C.LG}... +{len(jobs) - 400}{C.RST}")
    cprint(f"\n  {C.LG}{tr('confirm_warn_delete') if not settings.keep else tr('confirm_warn_keep')}{C.RST}")
    if interactive:
        press_enter()


def reuse_same_format(jobs, settings):
    """Downloaded files already in the target format: move, never re-encode.

    Without this a YouTube m4a converted to m4a was reported as SKIP and then
    deleted with the temp dir, so the user got no output at all.
    """
    rest = []
    moved = 0
    for src, dst, disp in jobs:
        if src.suffix.lower() == dst.suffix.lower() and same_format(src, dst, settings):
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
                moved += 1
                continue
            except OSError:
                pass
        rest.append((src, dst, disp))
    return rest, moved


def run_url(settings, tgt_ext, codec, codec_info, threads=None):
    urls = input_urls()
    if settings.dry_run:
        clear_screen()
        cprint(f"\n  {C.BOLD}{C.CYN}╒═ {tr('dry_run_title')}{C.RST}")
        cprint(f"  {tr('would_convert')} {len(urls)} {tr('files')} {tr('to')} {tgt_ext}\n")
        for kind, url in urls:
            cprint(f"  {C.LG}[{kind}]{C.RST} {url}")
        press_enter()
        return
    # Downloads live in a temp dir that is always removed: the "originals"
    # warning does not apply here.
    if not confirm(len(urls), "URL", tgt_ext, codec_info, settings, warn_delete=False):
        raise Abort

    temp = Path(tempfile.mkdtemp(prefix="hiyoconvert_yt_"))
    try:
        got = download_urls(urls, temp, threads)
        if not got:
            cprint(f"  {C.YLW}[!] {tr('no_files')}{C.RST}")
            return
        clear_screen()
        jobs = plan_download_jobs(got, tgt_ext, settings)
        # Temp files are deleted in finally, so keep=True is only about the
        # size report; never mutate the user's saved setting.
        batch_settings = Settings.from_dict(settings.to_dict())
        batch_settings.keep = True
        batch_settings.force = settings.force
        jobs, moved = reuse_same_format(jobs, batch_settings)
        if moved:
            cprint(f"  {C.LG}{moved} {tr('reused')}{C.RST}")
        if jobs:
            run_batch(jobs, codec, codec_info, batch_settings, threads)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def menu_loop(initial_root=None):
    global L
    cfg = Settings.load()
    settings = cfg or Settings()
    lang = load_saved_lang()
    root = Path.cwd()
    if initial_root:
        candidate = Path(initial_root).expanduser()
        if candidate.is_dir():
            root = candidate.resolve()
    src_ext = None
    src_type = "local"
    tgt_ext = ".mp3"

    clear_screen()
    show_banner()
    if lang:
        L = LANG[lang]
    else:
        lang = choose_language()
        L = LANG[lang]
        settings.save(lang)
    if not shutil.which("ffmpeg"):
        cprint(f"\n  {C.RED}[!] {tr('no_ffmpeg')} {ffmpeg_hint()}{C.RST}\n")
        press_enter()

    first = True
    while True:
        clear_screen()
        if not first:
            cprint(f"  {C.LG}{tr('back_to_menu')}{C.RST}")
            time.sleep(0.3)
            bounce_arrow(2)
        first = False
        fade_out()

        codec_info = CODECS[tgt_ext]
        codec = codec_info["codec"]
        while True:
            draw_menu(settings, root, src_type, src_ext, tgt_ext, codec_info)
            key = ask("  › ").strip().lower()
            if key in ("q", "\x03"):
                raise Abort
            if key == "":
                break
            # [Q] inside a submenu means "back to menu", not "quit the app".
            try:
                if key == "s":
                    src_type = "url" if src_type == "local" else "local"
                    clear_screen()
                elif key == "t":
                    item = pick_menu(TGT_FORMATS)
                    tgt_ext = item[1]
                    codec_info = CODECS[tgt_ext]
                    codec = codec_info["codec"]
                    clear_screen()
                elif key == "f" and src_type == "local":
                    src_ext = pick_menu(SRC_FORMATS)[1]
                    clear_screen()
                elif key == "d":
                    root = pick_directory()
                    clear_screen()
                elif key == "l":
                    lang = choose_language()
                    L = LANG[lang]
                    settings.save(lang)
                    clear_screen()
                else:
                    edit_setting(settings, key, codec_info)
            except Abort:
                clear_screen()
                continue

        settings.save(lang)
        clear_screen()
        try:
            if src_type == "url":
                run_url(settings, tgt_ext, codec, codec_info)
            else:
                run_local(settings, root, src_ext, tgt_ext, codec, codec_info)
        except Abort:
            clear_screen()
            continue
        press_enter()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="hiyo-convert",
        description="Batch audio converter. Run with no --to for the interactive menu.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("path", nargs="?", help="source directory, or a YouTube/Spotify URL")
    p.add_argument("--to", dest="to", help="target format: " + " ".join(CODECS.keys()))
    p.add_argument("--src", dest="src", help="only convert this source extension, e.g. .flac")
    p.add_argument("-q", "--quality", type=int, choices=range(1, 11), help="1-10, 10=best")
    p.add_argument("-o", "--out", help="output directory")
    p.add_argument("--sample-rate", type=int, choices=SAMPLE_RATES[1:], help="Hz")
    p.add_argument("--channels", type=int, choices=[1, 2], help="1=mono 2=stereo")
    p.add_argument("--normalize", action=argparse.BooleanOptionalAction, default=None,
                   help="EBU R128 loudnorm")
    p.add_argument("--strip-meta", action=argparse.BooleanOptionalAction, default=None,
                   help="drop all metadata")
    p.add_argument("--simplify", action=argparse.BooleanOptionalAction, default=None,
                   help="clean up filenames")
    p.add_argument("--strip-diacritics", action=argparse.BooleanOptionalAction, default=None,
                   help="remove Vietnamese tones")
    p.add_argument("--keep", action=argparse.BooleanOptionalAction, default=None,
                   help="keep originals (default)")
    p.add_argument("--delete-originals", action="store_true",
                   help="delete each original after a successful convert")
    p.add_argument("--force", action="store_true",
                   help="re-encode even when source and target formats match")
    p.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=None,
                   help="list what would happen")
    p.add_argument("-j", "--threads", type=int, help="parallel ffmpeg processes")
    p.add_argument("--lang", choices=["en", "vi"], help="UI language")
    p.add_argument("--config", action="store_true", help="print saved settings and exit")
    p.add_argument("--version", action="version", version=f"HiyoConvert {__version__}")
    return p


def _cli_exit(summary):
    """130 on Ctrl+C (shell convention), 1 on failures, 0 otherwise."""
    if summary["interrupted"]:
        return 130
    return 1 if summary["fail"] else 0


def run_cli(args):
    global L
    saved = Settings.load()
    lang = args.lang or load_saved_lang() or ("vi" if sys.platform != "win32" else "en")
    L = LANG[lang]
    if args.config:
        payload = (saved or Settings()).to_dict()
        payload["lang"] = lang
        print(json.dumps(payload, indent=2))
        return 0
    if not args.to:
        print("error: --to is required in CLI mode (or run with no arguments for the menu)",
              file=sys.stderr)
        return 2
    if not shutil.which("ffmpeg"):
        print(f"error: {tr('no_ffmpeg')} {ffmpeg_hint()}", file=sys.stderr)
        return 1
    if args.threads is not None and args.threads < 1:
        print("error: --threads must be >= 1", file=sys.stderr)
        return 2

    tgt_ext = args.to.lower()
    if not tgt_ext.startswith("."):
        tgt_ext = f".{tgt_ext}"
    if tgt_ext not in CODECS:
        print(f"error: unknown target {tgt_ext}. Choose from: {' '.join(CODECS.keys())}",
              file=sys.stderr)
        return 2
    codec_info = CODECS[tgt_ext]

    # CLI is stateless: it must not inherit conversion options saved by the
    # menu (a saved dry_run or channels=1 used to silently change every run).
    settings = Settings()
    for flag in ("quality", "normalize", "strip_meta", "simplify",
                 "strip_diacritics", "keep", "dry_run"):
        val = getattr(args, flag)
        if val is not None:
            setattr(settings, flag, val)
    if args.delete_originals:
        settings.keep = False
    if args.force:
        settings.force = True
    if args.out:
        settings.output_dir = Path(args.out).expanduser().resolve()
    if args.sample_rate:
        settings.sample_rate = args.sample_rate
    if args.channels:
        settings.channels = args.channels
    if settings.output_dir and not settings.dry_run:
        settings.output_dir.mkdir(parents=True, exist_ok=True)

    url_kind = classify_url(args.path) if args.path else None
    if url_kind:
        temp = Path(tempfile.mkdtemp(prefix="hiyoconvert_yt_"))
        try:
            got = download_urls([(url_kind, args.path)], temp, args.threads)
            if not got:
                return 1
            jobs = plan_download_jobs(got, tgt_ext, settings)
            batch_settings = Settings.from_dict(settings.to_dict())
            batch_settings.keep = True
            batch_settings.force = settings.force
            jobs, moved = reuse_same_format(jobs, batch_settings)
            if moved:
                cprint(f"  {C.LG}{moved} {tr('reused')}{C.RST}")
            if not jobs:
                return 0
            summary = run_batch(jobs, codec_info["codec"], codec_info,
                                batch_settings, args.threads)
            return _cli_exit(summary)
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    root = Path(args.path).expanduser().resolve() if args.path else Path.cwd()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 2
    src_ext = args.src.lower() if args.src else None
    if src_ext and not src_ext.startswith("."):
        src_ext = f".{src_ext}"
    if src_ext and src_ext not in ALL_AUDIO_EXTS:
        print(f"error: unknown source format {src_ext}. Choose from: "
              f"{' '.join(sorted(ALL_AUDIO_EXTS))}", file=sys.stderr)
        return 2

    cprint(f"  {tr('scanning')} {root}...", C.DIM)
    dirs = scan_dirs(root, src_ext)
    files = collect_files(dirs, src_ext, exclude=settings.output_dir)
    if not files:
        print(f"error: {tr('no_files')}", file=sys.stderr)
        return 1
    cprint(f"  {tr('found')} {len(files)} {tr('files')}")

    jobs = plan_jobs(files, tgt_ext, settings, root)
    if settings.dry_run:
        preview(jobs, tgt_ext, settings, interactive=False)
        return 0
    if settings.normalize and codec_info["codec"] in ("pcm_s16le", "alac", "flac"):
        print("note: --normalize on a lossless codec changes the audio, not just its level",
              file=sys.stderr)
    summary = run_batch(jobs, codec_info["codec"], codec_info, settings, args.threads)
    return _cli_exit(summary)


def main():
    args = build_parser().parse_args()
    if args.to or args.config:
        try:
            return run_cli(args)
        except KeyboardInterrupt:
            print()
            return 130
    if args.path and classify_url(args.path):
        print("error: a URL needs --to in CLI mode", file=sys.stderr)
        return 2
    try:
        menu_loop(initial_root=args.path)
    except Abort:
        clear_screen()
        cprint(f"\n  {C.LG}{tr('done')}{C.RST}\n")
    except KeyboardInterrupt:
        clear_screen()
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
