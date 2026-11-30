r"""Упаковка готовой сборки PyInstaller в файл для раздачи → build/out/.
  Windows: Inno Setup → SMENA_Setup-<версия>.exe   (ISCC из Program Files или из PATH)
  macOS:   SMENA-<версия>-mac-arm64.dmg (SMENA.app + ярлык «Программы», hdiutil)

  Windows, лёгкая портативная (0.3.0): SMENA-<версия>-win-x64.zip — папка SMENA + NVIDIA.cmd + ПРОЧТИ.txt

Запуск: python tools/build/package.py [папка dist] [--zip]   (по умолчанию build/dist; --zip — без Inno Setup)
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from smena import VERSION  # noqa: E402

OUT = ROOT / "build" / "out"


def iscc():
    for p in (shutil.which("iscc"), r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
              r"C:\Program Files\Inno Setup 6\ISCC.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")):
        if p and Path(p).is_file():
            return p
    sys.exit("Inno Setup 6 (ISCC.exe) не найден")


def windows(dist):
    src = dist / "SMENA"
    if not (src / "SMENA.exe").is_file():
        sys.exit(f"нет сборки: {src}")
    subprocess.run([iscc(), f"/DAppVersion={VERSION}", f"/DSrcDir={src}", f"/DOutDir={OUT}",
                    str(ROOT / "packaging" / "smena.iss")], check=True)


def portable(dist):
    """Windows без установщика: zip с папкой SMENA (exe, _internal) и двумя файлами из packaging/win."""
    import zipfile
    src = dist / "SMENA"
    if not (src / "SMENA.exe").is_file():
        sys.exit(f"нет сборки: {src}")
    out = OUT / f"SMENA-{VERSION}-win-x64.zip"
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, Path("SMENA") / f.relative_to(src))
        for f in (ROOT / "packaging" / "win").iterdir():
            z.write(f, Path("SMENA") / f.name)
    print("готово:", out)


def mac(dist):
    app = dist / "SMENA.app"
    if not app.is_dir():
        sys.exit(f"нет сборки: {app}")
    arch = os.uname().machine
    dmg = OUT / f"SMENA-{VERSION}-mac-{arch}.dmg"
    dmg.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as t:
        stage = Path(t) / "SMENA"
        stage.mkdir()
        subprocess.run(["ditto", str(app), str(stage / "SMENA.app")], check=True)   # ditto сохраняет подпись
        (stage / "Applications").symlink_to("/Applications")
        shutil.copy(ROOT / "packaging" / "mac" / "README — first launch.txt", stage)
        subprocess.run(["hdiutil", "create", "-volname", f"SMENA {VERSION}", "-srcfolder", str(stage),
                        "-ov", "-format", "UDZO", "-fs", "HFS+", str(dmg)], check=True)
    print("готово:", dmg)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dist = Path(args[0]) if args else ROOT / "build" / "dist"
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32" and "--zip" in sys.argv:
        portable(dist)
    elif sys.platform == "win32":
        windows(dist)
    elif sys.platform == "darwin":
        mac(dist)
    else:
        sys.exit("упаковка — только Windows и macOS")
    for f in sorted(OUT.iterdir()):
        print(f"{f.name}: {f.stat().st_size / 2**20:.0f} МБ")


if __name__ == "__main__":
    main()
