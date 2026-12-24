"""Build and run a throwaway licence-gate build without editing the tracked source.

The helper copies spaceflex.py into %TEMP%, points APP_KEY and the single-instance mutex at
test-only names, sets product_id="test-product" there, builds a separate
SpaceFlexGateTest.exe, and never touches the checkout. The default build has
dev_tools=False and is launched with --dev: DEV TOOLS must stay absent and a TEST- key must
not license. --dev-tools builds the positive case for TEST-key activation.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "spaceflex.py"
ICON = ROOT / "spaceflex.ico"
SPEC = ROOT / "SpaceFlex.spec"
BUILD = Path(tempfile.gettempdir()) / "spaceflex_gate_build"
DIST = BUILD / "dist"
EXE = DIST / "SpaceFlexGateTest.exe"
APP_DATA = BUILD / "appdata"
ALLOWED_PRODUCT_ID = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
TEST_PRODUCT_ID = "test-product"
BUNDLED_ASSETS = ("preview.jpg", "CREDITS.md")


def patch_source(text, product_id=TEST_PRODUCT_ID, dev_tools=False):
    """Return source with the fake product id and the requested dev_tools value."""
    if not product_id or not set(product_id) <= ALLOWED_PRODUCT_ID:
        raise SystemExit("product_id must be non-empty and contain only letters, digits, dot, underscore or hyphen")
    pattern = r'(?m)^(\s*)"product_id":\s*"[^"]*",'
    text, count = re.subn(pattern, rf'\1"product_id": "{product_id}",', text, count=1)
    if count != 1:
        raise SystemExit("spaceflex.py does not have exactly one quoted product_id line")
    off = '"dev_tools": False,'
    if text.count(off) != 1:
        raise SystemExit("spaceflex.py does not have exactly one dev_tools=False flag; "
                         "blocked builds must start from dev_tools=False")
    if dev_tools:
        text = text.replace(off, '"dev_tools": True,', 1)
    isolated = (
        ('APP_KEY = LEGACY_APP_KEY',
         'APP_KEY = r"Software\\SpaceFlexGateTest"'),
        ('def claim_single_instance(name=LEGACY_MUTEX):',
         'def claim_single_instance(name="Local\\\\SpaceFlexGateTest_instance"):'),
    )
    for old, new in isolated:
        if text.count(old) != 1:
            raise SystemExit(f"spaceflex.py does not have exactly one {old!r}; revert any test edit")
        text = text.replace(old, new, 1)
    return text


def patch_spec(text):
    """Rename the copied spec's exe so the normal dist artifact is never touched."""
    old = "name='Fettle'"
    if text.count(old) != 1:
        raise SystemExit("SpaceFlex.spec does not have exactly one name='Fettle'")
    return text.replace(old, "name='SpaceFlexGateTest'", 1)


def copy_assets(dest):
    """Copy the bundled preview and its credits into the throwaway build tree."""
    out = Path(dest) / "assets"
    out.mkdir(parents=True, exist_ok=True)
    for name in BUNDLED_ASSETS:
        src = ROOT / "assets" / name
        if not src.is_file():
            raise SystemExit(f"Missing {src}; the copied spec needs the bundled Display assets")
        shutil.copy2(src, out / name)


def _remove_tree(path):
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise SystemExit(f"could not remove {path}: {exc}; close the test exe first")


def build(dev_tools=False):
    if not ICON.is_file() or not SPEC.is_file():
        raise SystemExit("spaceflex.ico and SpaceFlex.spec are required")
    before = hashlib.sha256(SRC.read_bytes()).hexdigest()
    if BUILD.exists():
        _remove_tree(BUILD)
    BUILD.mkdir(parents=True)
    patched = patch_source(SRC.read_text(encoding="utf-8"), dev_tools=dev_tools)
    with open(BUILD / "spaceflex.py", "w", encoding="utf-8", newline="") as f:
        f.write(patched)
    shutil.copy2(ICON, BUILD / "spaceflex.ico")
    copy_assets(BUILD)
    with open(BUILD / "SpaceFlex.spec", "w", encoding="utf-8", newline="") as f:
        f.write(patch_spec(SPEC.read_text(encoding="utf-8")))
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--distpath", str(DIST), "--workpath", str(BUILD / "work"),
           str(BUILD / "SpaceFlex.spec")]
    print("+ " + " ".join(cmd))
    done = subprocess.run(cmd, cwd=ROOT)
    if done.returncode != 0 or not EXE.is_file():
        raise SystemExit("test build failed")
    after = hashlib.sha256(SRC.read_bytes()).hexdigest()
    if before != after:
        raise SystemExit("tracked spaceflex.py changed during the test build")
    print(f"Built {EXE}")
    print(f"SHA-256 {hashlib.sha256(EXE.read_bytes()).hexdigest()}")
    print(f"Product id: {TEST_PRODUCT_ID}   dev_tools={dev_tools}")
    return EXE


def run(exe, dev_tools):
    if APP_DATA.exists():
        _remove_tree(APP_DATA)
    APP_DATA.mkdir(parents=True)
    env = os.environ.copy()
    env["APPDATA"] = str(APP_DATA)
    argv = [str(exe)]
    if not dev_tools:
        # The product config is present, so the build must ignore this flag.
        argv.append("--dev")
    print("+ " + " ".join(argv))
    print(f"  APPDATA={APP_DATA}")
    subprocess.Popen(argv, cwd=ROOT, env=env)
    if dev_tools:
        print("Check: DEV TOOLS visible; a TEST- key should show ACTIVATED / LICENSED.")
    else:
        print("Check: DEV TOOLS absent; a TEST- key must be rejected and the badge stays TRIAL.")
    print("Close the test window before --clean or another build.")


def clean():
    if BUILD.exists():
        _remove_tree(BUILD)
        print(f"Removed {BUILD}")
    else:
        print("nothing to clean")
    if sys.platform == "win32":
        try:
            import winreg
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\SpaceFlexGateTest")
            print("Removed HKCU\\Software\\SpaceFlexGateTest")
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise SystemExit(f"could not remove test HKCU key: {exc}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev-tools", action="store_true",
                        help="build with dev_tools=True for the positive TEST-key path")
    parser.add_argument("--run", action="store_true",
                        help="launch the built exe with an isolated APPDATA")
    parser.add_argument("--clean", action="store_true",
                        help="remove the temp build and its isolated app data")
    args = parser.parse_args()
    if args.clean:
        clean()
        return 0
    exe = build(dev_tools=args.dev_tools)
    if args.run:
        run(exe, args.dev_tools)
    return 0


if __name__ == "__main__":
    sys.exit(main())
