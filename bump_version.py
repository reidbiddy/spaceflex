"""Bump the SpaceFlex patch version in spaceflex.py and installer.iss.

Run by release.bat. It only bumps when the version in the source is already
tagged in git (i.e. already released), so a version you bumped by hand ships
as-is. Prints the resulting version on the last line.
"""

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "spaceflex.py"
ISS = ROOT / "installer.iss"

APP_RE = r'^APP_VERSION = "(\d+)\.(\d+)\.(\d+)"'
ISS_RE = r'^#define AppVersion "(\d+)\.(\d+)\.(\d+)"'


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def current():
    text = SRC.read_text(encoding="utf-8")
    m = re.search(APP_RE, text, re.M)
    if not m:
        fail("APP_VERSION not found in spaceflex.py")
    return tuple(int(x) for x in m.groups())


def is_released(ver):
    try:
        out = subprocess.run(["git", "tag", "--list", "v" + ver], cwd=ROOT,
                             capture_output=True, text=True)
    except OSError:
        return False
    return bool(out.stdout.strip())


def replace(path, pattern, value):
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, value, text, count=1, flags=re.M)
    if not n:
        fail("could not update %s" % path.name)
    path.write_text(new, encoding="utf-8")


def main():
    ver = current()
    old = ".".join(str(n) for n in ver)

    if is_released(old):
        ver = (ver[0], ver[1], ver[2] + 1)

    new = ".".join(str(n) for n in ver)
    if new != old:
        replace(SRC, APP_RE, 'APP_VERSION = "%s"' % new)
        if ISS.exists():
            replace(ISS, ISS_RE, '#define AppVersion "%s"' % new)
        print("version %s -> %s" % (old, new))
    else:
        print("version %s (not released yet, keeping it)" % old)

    print(new)


if __name__ == "__main__":
    main()
