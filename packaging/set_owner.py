#!/usr/bin/env python3
"""Moves the project to another GitHub owner: the address and the id of the program.

    make owner OWNER=name      before the first release; afterwards the id should stay
"""

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    new = sys.argv[1] if len(sys.argv) == 2 else ""
    if not re.fullmatch(r"[A-Za-z0-9](?:-?[A-Za-z0-9])*", new):
        raise SystemExit(__doc__)
    with open(os.path.join(ROOT, "phonetabs", "__init__.py"), encoding="utf-8") as f:
        old = re.search(r'^OWNER = "(.*)"', f.read(), re.M).group(1)
    # An id may not contain a hyphen in its last parts everywhere; GitHub names map to "_".
    old_id, new_id = (name.replace("-", "_").lower() for name in (old, new))
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.splitlines()
    for name in files:
        path = os.path.join(ROOT, name)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            continue
        changed = text.replace(f"io.github.{old_id}", f"io.github.{new_id}").replace(
            f"github.com/{old}/phonetabs", f"github.com/{new}/phonetabs").replace(
            f"githubusercontent.com/{old}/phonetabs", f"githubusercontent.com/{new}/phonetabs")
        if name == "phonetabs/__init__.py":
            changed = changed.replace(f'OWNER = "{old}"', f'OWNER = "{new}"')
        if changed != text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(changed)
            print("changed", name)
        if f"io.github.{old_id}." in name and old_id != new_id:
            os.rename(path, os.path.join(ROOT, name.replace(f"io.github.{old_id}.", f"io.github.{new_id}.")))


if __name__ == "__main__":
    main()
