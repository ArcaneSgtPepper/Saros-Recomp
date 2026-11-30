"""Native Windows controls for selecting a game, gameplay profile and launch action."""
import configparser
from pathlib import Path

import win32con as c
import win32gui as gui


GAME, FOLDER, ARCHIVE, WORKSPACE, INSTALL_FOLDER, LINK = range(101, 107)
PRESET, PROFILE, DISPLAY, AIM, DESCRIPTION = range(110, 115)
PREPARE, VERIFY = 120, 121
PRESETS = {"1440p120": "2560 × 1440 · 120 Hz", "720p60": "1280 × 720 · 60 Hz"}
PROFILES = {"performance": "Performance", "fast": "Fast", "reduced-detail": "Fast · reduced detail",
            "classic": "Classic"}
DESCRIPTIONS = {
    "performance": "Native 1440p with FXAA and standard performance detail.",
    "fast": "Skips redundant render-target refreshes at the same detail settings.",
    "reduced-detail": "Uses coarser geometry and lower scene detail for higher frame rates.",
    "classic": "Uses the original drop-in renderer and gameplay settings.",
}
MODES = {"windowed": "Windowed", "borderless": "Borderless fullscreen"}
INPUTS = {"mouse": "Mouse and keyboard", "controller": "Controller"}


def dialog_template():
    style = c.WS_POPUP | c.WS_CAPTION | c.WS_SYSMENU | c.DS_SETFONT | c.DS_CENTER
    child = c.WS_CHILD | c.WS_VISIBLE
    tab = child | c.WS_TABSTOP
    edit = tab | c.WS_BORDER | c.ES_AUTOHSCROLL
    combo = tab | c.CBS_DROPDOWNLIST | c.WS_VSCROLL
    return [
        ["Play Saros", (0, 0, 350, 235), style, 0, (9, "Segoe UI")],
        ["STATIC", "&Game folder or archive", -1, (12, 10, 300, 10), child],
        ["EDIT", "", GAME, (12, 24, 222, 14), edit],
        ["BUTTON", "Folder…", FOLDER, (239, 23, 46, 16), tab],
        ["BUTTON", "File…", ARCHIVE, (290, 23, 48, 16), tab],
        ["STATIC", "&Installation and saves", -1, (12, 47, 300, 10), child],
        ["EDIT", "", WORKSPACE, (12, 61, 273, 14), edit],
        ["BUTTON", "Browse…", INSTALL_FOLDER, (290, 60, 48, 16), tab],
        ["BUTTON", "Link game files across drives", LINK, (12, 81, 240, 13), tab | c.BS_AUTOCHECKBOX],
        ["STATIC", "&Resolution", -1, (12, 103, 149, 10), child],
        ["COMBOBOX", "", PRESET, (12, 116, 154, 80), combo],
        ["STATIC", "Gameplay &profile", -1, (179, 103, 157, 10), child],
        ["COMBOBOX", "", PROFILE, (179, 116, 159, 90), combo],
        ["STATIC", "", DESCRIPTION, (12, 136, 326, 22), child],
        ["STATIC", "&Display mode", -1, (12, 162, 152, 10), child],
        ["COMBOBOX", "", DISPLAY, (12, 175, 154, 70), combo],
        ["STATIC", "Camera &input", -1, (179, 162, 157, 10), child],
        ["COMBOBOX", "", AIM, (179, 175, 159, 70), combo],
        ["BUTTON", "Prepare files", PREPARE, (12, 207, 67, 17), tab],
        ["BUTTON", "Verify / repair", VERIFY, (85, 207, 72, 17), tab],
        ["BUTTON", "Cancel", c.IDCANCEL, (224, 207, 52, 17), tab],
        ["BUTTON", "&Play", c.IDOK, (282, 207, 56, 17), tab | c.BS_DEFPUSHBUTTON],
    ]


def choose(args, kit, discover, browse, read_json, save_config):
    config = configparser.ConfigParser(interpolation=None)
    config.read(kit / "display.ini", encoding="utf-8-sig")
    manifest = kit / "runtime/manifest.json"
    has_performance = manifest.is_file() and bool(read_json(manifest).get("performance_renderer_sha256"))
    default_workspace = kit / "Saros Windows"
    initial_game = args.game_option or args.game or discover(None, prompt=False)
    active = {}

    def items(hwnd, cid, options, preferred):
        control = gui.GetDlgItem(hwnd, cid)
        gui.SendMessage(control, c.CB_RESETCONTENT, 0, 0)
        active[cid] = list(options)
        for label in options.values():
            gui.SendMessage(control, c.CB_ADDSTRING, 0, label)
        index = active[cid].index(preferred) if preferred in options else 0
        gui.SendMessage(control, c.CB_SETCURSEL, index, 0)

    def selected(hwnd, cid):
        return active[cid][gui.SendMessage(gui.GetDlgItem(hwnd, cid), c.CB_GETCURSEL, 0, 0)]

    def profiles(hwnd, preferred):
        available = PROFILES if has_performance and selected(hwnd, PRESET) == "1440p120" else {"classic": "Classic"}
        items(hwnd, PROFILE, available, preferred)
        gui.EnableWindow(gui.GetDlgItem(hwnd, PROFILE), len(available) > 1)
        gui.SetDlgItemText(hwnd, DESCRIPTION, DESCRIPTIONS[selected(hwnd, PROFILE)])

    def initialize(hwnd, *_):
        gui.SetDlgItemText(hwnd, GAME, str(initial_game or ""))
        workspace = args.workspace or config.get("installation", "workspace", fallback="") or default_workspace
        gui.SetDlgItemText(hwnd, WORKSPACE, str(workspace))
        linked = args.in_place or config.getboolean("installation", "in_place", fallback=False)
        gui.SendMessage(gui.GetDlgItem(hwnd, LINK), c.BM_SETCHECK, int(linked), 0)
        items(hwnd, PRESET, PRESETS, args.preset or config.get("display", "preset", fallback="1440p120"))
        profiles(hwnd, args.profile or config.get("display", "profile", fallback="auto"))
        items(hwnd, DISPLAY, MODES, args.display or config.get("display", "mode", fallback="windowed"))
        items(hwnd, AIM, INPUTS, args.aim or config.get("input", "aim", fallback="mouse"))
        return 1

    def command(hwnd, msg, wparam, lparam):
        cid, event = wparam & 0xffff, wparam >> 16
        try:
            if cid == c.IDCANCEL:
                gui.EndDialog(hwnd, 0)
            elif cid in (FOLDER, INSTALL_FOLDER):
                title = "Select the folder containing eboot.bin" if cid == FOLDER else "Select the installation folder"
                path = browse(hwnd, title)
                if path:
                    gui.SetDlgItemText(hwnd, GAME if cid == FOLDER else WORKSPACE, str(path))
            elif cid == ARCHIVE:
                try:
                    path, _, _ = gui.GetOpenFileNameW(hwndOwner=hwnd, Title="Select Saros game files",
                        Filter="Saros game files\0*.zar;eboot.bin\0\0", Flags=c.OFN_FILEMUSTEXIST | c.OFN_NOCHANGEDIR)
                except gui.error as error:
                    if error.winerror != 0:
                        raise
                else:
                    gui.SetDlgItemText(hwnd, GAME, path)
            elif cid == PRESET and event == c.CBN_SELCHANGE:
                profiles(hwnd, selected(hwnd, PROFILE))
            elif cid == PROFILE and event == c.CBN_SELCHANGE:
                gui.SetDlgItemText(hwnd, DESCRIPTION, DESCRIPTIONS[selected(hwnd, PROFILE)])
            elif cid in (c.IDOK, PREPARE, VERIFY):
                game = gui.GetDlgItemText(hwnd, GAME).strip().strip('"')
                if not game:
                    raise ValueError("Choose your Saros game folder, eboot.bin or .zar archive.")
                args.game = discover(Path(game))
                args.game_option = None
                workspace = gui.GetDlgItemText(hwnd, WORKSPACE).strip().strip('"')
                args.workspace = Path(workspace).resolve() if workspace else default_workspace
                args.in_place = bool(gui.SendMessage(gui.GetDlgItem(hwnd, LINK), c.BM_GETCHECK, 0, 0))
                args.preset, args.profile = selected(hwnd, PRESET), selected(hwnd, PROFILE)
                args.display, args.aim = selected(hwnd, DISPLAY), selected(hwnd, AIM)
                args.prepare_only, args.check = cid == PREPARE, cid == VERIFY
                save_config(config, args, default_workspace)
                if args.workspace == default_workspace:
                    args.workspace = None
                gui.EndDialog(hwnd, 1)
        except (OSError, ValueError, gui.error) as error:
            gui.MessageBox(hwnd, str(error), "Play Saros", c.MB_OK | c.MB_ICONWARNING)
        return 1

    callbacks = {c.WM_INITDIALOG: initialize, c.WM_COMMAND: command,
                 c.WM_CLOSE: lambda hwnd, *_: gui.EndDialog(hwnd, 0)}
    return bool(gui.DialogBoxIndirect(gui.GetModuleHandle(None), dialog_template(), 0, callbacks))
