"""Talking to the phone through adb. Nothing here may be called on the UI thread
unless its docstring says so: adb can block for seconds when a cable is loose."""

import hashlib
import io
import logging
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
import zlib

from gi.repository import GLib

from .i18n import _

log = logging.getLogger(__name__)

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SERVER_VERSION = "5.0.1"
SERVER_LOCAL = os.path.join(DATA_DIR, f"scrcpy-server-{SERVER_VERSION}")
SERVER_REMOTE = f"/data/local/tmp/phonetabs-server-{SERVER_VERSION}.jar"
HELPER_LOCAL = os.path.join(DATA_DIR, "helper.jar")
# Named after its content: another version never passes for this one.
with open(HELPER_LOCAL, "rb") as _f:
    HELPER_REMOTE = f"/data/local/tmp/phonetabs-helper-{zlib.crc32(_f.read()):08x}.jar"


class AdbError(Exception):
    pass


_EXE = "adb.exe" if sys.platform == "win32" else "adb"
_OWN_ADB_DIR = os.path.join(GLib.get_user_data_dir(), "phonetabs", "platform-tools")
# On Windows every console program would flash a window of its own.
_NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def find_adb():
    """The command that runs adb, as a list; empty when there is none. The one from
    PATH comes first, so that the app and the user's terminal share one server."""
    if os.environ.get("PHONETABS_ADB"):
        return shlex.split(os.environ["PHONETABS_ADB"], posix=sys.platform != "win32")
    found = shutil.which("adb")
    if found:
        return [found]
    folders = [os.path.join(os.environ[name], "platform-tools")
               for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if os.environ.get(name)]
    folders += ["~/Android/Sdk/platform-tools", "~/android-sdk/platform-tools",
                "~/Library/Android/sdk/platform-tools", "~/AppData/Local/Android/Sdk/platform-tools",
                "/opt/homebrew/bin", "/usr/local/bin", _OWN_ADB_DIR]
    for folder in folders:
        path = os.path.join(os.path.expanduser(folder), _EXE)
        if os.access(path, os.X_OK) and os.path.isfile(path):
            return [path]
    return []


ADB = find_adb()


# --- getting adb from Google ------------------------------------------------

SDK_TERMS = "https://developer.android.com/studio/terms"
_DOWNLOAD = "https://dl.google.com/android/repository/platform-tools_r37.0.4-{}.zip"
_DOWNLOADS = {
    "linux": ("linux", "dc3b78d8707b2163a510bc6a4715315e7735df71282d5112544fceeb96ad9ec8"),
    "win32": ("win", "03970b47fa3fa4115287c1ed1a47226bbee4d7af467abf42b31ddcdbac02722a"),
    "darwin": ("darwin", "afc79bd65189cd57bbd55ee86cecbf5ceac7df986eb44c089fe20b2797112045"),
}
_WANTED_FILES = ("adb", "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "NOTICE.txt", "source.properties")


def can_download():
    """Google has no adb for Linux on ARM."""
    return sys.platform in _DOWNLOADS and not (
        sys.platform == "linux" and platform.machine() not in ("x86_64", "AMD64"))


def unpack_adb(data, sha256, folder):
    """Check the archive and keep only adb of it, in the folder."""
    if hashlib.sha256(data).hexdigest() != sha256:
        raise AdbError(_("The downloaded file is not the expected one, so it was not used"))
    temporary = f"{folder}.{os.getpid()}.tmp"
    shutil.rmtree(temporary, ignore_errors=True)
    os.makedirs(temporary)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in _WANTED_FILES:
            try:
                content = archive.read(f"platform-tools/{name}")
            except KeyError:
                continue  # belongs to another system
            path = os.path.join(temporary, name)
            with open(path, "wb") as f:
                f.write(content)
            if name.startswith("adb"):
                os.chmod(path, 0o755)
    shutil.rmtree(folder, ignore_errors=True)
    os.replace(temporary, folder)


def download_adb():
    """Fetch adb from Google. The version and its checksum are fixed here."""
    global ADB
    name, sha256 = _DOWNLOADS[sys.platform]
    try:
        with urllib.request.urlopen(_DOWNLOAD.format(name), timeout=30) as response:
            data = response.read()
        unpack_adb(data, sha256, _OWN_ADB_DIR)
    except (OSError, zipfile.BadZipFile) as e:
        raise AdbError(str(e)) from None
    ADB = find_adb()


# --- running it -------------------------------------------------------------

def run(args, serial=None, timeout=15, binary=False):
    """Run an adb command and return its output; raises AdbError on any failure."""
    if not ADB:
        raise AdbError(_("adb is not installed"))
    cmd = ADB + (["-s", serial] if serial else []) + list(args)
    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise AdbError(_("The phone did not answer in time")) from None
    except OSError as e:
        raise AdbError(str(e)) from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).decode(errors="replace").strip()
        raise AdbError(detail or f"adb: {done.returncode}")
    return done.stdout if binary else done.stdout.decode(errors="replace")


def popen(args, serial=None, stdin=subprocess.DEVNULL, **kwargs):
    return subprocess.Popen(ADB + (["-s", serial] if serial else []) + list(args), stdin=stdin,
                            **_NO_WINDOW, **kwargs)


def push_tools(serial):
    """Copy the two jars to the phone when it does not have them already."""
    pairs = ((SERVER_LOCAL, SERVER_REMOTE), (HELPER_LOCAL, HELPER_REMOTE))
    sizes = run(["shell", "stat -c '%n %s' " + " ".join(remote for _local, remote in pairs) + " 2>/dev/null; true"], serial)
    present = dict(line.rsplit(" ", 1) for line in sizes.splitlines() if " " in line)
    for local, remote in pairs:
        if present.get(remote) != str(os.path.getsize(local)):
            run(["push", local, remote], serial, timeout=30)


def in_thread(work, done=None):
    """Run work() in a thread, then done(result, error) on the UI thread."""

    def target():
        result = error = None
        try:
            result = work()
        except Exception as e:  # reported to the caller, never lost
            error = e
            if not isinstance(e, AdbError):
                log.exception("background task failed")
        if done:
            GLib.idle_add(lambda: done(result, error) and False)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


class DeviceTracker:
    """Reports the connected devices as they come and go, without polling.

    on_change receives a list of (serial, state) on the UI thread; state is what
    adb says: "device", "unauthorized", "offline"...
    """

    def __init__(self, on_change):
        self._on_change = on_change
        self._proc = None
        self._stopped = False
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._stopped = True
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def _loop(self):
        while not self._stopped:
            try:
                run(["start-server"], timeout=20)
                self._proc = popen(["track-devices"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._read(self._proc.stdout)
                self._proc.wait()
            except (AdbError, OSError) as e:
                log.warning("device tracking: %s", e)
            if not self._stopped:
                self._report([])
                time.sleep(2)

    def _read(self, stream):
        while not self._stopped:
            head = stream.read(4)
            if len(head) < 4:
                return
            body = stream.read(int(head, 16)).decode(errors="replace")
            self._report([tuple(line.split("\t")[:2]) for line in body.splitlines() if "\t" in line])

    def _report(self, devices):
        if not self._stopped:
            GLib.idle_add(lambda: self._on_change(devices) and False)


# --- without a cable --------------------------------------------------------

def _wireless(args, timeout=20):
    """adb reports the failures of these commands with a success code."""
    answer = run(args, timeout=timeout).strip()
    if not answer.lower().startswith(("connected to", "already connected", "successfully paired")):
        raise AdbError(answer or _("The phone did not answer in time"))
    return answer


def is_wireless(serial):
    return ":" in serial or "_adb-tls" in serial


def connect(address):
    return _wireless(["connect", address])


def pair(address, code):
    return _wireless(["pair", address, code], timeout=40)


def switch_to_wireless(serial):
    """Make a phone that is on a cable reachable through Wi-Fi; returns its address."""
    addresses = run(["shell", "ip -f inet addr"], serial)
    found = [line.split()[1] for line in addresses.splitlines() if re.match(r"\s*inet .* wlan\d+$", line)]
    if not found:
        raise AdbError(_("The phone is not connected to a Wi-Fi network"))
    address = found[0].partition("/")[0] + ":5555"
    run(["tcpip", "5555"], serial)
    for attempt in range(5):  # adb on the phone starts again
        time.sleep(1)
        try:
            connect(address)
            return address
        except AdbError:
            if attempt == 4:
                raise


# --- files ------------------------------------------------------------------

_DOWNLOAD_DIR = "/sdcard/Download"


def install(serial, path):
    run(["install", "-r", path], serial, timeout=600)


def free_name(name, taken):
    """The name, or "name (1)" and so on: nothing on the phone is overwritten."""
    stem, extension = os.path.splitext(name)
    number, result = 0, name
    while result.casefold() in taken:
        number += 1
        result = f"{stem} ({number}){extension}"
    return result


def send_file(serial, path):
    """Copy a file or a folder to the downloads of the phone; returns its name there."""
    listing = run(["shell", f"ls -a {_DOWNLOAD_DIR}"], serial)
    name = free_name(os.path.basename(os.path.normpath(path)), {n.strip().casefold() for n in listing.splitlines()})
    run(["push", path, f"{_DOWNLOAD_DIR}/{name}"], serial, timeout=3600)
    return name
