# Working on PhoneTabs

No phone is needed: `tests/fake_phone.py` pretends to be adb with a phone behind it.

```sh
python3 -m phonetabs --debug      # run from here
make check                        # quick tests
make smoke                        # the whole program against the pretended phone
xvfb-run -a dbus-run-session -- python3 tests/smoke.py          # the same without a screen
PHONETABS_TEST_WITHOUT="gtk4paintablesink avdec_h264" make smoke   # as on systems without these
python3 tests/smoke.py --screenshots docs                       # new pictures for the README
```

The tests need `pycairo` and one of the encoders `x264enc` or `openh264enc`.

## Where things are

| File | |
| --- | --- |
| `app.py`, `window.py`, `panel.py`, `quick.py`, `phones.py` | The interface |
| `session.py` | The client for the scrcpy server; typing |
| `media.py`, `screen.py` | Decoding and showing the picture; mouse and keys |
| `controls.py`, `phone_events.py` | Quick settings; notifications and calls |
| `adb.py` | Everything that runs adb |
| `helper/` | Java that runs on the phone through `app_process`; `make helper` builds it (needs a JDK and the Android SDK) |

Three things that look odd and must stay:

* The options of the scrcpy server travel in a variable, not on the command line. See `Stream.java`.
* GLib callbacks must not return an empty tuple; PyGObject crashes on it.
* Closed tabs are taken apart by hand (`discard()`), or they stay in memory.

## Translations

Copy `po/phonetabs.pot` to `po/LANGUAGE.po`, translate it, add the language to `AVAILABLE` in `phonetabs/i18n.py` and run
`make`. After changing texts in the code, run `make translations`.

## A release

1. Change `VERSION` in `phonetabs/__init__.py`, `CHANGELOG.md` and the `<releases>` of the metainfo file.
2. Push a tag such as `v1.0.1`. GitHub tests everything, builds the packages and prepares a draft release.
