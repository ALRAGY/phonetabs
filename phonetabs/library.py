"""The phone's apps, their icons, and the user's own settings."""

import base64
import dataclasses
import functools
import json
import logging
import os
import re
import subprocess
import unicodedata

from gi.repository import GLib

from . import adb
from .i18n import LANGUAGE, USER_LANGUAGE, _

log = logging.getLogger(__name__)

CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "phonetabs")
CACHE_DIR = os.path.join(GLib.get_user_cache_dir(), "phonetabs")
ICON_DIR = os.path.join(CACHE_DIR, "launcher")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
NAMES_FILE = os.path.join(CONFIG_DIR, "apps.map")
KEYWORDS_FILE = os.path.join(CONFIG_DIR, "keywords.json")
LIBRARY_FILE = os.path.join(CACHE_DIR, "library.json")
ICON_SIZE = 192

CATEGORIES = [
    ("all", _("All")),
    ("chat", _("Social")),
    ("media", _("Media")),
    ("browser", _("Internet")),
    ("ai", _("AI and code")),
    ("games", _("Games")),
    ("tools", _("Tools")),
]
# ApplicationInfo.CATEGORY_*, used for apps that keywords.json does not know.
_ANDROID_CATEGORIES = {0: "games", 1: "media", 2: "media", 3: "media", 4: "chat", 5: "browser"}

# Invisible direction marks that some apps leave in their names.
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*")
_ARABIC = re.compile("[\u0621-\u064a]")
_MARKS = re.compile("[\u0640\u064b-\u065f\u0670]")
_LETTERS = str.maketrans("أإآٱىةؤئ", "اااايهوي")


def normalize(text):
    """Fold case, accents and the Arabic spelling variants people skip when typing."""
    text = _MARKS.sub("", text).translate(_LETTERS)
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def write_json(path, value):
    """Replace the file in one step, so that a crash cannot leave half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(temporary, path)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        log.warning("ignoring %s: %s", path, e)
        return default
    return value if isinstance(value, type(default)) else default


class Settings:
    DEFAULTS = {
        "language": "",           # of this program; empty: that of the desktop
        "local_names": True,
        "phone": "",              # the one chosen when several are connected
        "address": "",            # of a phone used without a cable
        "content_size": 180,      # dots per inch of the apps' displays
        "bit_rate": 8_000_000,
        "phone_shape": False,
        "sound": True,
        "clipboard": True,
        "notifications": True,
        "calls": True,
        "pinned": [],
        "window": [1180, 780],
    }

    def __init__(self, path=SETTINGS_FILE):
        self._path = path
        stored = read_json(path, {})
        self._values = {
            key: stored[key] if type(stored.get(key)) is type(default) else default
            for key, default in self.DEFAULTS.items()
        }

    def __getitem__(self, key):
        return self._values[key]

    def __setitem__(self, key, value):
        if self._values[key] == value:
            return
        self._values[key] = value
        try:
            write_json(self._path, self._values)
        except OSError as e:
            log.error("cannot save the settings: %s", e)


@dataclasses.dataclass
class App:
    package: str
    name: str
    category: str
    updated: int
    search: str

    @property
    def icon_path(self):
        return os.path.join(ICON_DIR, f"{self.package}-{self.updated}.png")


def _custom_names():
    names = {}
    try:
        with open(NAMES_FILE, encoding="utf-8") as f:
            for line in f:
                package, sep, name = line.strip().partition("=")
                if sep and not package.startswith("#") and name.strip():
                    names[package.strip()] = name.strip()
    except FileNotFoundError:
        pass
    except (OSError, UnicodeDecodeError) as e:
        log.warning("ignoring %s: %s", NAMES_FILE, e)
    return names


# Not utf8_collate_key: on Windows and macOS its result is no text, which PyGObject refuses.
_collate = functools.cmp_to_key(GLib.utf8_collate)


def sort_key(app):
    """Alphabetical; in an Arabic interface the Arabic names come first."""
    return LANGUAGE == "ar" and not _ARABIC.match(app.name), _collate(app.name.casefold())


def _build(records, local_names):
    known = read_json(os.path.join(adb.DATA_DIR, "keywords.json"), {})
    # In the same form, by the user, whose categories may also have new names.
    known.update((package, entry) for package, entry in read_json(KEYWORDS_FILE, {}).items() if isinstance(entry, dict))
    custom = _custom_names()
    apps = []
    for r in records:
        package = r.get("pkg", "")
        if not _PACKAGE.fullmatch(package):
            continue  # it ends up in shell commands
        entry = known.get(package, {})
        label = r.get("label") or package
        translated = r.get("label_local", "")
        if LANGUAGE == "ar" and not _ARABIC.search(translated):
            translated = entry.get("name", "")  # many apps have no Arabic name of their own
        name = custom.get(package) or (local_names and translated) or label
        name = " ".join(_INVISIBLE.sub("", name).split()) or package
        words = [name, label, translated, r.get("label_en", ""), package, entry.get("words", "")]
        apps.append(App(
            package=package, name=name, updated=r.get("updated", 0),
            category=entry.get("category") or _ANDROID_CATEGORIES.get(r.get("category"), "tools"),
            search=normalize(" ".join(words))))
    apps.sort(key=sort_key)
    return apps


def _helper(arguments):
    return ["exec-out", f"CLASSPATH={adb.HELPER_REMOTE} app_process / phonetabs.Helper {arguments} 2>/dev/null"]


def cached_apps(serial, local_names):
    """The apps as last seen on this phone; quick enough for the UI thread."""
    return _build(read_json(LIBRARY_FILE, {}).get(serial, []), local_names)


def fetch_apps(serial, local_names):
    """Ask the phone for its launchable apps."""
    adb.push_tools(serial)
    output = adb.run(_helper(f"list {USER_LANGUAGE}"), serial, timeout=30)
    records = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    if not records:
        raise adb.AdbError(_("The phone returned no list of apps"))
    library = read_json(LIBRARY_FILE, {})
    if library.get(serial) != records:
        library[serial] = records
        write_json(LIBRARY_FILE, library)
    return _build(records, local_names)


def fetch_icons(serial, apps, on_icon):
    """Save the icons that are missing or outdated; on_icon(app) after each one."""
    os.makedirs(ICON_DIR, exist_ok=True)
    missing = {app.package: app for app in apps if not os.path.exists(app.icon_path)}
    if not missing:
        return
    outdated = {}
    for name in os.listdir(ICON_DIR):
        package = name.rpartition("-")[0]
        if package in missing:
            outdated.setdefault(package, []).append(name)
    proc = adb.popen(_helper(f"icons {ICON_SIZE} " + " ".join(missing)), serial,
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    with proc:
        for line in proc.stdout:
            try:
                record = json.loads(line)
                app = missing[record["pkg"]]
                png = base64.b64decode(record["png"])
            except (ValueError, KeyError):
                continue  # this app keeps the generic icon
            temporary = app.icon_path + ".tmp"
            with open(temporary, "wb") as f:
                f.write(png)
            os.replace(temporary, app.icon_path)
            for name in outdated.get(app.package, ()):
                os.unlink(os.path.join(ICON_DIR, name))
            on_icon(app)


def save_custom_name(package, name):
    """Set the user's own name for an app, or remove it when name is empty.
    The rest of the file, which people also edit by hand, stays as it is."""
    name = " ".join(name.split())
    try:
        with open(NAMES_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    lines = [line for line in lines if line.partition("=")[0].strip() != package]
    if name:
        lines.append(f"{package}={name}")
    os.makedirs(CONFIG_DIR, exist_ok=True)
    temporary = NAMES_FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(temporary, NAMES_FILE)
