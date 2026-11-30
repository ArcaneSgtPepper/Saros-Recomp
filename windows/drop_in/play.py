"""Prepare a private Windows installation from a player's local game files and start Saros."""
import argparse
import configparser
import contextlib
import ctypes
import hashlib
import io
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
import uuid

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

def browse(owner=None, title="Select your Saros folder containing eboot.bin"):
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
    info = BrowseInfo(owner, None, ctypes.cast(display, wt.LPWSTR),
                      title, 0x41, None, 0, 0)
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

def discover(selected, *, prompt=True):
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
    if not prompt:
        return None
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

def asset_is_current(source, target, info, in_place):
    if target.is_symlink():
        return target.resolve() == source.resolve()
    if not target.is_file():
        return False
    if os.path.samefile(source, target):
        return True
    existing = target.stat()
    return not in_place and (existing.st_size, existing.st_mtime_ns) == (info.st_size, info.st_mtime_ns)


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
            if rel == COMMAND_LINE or asset_is_current(src, target, info, in_place):
                continue
            if rel.suffix.lower() in LINKABLE_CONTENT:
                volume = info.st_dev
                if volume not in links_per_volume:
                    try:
                        os.link(src, probe)
                    except OSError as error:
                        if error.winerror not in (1, 5, 17, 50, 1314):
                            raise
                        links_per_volume[volume] = False
                    else:
                        update_entry(probe)
                        links_per_volume[volume] = True
                if links_per_volume[volume]:
                    continue
            copy_bytes += info.st_size
    if copy_bytes > shutil.disk_usage(workspace).free:
        raise ValueError(f"Preparing the game content here requires {copy_bytes / (1024**3):.1f} GiB "
                         "of free space. Extract the kit on the same NTFS drive as your game files.")

def update_entry(source, destination=None):
    """Rename or remove one directory entry, including read-only NTFS hardlinks."""
    try:
        if destination is None:
            os.unlink(source)
        else:
            os.replace(source, destination)
        return
    except PermissionError as error:
        entry = destination if destination is not None else source
        if error.winerror != 5 or not os.lstat(entry).st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
            raise

    # chmod would also change the player's original if the entry is a hardlink.
    import _winapi
    from ctypes import wintypes as wt
    if destination is None:
        info_class = 21  # FileDispositionInfoEx
        info = wt.DWORD(0x01 | 0x02 | 0x10)  # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
    else:
        info_class = 22  # FileRenameInfoEx
        name = os.path.abspath(destination)
        length = len(name.encode("utf-16-le"))
        class RenameInfo(ctypes.Structure):
            _fields_ = [("flags", wt.DWORD), ("root", wt.HANDLE), ("length", wt.DWORD),
                        ("name", wt.WCHAR * (length // 2 + 1))]
        info = RenameInfo(0x01 | 0x02 | 0x40, None, length, name)  # REPLACE | POSIX | IGNORE_READONLY
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    set_info = kernel.SetFileInformationByHandle
    set_info.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    # DELETE access, shared read/write/delete, OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = _winapi.CreateFile(os.fspath(source), 0x10000, 7, 0, 3, 0x00200000, 0)
    try:
        if not set_info(handle, info_class, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _winapi.CloseHandle(handle)


def write_changed(target, content):
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_symlink() and target.is_file() and target.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        f.write(content)
    try:
        update_entry(f.name, target)
    finally:
        Path(f.name).unlink(missing_ok=True)


def link_asset(source, target, *, allow_symlink):
    def link(path):
        try:
            os.link(source, path)
        except OSError as error:
            if error.winerror not in (1, 5, 17, 50, 1314):
                raise
            if not allow_symlink:
                return False
            try:
                path.symlink_to(source)
            except OSError as error:
                raise ValueError(f"Could not link {source}. Cross-volume and archive links require "
                                 "Windows Developer Mode or permission to create symbolic links.") from error
        return True
    if not os.path.lexists(target):
        return link(target)
    staged = target.with_name(f".saros-{uuid.uuid4().hex}.tmp")
    if not link(staged):
        return False
    try:
        update_entry(staged, target)
    finally:
        if os.path.lexists(staged):
            update_entry(staged)
    return True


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
        if asset_is_current(source, target, st, in_place):
            continue
        if in_place or rel.suffix.lower() in LINKABLE_CONTENT:
            if link_asset(source, target, allow_symlink=in_place):
                continue
        if shutil.disk_usage(target.parent).free < st.st_size:
            raise ValueError(f"Not enough space to copy {rel}. Use an installation folder on the same NTFS drive as your original game files.")
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            temp = Path(f.name)
        try:
            shutil.copy2(source, temp)
            update_entry(temp, target)
        finally:
            if temp.exists():
                update_entry(temp)

def prepare_guest(game, play, workspace, low, updated_framing):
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
                        "--output", images, *(["--720p"] if low else []),
                        *(["--updated-framing"] if updated_framing else [])], check=True)
        if not play.exists():
            images.rename(play)
        else:
            for name in read_json(WINDOWS / "guest-files.json"):
                dst = play / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(images / name, dst)

def install_host(play, expected, performance_renderer=False):
    dst = play / "libs"
    dst.mkdir(exist_ok=True)
    for name, sha in expected.items():
        if Path(name).name != name or Path(name).suffix.lower() not in {".prx", ".dll"}:
            raise ValueError("The runtime manifest contains an invalid filename.")
        src = KIT / "runtime/libs" / name
        if performance_renderer and name == "kyty_gpu.prx":
            src = KIT / "runtime/performance" / name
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


def record_source(source, game, workspace, in_place, check):
    owner = workspace / "source.json"
    record = read_json(owner) if owner.is_file() else {}
    previous = record.get("folder")
    same_source = bool(previous) and Path(previous) == source
    in_place = in_place or (same_source and record.get("in_place", False))
    stamp = workspace / "prepared.json"
    info = (source if source.is_file() else game / "eboot.bin").stat()
    fingerprint = [info.st_size, info.st_mtime_ns]
    image_hash = record.get("eboot_sha256")
    if not same_source or not image_hash or record.get("source_stat") != fingerprint or check:
        image_hash = digest(game / "eboot.bin")
        changed = record.get("eboot_sha256") != image_hash
        if previous and not same_source and changed and stamp.is_file():
            raise ValueError(f"This installation belongs to different game files: {workspace}")
        if not same_source or changed or record.get("source_stat", fingerprint) != fingerprint:
            stamp.unlink(missing_ok=True)
    updated = {"folder": str(source), "eboot_sha256": image_hash, "source_stat": fingerprint, "in_place": in_place}
    if record != updated:
        write_json(owner, updated)
    return in_place


PROFILES = ("auto", "classic", "performance", "fast", "reduced-detail")


def resolve_profile(requested, low, runtime):
    available = bool(runtime.get("performance_renderer_sha256"))
    if requested == "auto":
        return "performance" if available and not low else "classic"
    if requested not in PROFILES:
        raise ValueError(f"Unknown gameplay profile {requested!r}. Choose from {', '.join(PROFILES)}.")
    if requested != "classic" and (low or not available):
        raise ValueError("Performance profiles require the updated Windows kit and the 1440p120 preset.")
    return requested


def run_game(args, source, game, workspace, in_place):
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
    profile = resolve_profile(args.profile or config.get("display", "profile", fallback="auto"), low, runtime)
    optimized = profile != "classic"
    overlay = "reduced-detail" if profile == "reduced-detail" else "performance" if optimized else "selectable"
    host_files = runtime["files"].copy()
    if optimized:
        host_files["kyty_gpu.prx"] = runtime["performance_renderer_sha256"]
    updated_framing = runtime.get("guest_framing") == "late-frame-pointer"
    expected = guest_manifest(low, updated_framing)
    in_place = record_source(source, game, workspace, in_place, args.check)
    stamp = workspace / "prepared.json"
    play = workspace / "play"
    receipt = read_json(stamp) if stamp.exists() else {}
    build = digest(manifest)
    files = [play / name for name in expected]
    regenerate = not all(f.is_file() for f in files) or receipt.get("guest_manifest") != digest(WINDOWS / "guest-files.json")
    regenerate = regenerate or receipt.get("preset", "1440p120") != preset
    regenerate = regenerate or receipt.get("guest_framing") != runtime.get("guest_framing")
    if args.check and not regenerate:
        regenerate = any(digest(play / name) != sha for name, sha in expected.items())
    if not stamp.is_file() or args.check:
        check_content_space(game, play / "app0", workspace, in_place)
    if regenerate:
        print("Preparing the Windows game files. This runs once.", flush=True)
        stamp.unlink(missing_ok=True)
        prepare_guest(game, play, workspace, low, updated_framing)
    paks = play / "app0" / PAKS
    paks.mkdir(parents=True, exist_ok=True)
    stage_assets(game, play / "app0", in_place, low)
    complete = (not regenerate and receipt.get("runtime") == build and
                receipt.get("overlay", "selectable") == overlay and
                all((play / "libs" / name).is_file() for name in runtime["files"]) and
                all((play / "app0" / rel).is_file() for rel in (DISPLAY, PROFILE, PAKS / "global.utoc")))
    if not complete or args.check:
        stamp.unlink(missing_ok=True)
        print(f"Preparing the {profile} gameplay profile at {preset}.", flush=True)
        repak = TOOLS / "repak.exe"
        with tempfile.TemporaryDirectory(dir=paks) as folder:
            display = Path(folder) / DISPLAY.name
            performance = Path(folder) / PROFILE.name
            build_display_profile.build(repak, game / PAKS / "pakchunk0-ps5.pak", display, allow_equivalent=True, low=low)
            build_performance_profile.build(repak, display, performance, overlay, low=low)
            os.replace(display, play / "app0" / DISPLAY)
            os.replace(performance, play / "app0" / PROFILE)
        print("Verifying the bundled Windows runtime.", flush=True)
        install_host(play, host_files, optimized)
        write_json(stamp, {"runtime": build, "preset": preset, "overlay": overlay,
                          "guest_framing": runtime.get("guest_framing"), "guest_manifest": digest(WINDOWS / "guest-files.json")})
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
    if optimized:
        environment.update(read_json(HERE / "performance-environment.json"))
    if profile in ("fast", "reduced-detail"):
        environment["KYTY_SMART_TARGET_REFRESH"] = "4"
    groups = build_performance_profile.REDUCED_GROUPS if profile == "reduced-detail" else None
    mouse_enabled = "1" if aim == "mouse" else "0"
    environment.update(ANYPS5_MOUSE_PAD=mouse_enabled, SAROS_MENU_CURSOR=mouse_enabled)
    for variable, relative in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming"),
                               ("USERPROFILE", "Profile"), ("TEMP", "Temp"), ("TMP", "Temp")):
        folder = workspace / "state" / relative
        folder.mkdir(parents=True, exist_ok=True)
        environment[variable] = str(folder)
    with (workspace / "last-game.log").open("w", encoding="utf-8") as log:
        status = launch(play, "native-upload-scatter", env_overrides=environment, display_mode=mode, low=low, output=log,
                        group_overrides=groups)
    if status:
        raise RuntimeError(f"Saros exited with code 0x{status & 0xffffffff:08x}. See {workspace / 'last-game.log'}")
    return 0

def save_gui_settings(config, args, default_workspace):
    for section in ("display", "input", "installation"):
        if not config.has_section(section):
            config.add_section(section)
    config["display"].update({"preset": args.preset, "profile": args.profile, "mode": args.display})
    config["input"]["aim"] = args.aim
    config["installation"]["workspace"] = "" if args.workspace == default_workspace else str(args.workspace)
    config["installation"]["in_place"] = "yes" if args.in_place else "no"
    serialized = io.StringIO()
    config.write(serialized)
    try:
        write_changed(KIT / "display.ini", serialized.getvalue().encode("utf-8"))
        write_json(KIT / "last-game.json", {"folder": str(args.game)})
    except PermissionError:
        pass  # A read-only kit can still use these choices with a writable workspace.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, nargs="?", help="Game folder, eboot.bin or ZArchive (.zar)")
    parser.add_argument("--gui", action="store_true", help="Open the Windows launcher window")
    parser.add_argument("--game", dest="game_option", type=Path, help="Game folder, eboot.bin or ZArchive (.zar)")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--fullscreen", dest="display", action="store_const", const="borderless",
                         help="Fill the monitor with a borderless window")
    display.add_argument("--windowed", dest="display", action="store_const", const="windowed",
                         help="Use the selected preset's window size")
    parser.add_argument("--preset", choices=("1440p120", "720p60"), help="Override display.ini for this launch")
    parser.add_argument("--profile", choices=PROFILES, help="Choose the gameplay profile for this launch")
    parser.add_argument("--aim", choices=("mouse", "controller"), help="Choose the camera input")
    parser.add_argument("--in-place", action="store_true", help="Link original game files across drives (automatic for .zar)")
    parser.add_argument("--workspace", "--build-dir", type=Path, help="Use a separate installation folder")
    parser.add_argument("--prepare-only", action="store_true", help="Prepare the game without starting it")
    parser.add_argument("--check", action="store_true", help="Verify and repair the prepared installation")
    args = parser.parse_args()
    if args.game and args.game_option:
        parser.error("Use one game path.")
    graphical = args.gui or not sys.argv[1:] or (len(sys.argv) == 2 and args.game is not None)
    try:
        if graphical:
            from drop_in.launcher_dialog import choose
            if not choose(args, KIT, discover, browse, read_json, save_gui_settings):
                raise SystemExit(0)
        status = run(args)
        if graphical and (args.prepare_only or args.check):
            ctypes.windll.user32.MessageBoxW(None, "The installation is ready to play.", "Play Saros", 0x40)
        raise SystemExit(status)
    except (OSError, ValueError, RuntimeError, configparser.Error, subprocess.CalledProcessError) as error:
        message = str(error)
        print(f"Could not start Saros. {message}", file=sys.stderr, flush=True)
        if graphical or not (args.prepare_only or args.check or args.workspace):
            ctypes.windll.user32.MessageBoxW(None, message, "Saros", 0x10)
        raise SystemExit(1)
