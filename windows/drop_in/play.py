"""Prepare a private Windows installation from a player's local game files and start Saros."""
import argparse
import configparser
import contextlib
import ctypes
import hashlib
import json
import msvcrt
import os
import re
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
WINDOWS = HERE.parent
KIT = WINDOWS.parent
TOOLS = KIT / "tools"
sys.path.insert(0, str(WINDOWS))
import build_display_profile
from drop_in.archive_view import mounted_archive
from recompile_guest import guest_manifest
from experiments.interpolation import build_performance_profile
from run_milestone import launch

TITLE = "PPSA07631"
VERSION = "01.000.000"
PAKS = Path("guest/content/paks")
DISPLAY = PAKS / "pakchunk0-ps5_3_P.pak"
PROFILE = PAKS / "pakchunk0-ps5_5_P.pak"
DIRECTORIES = ("engine/config", "engine/content", "guest/content", "prx", "sce_module", "sce_sys")
PROJECT = Path("guest/Guest.uproject")
COMMAND_LINE = Path("uecommandline.txt")
ROOT_FILES = ("eboot.bin", "contentids.json", "package.manifest", PROJECT, COMMAND_LINE)
LINKABLE_CONTENT = {".pak", ".ucas", ".utoc", ".sig", ".mp4"}

def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def write_json(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        staging = Path(f.name)
        json.dump(obj, f, indent=2)
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)

def browse():
    from ctypes import wintypes as wt
    class BrowseInfo(ctypes.Structure):
        _fields_ = [("owner", wt.HWND), ("root", ctypes.c_void_p), ("display", wt.LPWSTR),
                    ("title", wt.LPCWSTR), ("flags", wt.UINT), ("callback", ctypes.c_void_p),
                    ("parameter", wt.LPARAM), ("image", ctypes.c_int)]
    shell = ctypes.windll.shell32
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BrowseInfo)]
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
    ole = ctypes.windll.ole32
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    result = ole.CoInitializeEx(None, 2)
    display = ctypes.create_unicode_buffer(260)
    info = BrowseInfo(None, None, ctypes.cast(display, wt.LPWSTR),
                      "Select your Saros folder containing eboot.bin", 0x41, None, 0, 0)
    item = None
    try:
        item = shell.SHBrowseForFolderW(ctypes.byref(info))
        if not item:
            return None
        output = ctypes.create_unicode_buffer(260)
        if not shell.SHGetPathFromIDListW(item, output):
            raise ValueError("Choose a local folder containing the game files.")
        return Path(output.value)
    finally:
        if item:
            ole.CoTaskMemFree(item)
        if result in (0, 1):
            ole.CoUninitialize()

def discover(selected):
    def find(folder):
        if folder.suffix.lower() == ".zar" and folder.is_file():
            return folder.resolve()
        for candidate in (folder, folder / "app0"):
            if (candidate / "eboot.bin").is_file() and (candidate / "sce_sys/param.json").is_file():
                return candidate.resolve()
        return None
    if selected:
        folder = selected.parent if selected.is_file() and selected.name.lower() == "eboot.bin" else selected
        located = find(folder)
        if not located:
            raise ValueError("Select the game folder, eboot.bin, or a .zar archive.")
        return located
    inbox = KIT / "Game Files"
    options = [inbox, KIT]
    if inbox.is_dir():
        options.extend(p for p in inbox.iterdir() if p.is_dir() or p.suffix.lower() == ".zar")
    matches = list(dict.fromkeys(match for option in options if (match := find(option))))
    if len(matches) == 1:
        return matches[0]
    last = KIT / "last-game.json"
    if not matches and last.is_file():
        try:
            match = find(Path(read_json(last)["folder"]))
            if match:
                return match
        except (OSError, ValueError, KeyError):
            pass
    folder = browse()
    return discover(folder) if folder else None

@contextlib.contextmanager
def exclusive(folder):
    folder.mkdir(parents=True, exist_ok=True)
    lockpath = folder / ".saros-launch.lock"
    with lockpath.open("a+b") as f:
        if f.tell() == 0:
            f.write(b"\0")
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise ValueError("Saros is already running or this installation is being prepared.") from error
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

def assets(game):
    for name in ROOT_FILES:
        if name == "eboot.bin" or (game / name).exists():
            yield Path(name)
    for name in DIRECTORIES:
        base = game / name
        if not base.is_dir() or base.is_symlink() or os.path.isjunction(base):
            raise ValueError(f"The game folder is missing {name}.")
        def fail(error):
            raise error
        for folder, children, filenames in os.walk(base, followlinks=False, onerror=fail):
            for child in children:
                if os.path.islink(Path(folder) / child) or os.path.isjunction(Path(folder) / child):
                    raise ValueError(f"Select the original game files. This folder is linked: {Path(folder) / child}")
            for filename in filenames:
                rel = (Path(folder) / filename).relative_to(game)
                if rel != DISPLAY and rel != PROFILE and not filename.lower().endswith(".guest.prx"):
                    yield rel

def check_content_space(game, app, workspace, in_place):
    if in_place:
        return  # Original files are linked. Generated images check space as they are written.
    copy_bytes = 0
    links_per_volume = {}
    with tempfile.TemporaryDirectory(dir=workspace, prefix="space-") as folder:
        probe = Path(folder) / "link"
        for rel in assets(game):
            src = game / rel
            info = src.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Expected an original game file at {src}.")
            target = app / rel
            if target.is_file() and (target.stat().st_size == info.st_size or rel.name == "uecommandline.txt"):
                continue
            if rel.suffix.lower() in LINKABLE_CONTENT and not target.exists():
                volume = info.st_dev
                if volume not in links_per_volume:
                    try:
                        os.link(src, probe)
                    except OSError as error:
                        if error.winerror not in (1, 5, 17, 50, 1314):
                            raise
                        links_per_volume[volume] = False
                    else:
                        probe.unlink()
                        links_per_volume[volume] = True
                if links_per_volume[volume]:
                    continue
            copy_bytes += info.st_size
    if copy_bytes > shutil.disk_usage(workspace).free:
        raise ValueError(f"Preparing the game content here requires {copy_bytes / (1024**3):.1f} GiB "
                         "of free space. Extract the kit on the same NTFS drive as your game files.")

def write_changed(target, content):
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_symlink() and target.is_file() and target.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        f.write(content)
    try:
        os.replace(f.name, target)
    finally:
        Path(f.name).unlink(missing_ok=True)


def link_asset(source, target):
    if target.is_file() and os.path.samefile(source, target):
        return
    def link(path):
        try:
            os.link(source, path)
        except OSError as error:
            if error.winerror not in (1, 5, 17, 50, 1314):
                raise
            try:
                path.symlink_to(source)
            except OSError as error:
                raise ValueError(f"Could not link {source}. Cross-volume and archive links require "
                                 "Windows Developer Mode or permission to create symbolic links.") from error
    if not os.path.lexists(target):
        link(target)
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / "asset"
        link(staged)
        os.replace(staged, target)


def stage_assets(game, app, in_place, low):
    if not (game / PROJECT).is_file():
        write_changed(app / PROJECT, b'{\n  "FileVersion": 3\n}\n')
    command = game / COMMAND_LINE
    text = command.read_text(encoding="utf-8-sig").strip() if command.is_file() else '-project="../../../Guest/Guest.uproject"'
    text = re.sub(r"(?i)(?<!\S)-Res[XY]=\d+(?=\s|$)", "", text).strip()
    width, height = (1280, 720) if low else (2560, 1440)
    extra = [x for x in ("-Sound", "-NoThreadTimeout", "-NoSplash", "-NoMovie", f"-ResX={width}", f"-ResY={height}")
             if x.lower() not in text.lower().split()]
    write_changed(app / COMMAND_LINE, (" ".join([text, *extra]).strip() + "\n").encode())
    for rel in assets(game):
        source = game / rel
        target = app / rel
        st = source.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Expected a game file at {source}.")
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel == COMMAND_LINE:
            continue
        if in_place:
            link_asset(source, target)
            continue
        if target.is_file() and (os.path.samefile(source, target) or
                (target.stat().st_size, target.stat().st_mtime_ns) == (st.st_size, st.st_mtime_ns)):
            continue
        if rel.suffix.lower() in LINKABLE_CONTENT and not target.exists():
            try:
                os.link(source, target)
                continue
            except OSError as exc:
                if exc.winerror not in (1, 5, 17, 50, 1314):
                    raise
        if shutil.disk_usage(target.parent).free < st.st_size:
            raise ValueError(f"Not enough space to copy {rel}. Use an installation folder on the same NTFS drive as your original game files.")
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            temp = Path(f.name)
        try:
            shutil.copy2(source, temp)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

def prepare_guest(game, play, workspace, low):
    def decode(source, dest):
        with source.open("rb") as f:
            plain = f.read(4) == b"\x7fELF"
        if plain:
            shutil.copyfile(source, dest)
        else:
            subprocess.run([sys.executable, "-I", "-B", TOOLS / "unwrap_self.py", source, dest], check=True)
    with tempfile.TemporaryDirectory(dir=workspace, prefix="convert-") as tmp:
        work = Path(tmp)
        elf = work / "Saros.elf"
        decode(game / "eboot.bin", elf)
        for name in ("prx", "sce_module"):
            (work / name).mkdir()
            for source in sorted((game / name).glob("*.prx")):
                decode(source, work / name / source.name)
        images = work / "images"
        subprocess.run([sys.executable, "-I", "-B", WINDOWS / "recompile_guest.py",
                        "--relinker", TOOLS / "relinker.exe", "--elf", elf, "--modules", work,
                        "--output", images, *(["--720p"] if low else [])], check=True)
        if not play.exists():
            images.rename(play)
        else:
            for name in read_json(WINDOWS / "guest-files.json"):
                dst = play / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(images / name, dst)

def install_host(play, expected):
    dst = play / "libs"
    dst.mkdir(exist_ok=True)
    for name, sha in expected.items():
        if Path(name).name != name or Path(name).suffix.lower() not in {".prx", ".dll"}:
            raise ValueError("The runtime manifest contains an invalid filename.")
        src = KIT / "runtime/libs" / name
        target = dst / name
        if target.is_file() and target.stat().st_size == src.stat().st_size and digest(target) == sha:
            continue
        with tempfile.NamedTemporaryFile(dir=dst, delete=False) as f:
            staging = Path(f.name)
        try:
            shutil.copyfile(src, staging)
            if digest(staging) != sha:
                raise ValueError(f"The release runtime file {name} failed verification. Extract the ZIP again.")
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)

def run(args):
    source = discover(args.game_option or args.game)
    if not source:
        return 0
    archive = source.is_file()
    workspace = (args.workspace or KIT / "Saros Windows").resolve()
    if source.is_relative_to(workspace) or any(workspace.is_relative_to(source / name) for name in DIRECTORIES):
        raise ValueError("Keep the prepared installation separate from the original game content.")
    owner = workspace / "source.json"
    with exclusive(workspace):
        if not owner.is_file():
            if any(p.name != ".saros-launch.lock" for p in workspace.iterdir()):
                raise ValueError(f"The installation folder already contains unrelated files: {workspace}")
            write_json(owner, {})  # The workspace can be retried after an interrupted first mount.
        view = mounted_archive(source, workspace, TOOLS) if archive else contextlib.nullcontext(source)
        with view as game:
            return run_game(args, source, game, workspace, archive or args.in_place)


def run_game(args, source, game, workspace, in_place):
    owner = workspace / "source.json"
    param = read_json(game / "sce_sys/param.json")
    if (param.get("titleId"), param.get("contentVersion")) != (TITLE, VERSION):
        raise ValueError(f"This kit supports Saros {TITLE}, version {VERSION}.")
    for rel in (PAKS / "global.utoc", PAKS / "pakchunk0-ps5.pak", PAKS / "pakchunk0-ps5.ucas"):
        if not (game / rel).is_file():
            raise ValueError(f"The game is missing {rel}.")
    manifest = KIT / "runtime/manifest.json"
    if not manifest.is_file():
        raise ValueError("The Windows runtime is missing. Extract the complete portable release ZIP.")
    runtime = read_json(manifest)
    required = {"kyty_gpu.prx", "libSceAgcDriver.prx", "libSceVideoOut.prx", "libkernel.prx", "libc.prx"}
    if not required.issubset(runtime["files"]):
        raise ValueError("The Windows runtime manifest is incomplete.")
    config = configparser.ConfigParser()
    config.read(KIT / "display.ini", encoding="utf-8-sig")
    preset = args.preset or config.get("display", "preset", fallback="1440p120")
    mode = args.display or config.get("display", "mode", fallback="windowed")
    aim = args.aim or config.get("input", "aim", fallback="mouse")
    if preset not in ("1440p120", "720p60") or mode not in ("windowed", "borderless") or aim not in ("mouse", "controller"):
        raise ValueError("Check display.ini. Use 1440p120 or 720p60, windowed or borderless, and mouse or controller.")
    low = preset == "720p60"
    expected = guest_manifest(low)
    source_record = read_json(owner) if owner.is_file() else {}
    previous = source_record.get("folder")
    stamp = workspace / "prepared.json"
    source_file = source if source.is_file() else game / "eboot.bin"
    info = source_file.stat()
    fingerprint = [info.st_size, info.st_mtime_ns]
    if previous != str(source) or source_record.get("source_stat") != fingerprint or args.check:
        image_hash = digest(game / "eboot.bin")
        if previous and source_record.get("eboot_sha256") != image_hash:
            raise ValueError(f"This installation belongs to different game files: {workspace}")
        if previous != str(source) or source_record.get("source_stat", fingerprint) != fingerprint:
            stamp.unlink(missing_ok=True)
        write_json(owner, {"folder": str(source), "eboot_sha256": image_hash, "source_stat": fingerprint})
    play = workspace / "play"
    receipt = read_json(stamp) if stamp.exists() else {}
    build = digest(manifest)
    files = [play / name for name in expected]
    regenerate = not all(f.is_file() for f in files) or receipt.get("guest_manifest") != digest(WINDOWS / "guest-files.json")
    regenerate = regenerate or receipt.get("preset", "1440p120") != preset
    if args.check and not regenerate:
        regenerate = any(digest(play / name) != sha for name, sha in expected.items())
    if not stamp.is_file() or args.check:
        check_content_space(game, play / "app0", workspace, in_place)
    if regenerate:
        print("Preparing the Windows game files. This runs once.", flush=True)
        stamp.unlink(missing_ok=True)
        prepare_guest(game, play, workspace, low)
    paks = play / "app0" / PAKS
    paks.mkdir(parents=True, exist_ok=True)
    stage_assets(game, play / "app0", in_place, low)
    complete = (not regenerate and receipt.get("runtime") == build and
                all((play / "libs" / name).is_file() for name in runtime["files"]) and
                all((play / "app0" / rel).is_file() for rel in (DISPLAY, PROFILE, PAKS / "global.utoc")))
    if not complete or args.check:
        print(f"Preparing the game content and {preset} display profile.", flush=True)
        repak = TOOLS / "repak.exe"
        with tempfile.TemporaryDirectory(dir=paks) as folder:
            display = Path(folder) / DISPLAY.name
            performance = Path(folder) / PROFILE.name
            build_display_profile.build(repak, game / PAKS / "pakchunk0-ps5.pak", display, allow_equivalent=True, low=low)
            build_performance_profile.build(repak, display, performance, "selectable", low=low)
            os.replace(display, play / "app0" / DISPLAY)
            os.replace(performance, play / "app0" / PROFILE)
        print("Verifying the bundled Windows runtime.", flush=True)
        install_host(play, runtime["files"])
        write_json(stamp, {"runtime": build, "preset": preset, "guest_manifest": digest(WINDOWS / "guest-files.json")})
    controls = play / "anyps5-input.ini"
    if not controls.exists():
        shutil.copyfile(HERE / "controls.ini", controls)
    if not args.workspace:
        try:
            write_json(KIT / "last-game.json", {"folder": str(source)})
        except OSError:
            pass
    if args.prepare_only or args.check:
        print(f"Saros is ready in {play}", flush=True)
        return 0
    print("Starting Saros. First launch may take several minutes to compile shaders.", flush=True)
    print("On the first-run screens, hold Enter or the controller confirm button to continue.", flush=True)
    environment = dict(runtime.get("environment", {}))
    if aim == "controller":
        environment.update(ANYPS5_MOUSE_PAD="0", SAROS_MENU_CURSOR="0")
    for variable, relative in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming"),
                               ("USERPROFILE", "Profile"), ("TEMP", "Temp"), ("TMP", "Temp")):
        folder = workspace / "state" / relative
        folder.mkdir(parents=True, exist_ok=True)
        environment[variable] = str(folder)
    with (workspace / "last-game.log").open("w", encoding="utf-8") as log:
        status = launch(play, "native-upload-scatter", env_overrides=environment, display_mode=mode, low=low, output=log)
    if status:
        raise RuntimeError(f"Saros exited with code 0x{status & 0xffffffff:08x}. See {workspace / 'last-game.log'}")
    return 0

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, nargs="?", help="Game folder, eboot.bin or ZArchive (.zar)")
    parser.add_argument("--game", dest="game_option", type=Path, help="Game folder, eboot.bin or ZArchive (.zar)")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--fullscreen", dest="display", action="store_const", const="borderless",
                         help="Fill the monitor with a borderless window")
    display.add_argument("--windowed", dest="display", action="store_const", const="windowed",
                         help="Use the selected preset's window size")
    parser.add_argument("--preset", choices=("1440p120", "720p60"), help="Override display.ini for this launch")
    parser.add_argument("--aim", choices=("mouse", "controller"), help="Choose the camera input")
    parser.add_argument("--in-place", action="store_true", help="Link original game files across drives (automatic for .zar)")
    parser.add_argument("--workspace", "--build-dir", type=Path, help="Use a separate installation folder")
    parser.add_argument("--prepare-only", action="store_true", help="Prepare the game without starting it")
    parser.add_argument("--check", action="store_true", help="Verify and repair the prepared installation")
    args = parser.parse_args()
    if args.game and args.game_option:
        parser.error("Use one game path.")
    try:
        raise SystemExit(run(args))
    except (OSError, ValueError, RuntimeError, configparser.Error, subprocess.CalledProcessError) as error:
        message = str(error)
        print(f"Could not start Saros. {message}", file=sys.stderr, flush=True)
        if not (args.prepare_only or args.check or args.workspace):
            ctypes.windll.user32.MessageBoxW(None, message, "Saros", 0x10)
        raise SystemExit(1)
