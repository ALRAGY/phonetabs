"""What was added for a release: files, addresses, downloads, translations."""
import ast
import glob
import gettext
import hashlib
import io
import os
import re
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from phonetabs import APP_ID, adb, library, phones  # noqa: E402


class Addresses(unittest.TestCase):
    def test_addresses(self):
        self.assertEqual(phones.parse_address(" 192.0.2.5:37123 "), "192.0.2.5:37123")
        self.assertEqual(phones.parse_address("192.0.2.5", port=5555), "192.0.2.5:5555")
        self.assertEqual(phones.parse_address("[fe80::1]:5555"), "[fe80::1]:5555")
        for wrong in ("", "192.0.2.5", ":5555", "a b:5", "x:0", "x:70000", "x:٥", "-s:5555", "a;reboot:5"):
            self.assertIsNone(phones.parse_address(wrong), wrong)

    def test_devices(self):
        output = ("List of devices attached\n"
                  "ABC  device usb:1-1 product:x model:Pixel_8 device:y transport_id:1\n"
                  "192.0.2.5:5555 offline transport_id:2\n\n")
        self.assertEqual(phones.parse_devices(output),
                         [("ABC", "device", "Pixel 8"), ("192.0.2.5:5555", "offline", "")])


class Files(unittest.TestCase):
    def test_names_on_the_phone(self):
        self.assertEqual(adb.free_name("a.jpg", set()), "a.jpg")
        self.assertEqual(adb.free_name("A.jpg", {"a.jpg", "a (1).jpg"}), "A (2).jpg")

    def test_download_is_checked_and_unpacked(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for name in ("platform-tools/adb", "platform-tools/fastboot", "../evil"):
                archive.writestr(name, "x")
        data = data.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "platform-tools")
            with self.assertRaises(adb.AdbError):
                adb.unpack_adb(data, "0" * 64, target)
            self.assertEqual(os.listdir(folder), [])
            for _again in range(2):
                adb.unpack_adb(data, hashlib.sha256(data).hexdigest(), target)
                self.assertEqual((os.listdir(folder), os.listdir(target)), (["platform-tools"], ["adb"]))
            self.assertTrue(os.access(os.path.join(target, "adb"), os.X_OK))

    def test_strange_packages_never_reach_the_shell(self):
        records = [{"pkg": p, "label": "x"} for p in ("com.good_1.App", "com.bad;reboot", "a b", "$(x)", "", "com.x\n")]
        self.assertEqual([app.package for app in library._build(records, True)], ["com.good_1.App"])


class Keywords(unittest.TestCase):
    def test_own_words_and_categories(self):
        old = library.KEYWORDS_FILE
        self.addCleanup(setattr, library, "KEYWORDS_FILE", old)
        with tempfile.TemporaryDirectory() as folder:
            library.KEYWORDS_FILE = os.path.join(folder, "keywords.json")
            library.write_json(library.KEYWORDS_FILE, {"com.x": {"words": "Zebra", "category": "Mine"}, "com.y": 5})
            apps = {app.package: app for app in library._build([{"pkg": "com.x"}, {"pkg": "com.y"}], True)}
        self.assertEqual((apps["com.x"].category, apps["com.y"].category), ("Mine", "tools"))
        self.assertIn("zebra", apps["com.x"].search)


class Translations(unittest.TestCase):
    def texts(self):
        for path in glob.glob(os.path.join(ROOT, "phonetabs", "*.py")):
            with open(path, encoding="utf-8") as f:
                for node in ast.walk(ast.parse(f.read())):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
                        self.assertIsInstance(node.args[0], ast.Constant, path)
                        yield node.args[0].value

    def test_every_text_is_translated_with_its_fields(self):
        for path in glob.glob(os.path.join(ROOT, "po", "*.po")):
            language = os.path.basename(path)[:-3]
            catalog = gettext.translation("phonetabs", os.path.join(ROOT, "phonetabs", "locale"), [language])._catalog
            for text in set(self.texts()):
                self.assertIn(text, catalog, language)
                fields = re.compile(r"\{\w+\}")
                self.assertEqual(sorted(fields.findall(text)), sorted(fields.findall(catalog[text])), text)


class Packaging(unittest.TestCase):
    def test_one_name_everywhere(self):
        self.assertTrue(os.path.exists(os.path.join(
            ROOT, "phonetabs", "data", "icons", "hicolor", "scalable", "apps", f"{APP_ID}.svg")))
        for kind in ("desktop", "metainfo.xml", "yml"):
            path = os.path.join(ROOT, "packaging", f"{APP_ID}.{kind}")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(set(re.findall(r"io\.github\.\w+\.PhoneTabs", text)), {APP_ID}, path)


if __name__ == "__main__":
    unittest.main()
