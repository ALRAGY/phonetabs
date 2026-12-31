"""What PhoneTabs.exe runs. Everything is looked up beside this file."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ.update(
    GI_TYPELIB_PATH=os.path.join(ROOT, "lib", "girepository-1.0"),
    GSETTINGS_SCHEMA_DIR=os.path.join(ROOT, "share", "glib-2.0", "schemas"),
    GST_PLUGIN_SYSTEM_PATH=os.path.join(ROOT, "lib", "gstreamer-1.0"), GST_PLUGIN_PATH="",
    GST_REGISTRY_FORK="no",
    XDG_DATA_DIRS=os.path.join(ROOT, "share"))
os.environ["PATH"] = os.path.join(ROOT, "bin") + os.pathsep + os.environ.get("PATH", "")
if sys.stderr is None:  # pythonw has no console
    folder = os.path.join(os.environ.get("LOCALAPPDATA", ROOT), "phonetabs")
    os.makedirs(folder, exist_ok=True)
    sys.stdout = sys.stderr = open(os.path.join(folder, "log.txt"), "w", encoding="utf-8", buffering=1)
sys.path.insert(0, HERE)

if __name__ == "__main__":
    from phonetabs.app import main
    sys.exit(main())
