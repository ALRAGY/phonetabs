#!/usr/bin/env python3
"""Builds the folder with PhoneTabs for Windows, on any system that has tar with zstd.

    python3 packaging/windows/bundle.py OUTPUT [CACHE]

Python, GTK and GStreamer come from the packages of MSYS2 (ucrt64). Only the
packages that hold a needed file are fetched, and only what the program uses is
kept: starting from ROOTS, the libraries that each library asks for are followed.
"""

import fnmatch
import glob
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request

MIRROR = "https://mirror.msys2.org/mingw/ucrt64/"
PREFIX = "mingw-w64-ucrt-x86_64-"
HERE = os.path.dirname(os.path.abspath(__file__))
REPOSITORY = os.path.dirname(os.path.dirname(HERE))

# package -> the files to take from it (paths below ucrt64/)
ROOTS = {
    "python": ["bin/python.exe", "bin/pythonw.exe", "lib/python3.*"],
    "python-gobject": ["lib/python3.*"],
    "python-cairo": ["lib/python3.*/site-packages/cairo/*"],  # for the test with the pretended phone
    "gtk4": ["lib/girepository-1.0/*", "share/glib-2.0/schemas/*", "share/locale/ar/*"],
    "libadwaita": ["lib/girepository-1.0/*", "share/locale/ar/*", "bin/libadwaita-1-0.dll"],
    "gobject-introspection-runtime": ["lib/girepository-1.0/*"],
    "glib2": ["lib/girepository-1.0/*", "bin/gdbus.exe", "bin/gspawn-win64-helper*.exe", "share/glib-2.0/schemas/*"],
    "gdk-pixbuf2": ["lib/girepository-1.0/*"],
    "graphene": ["lib/girepository-1.0/*"],
    "harfbuzz": ["lib/girepository-1.0/*"],
    "pango": ["lib/girepository-1.0/*"],
    "gstreamer": ["lib/girepository-1.0/Gst*-1.0.typelib", "lib/gstreamer-1.0/libgstcoreelements.dll"],
    "gst-plugins-base": ["lib/girepository-1.0/GstVideo-1.0.typelib"] + [f"lib/gstreamer-1.0/libgst{name}.dll" for name in (
        "app", "opus", "videoconvertscale", "audioconvert", "audioresample", "typefindfunctions")],
    "gst-plugins-good": ["lib/gstreamer-1.0/libgstautodetect.dll", "lib/gstreamer-1.0/libgstdirectsound.dll"],
    "gst-plugins-bad": [f"lib/gstreamer-1.0/libgst{name}.dll" for name in (
        "videoparsersbad", "openh264", "d3d11", "wasapi2", "wasapi")],
    "adwaita-icon-theme": ["share/icons/Adwaita/index.theme", "share/icons/Adwaita/symbolic/*",
                           "share/icons/Adwaita/scalable/*"],
    "hicolor-icon-theme": ["share/icons/hicolor/index.theme"],
}
DROP = ["*/__pycache__/*", "lib/python3.*/test/*", "lib/python3.*/idlelib/*", "lib/python3.*/tkinter/*",
        "lib/python3.*/ensurepip/*", "lib/python3.*/turtledemo/*", "lib/python3.*/lib2to3/*", "lib/python3.*/config-*",
        "lib/python3.*/pydoc_data/*", "lib/python3.*/site-packages/pip*", "*/_tkinter*", "*/_sqlite3*", "*/_test*",
        "*/_curses*", "*/readline*", "*/_dbm*", "*/_gdbm*", "*.a", "*.pc", "*/cursors/*"]
# Stand-ins for libraries of Windows itself, which must come from there.
NOT_FROM = {"dxvk", "mesa", "vkd3d", "vkd3d-proton", "wined3d"}
TYPELIBS = ("Adw", "GLib", "GLibWin32", "GObject", "GModule", "Gio", "GioWin32", "Gtk", "Gdk", "GdkWin32", "Gsk", "Graphene",
            "Pango", "PangoCairo", "PangoFc", "PangoFT2", "PangoOT", "GdkPixbuf", "HarfBuzz", "cairo", "freetype2", "Gst", "GstBase",
            "GstVideo", "win32", "xlib", "fontconfig", "libxml2")


def fetch(name, cache, sha256=None):
    path = os.path.join(cache, name)
    if not os.path.exists(path):
        print("fetching", name, flush=True)
        partial = path + ".part"
        for attempt in range(8):  # goes on where a broken connection stopped
            have = os.path.getsize(partial) if os.path.exists(partial) else 0
            request = urllib.request.Request(MIRROR + name.replace("~", "%7E"), headers={"Range": f"bytes={have}-"} if have else {})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    if response.status != 206:
                        have = 0
                    whole = have + int(response.headers["Content-Length"])
                    with open(partial, "ab" if have else "wb") as f:
                        shutil.copyfileobj(response, f)
                if os.path.getsize(partial) == whole:
                    break
            except OSError as e:
                print(f"  {e}; trying again", flush=True)
                time.sleep(2)
        else:
            raise SystemExit(f"{name} could not be fetched")
        os.replace(partial, path)
    if sha256:
        with open(path, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != sha256:
                os.unlink(path)
                raise SystemExit(f"{name}: wrong checksum; it was deleted, try again")
    return path


class Packages:
    def __init__(self, cache):
        self._cache = cache
        self.used = {}
        index = os.path.join(cache, "index")
        shutil.rmtree(index, ignore_errors=True)
        os.makedirs(index)
        subprocess.run(["tar", "-xf", fetch("ucrt64.files", cache), "-C", index], check=True)
        self._facts, self.owner = {}, {}
        for entry in os.listdir(index):
            with open(os.path.join(index, entry, "desc"), encoding="utf-8") as f:
                facts = dict(re.findall(r"%(\w+)%\n(.*?)(?:\n\n|\Z)", f.read(), re.S))
            name = facts["NAME"].removeprefix(PREFIX)
            self._facts[name] = facts
            with open(os.path.join(index, entry, "files"), encoding="utf-8") as f:
                facts["FILES"] = [line.removeprefix("ucrt64/") for line in f.read().splitlines()[1:]
                                  if line and not line.endswith("/")]
            for file in facts["FILES"]:
                if name not in NOT_FROM and re.fullmatch(r"bin/[^/]+\.dll", file):
                    self.owner.setdefault(file[4:].lower(), (name, file))

    def folder(self, name):
        """The unpacked package."""
        facts = self._facts[name]
        archive = fetch(facts["FILENAME"], self._cache, facts["SHA256SUM"])
        folder = os.path.join(self._cache, "unpacked", facts["FILENAME"])
        if not os.path.isdir(folder):
            os.makedirs(folder + ".tmp")
            subprocess.run(["tar", "--zstd", "-xf", archive, "-C", folder + ".tmp"], check=True)
            os.replace(folder + ".tmp", folder)
        self.used[name] = facts
        return os.path.join(folder, "ucrt64")

    def files(self, name):
        return self._facts[name]["FILES"]


def imported_libraries(path):
    """The names of the DLLs that a program or library asks for, delayed ones too."""
    with open(path, "rb") as f:
        data = f.read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
        return []
    sections, header = struct.unpack_from("<H12xH", data, pe + 6)
    optional = pe + 24
    directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
    table = [struct.unpack_from("<8xIIII", data, optional + header + 40 * i) for i in range(sections)]

    def offset(address):
        for size, start, raw_size, raw in table:
            if start <= address < start + max(size, raw_size):
                return address - start + raw
        return None

    names = []
    for directory, step, field in ((1, 20, 12), (13, 32, 4)):
        position = offset(struct.unpack_from("<I", data, directories + 8 * directory)[0])
        while position:
            name = struct.unpack_from("<I", data, position + field)[0]
            if not name:
                break
            start = offset(name)
            names.append(data[start:data.index(b"\0", start)].decode())
            position += step
    return names


def main(output, cache):
    if os.path.exists(output):
        raise SystemExit(f"{output} exists already")
    os.makedirs(cache, exist_ok=True)
    packages = Packages(cache)
    waiting = []

    def take(name, file):
        target = os.path.join(output, *file.split("/"))
        if os.path.exists(target):
            return
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(packages.folder(name), *file.split("/")), target)
        if file.lower().endswith((".dll", ".exe", ".pyd")):
            waiting.append(target)

    for name, patterns in ROOTS.items():
        for file in packages.files(name):
            wanted = any(fnmatch.fnmatch(file, pattern) or fnmatch.fnmatch(file, pattern + "/*") for pattern in patterns)
            if file.endswith(".typelib") and os.path.basename(file).split("-")[0] not in TYPELIBS:
                wanted = False
            if wanted and not any(fnmatch.fnmatch(file, pattern) for pattern in DROP):
                take(name, file)
    outside = set()
    # Typelibs name libraries that no other library asks for.
    typelibs = os.path.join(output, "lib", "girepository-1.0")
    for file in os.listdir(typelibs):
        with open(os.path.join(typelibs, file), "rb") as f:
            for library in re.findall(rb"[\w.+\-]+\.dll", f.read()):
                if library.decode().lower() in packages.owner:
                    take(*packages.owner[library.decode().lower()])
    while waiting:
        for library in imported_libraries(waiting.pop()):
            if library.lower() in packages.owner:
                take(*packages.owner[library.lower()])
            else:
                outside.add(library.lower())
    print("from Windows itself:", ", ".join(sorted(name for name in outside if not name.startswith("api-ms-"))))

    compiler = shutil.which("glib-compile-schemas") or next(
        iter(glob.glob("/usr/lib/*/glib-2.0/glib-compile-schemas")), "glib-compile-schemas")  # Debian hides it
    subprocess.run([compiler, os.path.join(output, "share", "glib-2.0", "schemas")], check=True)
    shutil.copytree(os.path.join(REPOSITORY, "phonetabs"), os.path.join(output, "app", "phonetabs"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(HERE, "start.py"), os.path.join(output, "app"))
    for file in ("LICENSE", "NOTICE", "THIRD_PARTY.md", "README.md"):
        shutil.copy(os.path.join(REPOSITORY, file), output)
    licenses = os.path.join(output, "licenses")
    for name, facts in sorted(packages.used.items()):
        for file in packages.files(name):
            if file.startswith("share/licenses/"):
                target = os.path.join(licenses, *file.split("/")[2:])
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(os.path.join(packages.folder(name), *file.split("/")), target)
    with open(os.path.join(licenses, "PACKAGES.txt"), "w", encoding="utf-8") as f:
        f.write("Parts of these MSYS2 packages are in this folder. Their source: https://packages.msys2.org\n\n")
        for name, facts in sorted(packages.used.items()):
            f.write(f"{name} {facts['VERSION']}  ({', '.join(facts.get('LICENSE', '?').splitlines())})  {facts.get('URL', '')}\n")
    size = sum(os.path.getsize(os.path.join(folder, file)) for folder, _dirs, files in os.walk(output) for file in files)
    print(f"{output}: {size / 1e6:.0f} MB from {len(packages.used)} packages")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else os.path.join(HERE, "cache"))
