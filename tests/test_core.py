"""Run with: python3 -m unittest discover -s tests   (no phone needed)"""
import dataclasses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from phonetabs import app  # noqa: E402,F401  (chooses the versions of Gtk and the rest)
from phonetabs import controls, library, phone_events, session  # noqa: E402

DUMP = """  Notification List:
    NotificationRecord(0x01: pkg=com.whatsapp user=UserHandle{0} id=1 tag=x importance=4 key=0|com.whatsapp|1|x|10: Notification(channel=c flags=0x10 category=msg vis=PRIVATE))
      extras={
          android.title=String (سارة (العمل))
          android.reduced.images=Boolean (true)
          android.text=String (السطر الأول (مهم)
السطر الثاني)
          android.progress=Integer (0)
      }
      when=0
      mUpdateTimeMs=1700000000000
    NotificationRecord(0x02: pkg=com.music user=UserHandle{0} id=2 tag=null importance=4 key=0|com.music|2|null|11: Notification(channel=c flags=0x62 vis=PUBLIC))
      extras={
          android.title=String (أغنية)
      }
    NotificationRecord(0x03: pkg=com.new user=UserHandle{0} id=3 tag=null importance=3 key=0|com.new|3|null|12: Notification(channel=c flags=ONGOING_EVENT|NO_CLEAR))
      extras={
          android.title=String (جارٍ)
      }
    NotificationRecord(0x04: pkg=com.quiet user=UserHandle{0} id=4 tag=null importance=2 key=0|com.quiet|4|null|13: Notification(channel=c flags=0x10))
      extras={
          android.title=String (صامت)
          android.text=SpannableString (نص)
      }
"""


class Notifications(unittest.TestCase):
    def setUp(self):
        self.items = {n.package: n for n in phone_events.parse_notifications(DUMP).values()}

    def test_text_with_brackets_and_lines(self):
        item = self.items["com.whatsapp"]
        self.assertEqual(item.title, "سارة (العمل)")
        self.assertEqual(item.text, "السطر الأول (مهم)\nالسطر الثاني")
        self.assertEqual((item.category, item.quiet), ("msg", False))

    def test_ongoing_and_silent_are_hidden(self):
        for package in ("com.music", "com.new", "com.quiet"):
            self.assertTrue(self.items[package].quiet, package)
        self.assertEqual(self.items["com.quiet"].text, "نص")
        self.assertFalse(self.items["com.quiet"].ongoing)

    def test_time_does_not_make_it_new(self):
        old = self.items["com.whatsapp"]
        self.assertEqual(old.time, 1700000000000)
        self.assertEqual(old, dataclasses.replace(old, time=5))

    def test_call_on_second_sim(self):
        dump = "mCallState=0\nmCallIncomingNumber=\nmCallState=1\nmCallIncomingNumber=777000111\n"
        self.assertEqual(phone_events.parse_call(dump), (phone_events.RINGING, "777000111"))
        self.assertEqual(phone_events.parse_call("mCallState=0\nmCallState=2"), (phone_events.ACTIVE, ""))
        self.assertEqual(phone_events.parse_call(""), (phone_events.IDLE, ""))


class QuickSettings(unittest.TestCase):
    def test_state(self):
        state = controls.parse_state("""wifi=1
bluetooth=0
data=null
airplane=0
dnd=2
brightness=90
ringer=1
location=false
dark=Night mode: yes
volume=[V] volume is 5 in range [0..15]
  status: 2
  level: 21
""")
        self.assertEqual(state, {
            "wifi": True, "bluetooth": False, "airplane": False, "dnd": True, "brightness": 90, "ringer": 1,
            "location": False, "dark": True, "volume": 5, "volume_max": 15, "battery": 21, "charging": True})
        self.assertEqual(controls.parse_state(""), {})


class Search(unittest.TestCase):
    def test_spelling_variants(self):
        self.assertEqual(library.normalize("الإعدادات"), library.normalize("الاعدادات"))
        self.assertEqual(library.normalize("مكتبةٌ"), library.normalize("مكتبه"))
        self.assertEqual(library.normalize("Café"), "cafe")


class Files(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "settings.json")

    def test_settings_survive_damage_and_wrong_types(self):
        for content in ("{broken", "[]", '{"bit_rate": "x", "sound": 1, "pinned": ["a"]}'):
            with open(self.path, "w") as f:
                f.write(content)
            settings = library.Settings(self.path)
            self.assertEqual(settings["bit_rate"], 8_000_000)
            self.assertIs(settings["sound"], True)
        self.assertEqual(settings["pinned"], ["a"])
        settings["sound"] = False
        self.assertIs(library.Settings(self.path)["sound"], False)

    def test_custom_names_keep_the_rest_of_the_file(self):
        old = library.NAMES_FILE, library.CONFIG_DIR
        self.addCleanup(lambda: (setattr(library, "NAMES_FILE", old[0]), setattr(library, "CONFIG_DIR", old[1])))
        library.CONFIG_DIR, library.NAMES_FILE = self.dir.name, os.path.join(self.dir.name, "apps.map")
        with open(library.NAMES_FILE, "w") as f:
            f.write("# ملاحظة\ncom.a=أ\ncom.b=ب\n")
        library.save_custom_name("com.a", "جديد")
        self.assertEqual(library._custom_names(), {"com.a": "جديد", "com.b": "ب"})
        library.save_custom_name("com.a", "  ")
        with open(library.NAMES_FILE) as f:
            self.assertEqual(f.read(), "# ملاحظة\ncom.b=ب\n")


class Protocol(unittest.TestCase):
    """The expected bytes are those of scrcpy's own test_control_msg_serialize.c."""

    def test_messages(self):
        self.assertEqual(session.key_message(1, 66, 5, 0x41), bytes([0, 1, 0, 0, 0, 0x42, 0, 0, 0, 5, 0, 0, 0, 0x41]))
        self.assertEqual(session.text_message("hello, world!"), b"\x01\x00\x00\x00\x0dhello, world!")
        touch = session.touch_message(session.ACTION_DOWN, 100, 200, (1080, 1920))
        self.assertEqual(touch, b"\x02\x00" + b"\xff" * 8 + bytes(
            [0, 0, 0, 100, 0, 0, 0, 200, 4, 0x38, 7, 0x80, 0xFF, 0xFF, 0, 0, 0, 1, 0, 0, 0, 1]))
        self.assertEqual(session.set_clipboard_message("hello", True, 0x0102030405060708),
                         b"\x09\x01\x02\x03\x04\x05\x06\x07\x08\x01\x00\x00\x00\x05hello")
        self.assertEqual(session.resize_message(1920, 1080), bytes([21, 7, 0x80, 4, 0x38]))
        self.assertEqual(session.start_app_message("firefox"), b"\x10\x07firefox")

    def test_hidden_screens(self):
        def window(display, flags, visible="true"):
            return (f"  Window #1 Window{{1a u0 com.chat/com.chat.Person}}:\n    mDisplayId={display} rootTaskId=9\n"
                    f"      fl={flags}\n      pfl=2000 SECURE\n    isVisible={visible}\n")
        named = "LAYOUT_IN_SCREEN SECURE HARDWARE_ACCELERATED"
        for flags in ("81812100", named):
            self.assertTrue(session.forbids_pictures(window(7, "81810100") + window(7, flags), 7))
            self.assertFalse(session.forbids_pictures(window(77, flags), 7), "another display")
            self.assertFalse(session.forbids_pictures(window(7, flags, "false"), 7), "left behind")
        for flags in ("81810100", "LAYOUT_IN_SCREEN NOT_SECURE", ""):
            self.assertFalse(session.forbids_pictures(window(7, flags), 7))
        self.assertFalse(session.forbids_pictures("", 7))


if __name__ == "__main__":
    unittest.main()
