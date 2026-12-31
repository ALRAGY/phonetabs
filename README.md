<p align="center"><img src="phonetabs/data/icons/hicolor/scalable/apps/io.github.alragy.PhoneTabs.svg" width="112" alt=""></p>
<h1 align="center">PhoneTabs</h1>
<p align="center">The apps of your Android phone, in tabs on your computer.<br><a href="README.ar.md">العربية</a></p>

![All apps of the phone, with search and categories](docs/library.png)

PhoneTabs opens each Android app in a tab or window of its own, at the size of the window, while the phone stays free
for something else. Nothing is installed on the phone, and it does not need root.

| An app in a tab | Quick settings and notifications |
| --- | --- |
| ![An app in a tab](docs/app.png) | ![The side panel](docs/panel.png) |

## What it does

- **Apps in tabs.** Search, categories, pinned apps, your own names. Drag a tab out to get a window.
- **Made for the desktop.** Apps follow the size of the window. Mouse, touchpad, keyboard, clipboard and sound work,
  and so does typing in any language, even while the phone is locked.
- **Phone panel (F9).** Read, open and remove notifications; switch Wi-Fi, Bluetooth, the flashlight, the ringer and more.
- **Calls.** See who is calling; answer or decline. You talk through the phone or its headset.
- **Files.** Drop files on the window to send them to the phone. Drop an APK to install it, after a question.
- **With or without a cable.** USB, or Wi-Fi with a pairing code.
- **English and Arabic**, light and dark.

## What you need

- A phone with **Android 10 or newer** (Android 11 for sound).
- Linux with GTK 4.14 and libadwaita 1.5 or newer (Ubuntu 24.04, Fedora 40, Debian 13…), or Windows 10/11 (64-bit).

| System | State |
| --- | --- |
| Linux | Tested on Fedora 44 and Ubuntu 24.04 |
| Windows | Beta; please [report](https://github.com/ALRAGY/phonetabs/issues) what does not work |
| macOS | Experimental: runs from source with Homebrew |

## Install

**Linux, any distribution:** download `PhoneTabs.flatpak` from the
[releases](https://github.com/ALRAGY/phonetabs/releases) and run

```sh
flatpak install --user PhoneTabs.flatpak
```

**Ubuntu 24.04, Debian 13 or newer:** download the `.deb` and run `sudo apt install ./phonetabs_*_all.deb`.

**Windows:** download `PhoneTabs-Setup.exe`, or the `.zip` that needs no installation. The files are not signed, so
Windows may show a warning the first time.

**From source:**

```sh
# Fedora
sudo dnf install python3-gobject gtk4 libadwaita android-tools \
  gstreamer1-plugins-{base,good,bad-free} gstreamer1-plugin-{gtk4,openh264}
# Ubuntu, Debian
sudo apt install python3-gi gir1.2-adw-1 gir1.2-gst-plugins-base-1.0 adb \
  gstreamer1.0-plugins-{base,good,bad} gstreamer1.0-libav librsvg2-common
# macOS
brew install python pygobject3 gtk4 libadwaita gstreamer android-platform-tools adwaita-icon-theme

git clone https://github.com/ALRAGY/phonetabs && cd phonetabs
python3 -m phonetabs              # run it here
sudo make install                 # or install it (PREFIX=/usr/local)
```

## First start

1. On the phone, open **Settings › About phone** and tap **Build number** seven times.
2. In **Settings › Developer options**, turn on **USB debugging**.
3. Connect the cable, unlock the phone and tap **Allow**.

On some phones (Xiaomi, for example) also turn on **USB debugging (Security settings)**, or touches do not arrive.

For a connection without a cable, open **Phones** in the top corner.

## Good to know

- Apps that forbid screenshots stay black: many banking apps, and single screens such as the contact info in WhatsApp.
  Android enforces this; PhoneTabs says so and offers the way back.
- An app runs in one place at a time: opening it on the phone itself takes it away from the computer.
- A phone sends the sound of all its apps together, so it cannot be separated by tab.
- Your phone's maker may have changed something that PhoneTabs relies on. If a feature is missing, please report it
  with the model and the output of `phonetabs --debug`.

## Shortcuts

| Key | |
| --- | --- |
| `Esc` or right click | Back |
| `Ctrl`+`T` | List of apps |
| `Ctrl`+`W` | Close the tab |
| `F9` | Phone panel |
| `F11` | Full screen |
| `Ctrl`+`Shift`+`S` | Save a picture of the app |
| `Ctrl`+click and drag | Pinch with two fingers |

Your own search words and categories go into `~/.config/phonetabs/keywords.json`, in the form of
[this file](phonetabs/data/keywords.json).

`phonetabs --launch PACKAGE` opens one app at once, and `phonetabs --rofi` lists them in Rofi.

## Privacy

PhoneTabs has no server, account, advertising or statistics. Everything stays between your computer and your phone.
The only connection to the internet is the download of adb from Google, when you ask for it. The names and icons of your
apps are kept in the cache folder of your computer; notifications are never stored.

USB debugging gives a computer wide access to a phone. Allow only computers you trust, and turn it off when you do not
need it.

## Help out

See [CONTRIBUTING.md](CONTRIBUTING.md). Everything can be tested without a phone.

## Thanks

PhoneTabs stands on [scrcpy](https://github.com/Genymobile/scrcpy), whose server sends the picture and sound of the
phone. Licence: [Apache 2.0](LICENSE); see also [THIRD_PARTY.md](THIRD_PARTY.md).
