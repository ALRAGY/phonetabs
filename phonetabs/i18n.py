"""The language of the interface.

It is fixed when the program starts: the user's choice in the preferences, or
else the language of the desktop. Import this before Gtk, whose own texts follow
the same choice.
"""

import gettext
import json
import os

from gi.repository import GLib

LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")
AVAILABLE = {"en": "English", "ar": "العربية"}
_RIGHT_TO_LEFT = {"ar"}


def _chosen():
    try:
        path = os.path.join(GLib.get_user_config_dir(), "phonetabs", "settings.json")
        with open(path, encoding="utf-8") as f:
            language = json.load(f).get("language")
    except (OSError, ValueError, AttributeError):
        return ""
    return language if language in AVAILABLE else ""


def _wanted():
    """Language codes such as "ar_YE", the preferred one first."""
    chosen = _chosen()
    if chosen:
        os.environ["LANGUAGE"] = chosen
        return [chosen]
    names = [name.partition(".")[0].partition("@")[0] for name in GLib.get_language_names()]
    return [name for name in names if name not in ("C", "POSIX", "")] or ["en"]


WANTED = _wanted()
# For the names of the apps, which exist in more languages than this program.
USER_LANGUAGE = WANTED[0].replace("_", "-")
LANGUAGE = next((code for code in (name.partition("_")[0] for name in WANTED) if code in AVAILABLE), "en")
RIGHT_TO_LEFT = LANGUAGE in _RIGHT_TO_LEFT

_translation = gettext.translation("phonetabs", LOCALE_DIR, languages=[LANGUAGE], fallback=True)
_ = _translation.gettext
