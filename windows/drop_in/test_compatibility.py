"""Windows launcher regression checks using small, locally generated fixtures."""
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drop_in import play
import recompile_guest as guest


class LauncherCompatibility(unittest.TestCase):
    def test_profile_selection_with_older_installs_and_presets(self):
        runtime = {"performance_renderer_sha256": "available"}
        self.assertEqual(play.resolve_profile("auto", False, runtime), "performance")
        self.assertEqual(play.resolve_profile("auto", True, runtime), "classic")
        self.assertEqual(play.resolve_profile("auto", False, {}), "classic")
        for profile in ("performance", "fast", "reduced-detail"):
            self.assertEqual(play.resolve_profile(profile, False, runtime), profile)
            with self.assertRaises(ValueError):
                play.resolve_profile(profile, True, runtime)
            with self.assertRaises(ValueError):
                play.resolve_profile(profile, False, {})

    def test_framing_changes_only_the_title_in_each_manifest(self):
        for low in (False, True):
            old = guest.guest_manifest(low)
            corrected = guest.guest_manifest(low, updated_framing=True)
            self.assertEqual(old.keys(), corrected.keys())
            self.assertEqual([name for name in old if old[name] != corrected[name]], ["Saros.exe"])
        self.assertNotEqual(guest.FRAMED_EXE, guest.FRAMED_LOW_EXE)

    @unittest.skipUnless(os.getenv("SAROS_TEST_KIT") and os.getenv("ZARCHIVE_EXE"),
                         "requires the assembled Windows kit, Dokan and the ZArchive writer")
    def test_compressed_source_survives_remount(self):
        tools = Path(os.environ["SAROS_TEST_KIT"]) / "tools"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            game = root / "source/app0"
            for directory in play.DIRECTORIES:
                (game / directory).mkdir(parents=True)
            (game / "eboot.bin").write_bytes(b"test executable")
            (game / "sce_sys/param.json").write_text("{}")
            pak = play.PAKS / "test.pak"
            (game / play.PAKS).mkdir()
            data = bytes(range(256)) * 1024
            (game / pak).write_bytes(data)
            archive = root / "source.zar"
            subprocess.run([os.environ["ZARCHIVE_EXE"], game.parent, archive],
                           stdout=subprocess.DEVNULL, check=True)
            workspace = root / "prepared"
            app = workspace / "play/app0"
            workspace.mkdir()
            # Simulate a hard launcher exit as soon as the mount appears,
            # before the context manager can yield or run cleanup.
            crash = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from drop_in.archive_view import mounted_archive
is_junction = Path.is_junction
def crash_at_mount(path):
    if is_junction(path):
        os._exit(73)
    return False
Path.is_junction = crash_at_mount
with mounted_archive(*map(Path, sys.argv[2:])):
    sys.exit(1)
"""
            result = subprocess.run([sys.executable, "-I", "-B", "-c", crash,
                                     str(play.WINDOWS), archive, workspace, tools], timeout=75)
            self.assertEqual(result.returncode, 73)
            for _ in range(2):
                with play.mounted_archive(archive, workspace, tools) as mounted:
                    play.stage_assets(mounted, app, True, False)
                    self.assertTrue((app / pak).is_symlink())
                    with (app / pak).open("rb") as stream:
                        stream.seek(65530)
                        self.assertEqual(stream.read(32), data[65530:65562])
                self.assertFalse(os.path.lexists(workspace / "archive-view"))
            play.stage_assets(game, app, False, False)
            self.assertFalse((app / pak).is_symlink())
            self.assertTrue((app / pak).samefile(game / pak))

    def test_readonly_asset_replacement_preserves_originals(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original, replacement, target = root / "old", root / "new", root / "staged"
            original.write_bytes(b"old")
            replacement.write_bytes(b"new")
            for path in (original, replacement):
                path.chmod(stat.S_IREAD)
            try:
                os.link(original, target)
                self.assertTrue(play.link_asset(replacement, target, allow_symlink=False))
                self.assertTrue(target.samefile(replacement))
                play.write_changed(target, b"private")
                self.assertEqual(target.read_bytes(), b"private")
                for path, expected in ((original, b"old"), (replacement, b"new")):
                    self.assertTrue(path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
                    self.assertEqual(path.read_bytes(), expected)
                probe = root / "probe"
                os.link(original, probe)
                play.update_entry(probe)
                self.assertFalse(probe.exists())
                self.assertTrue(original.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
            finally:
                for path in (original, replacement):
                    path.chmod(stat.S_IWRITE)

    def test_cooked_dump_without_project_or_command_line(self):
        with tempfile.TemporaryDirectory() as temp:
            game = Path(temp) / "input"
            app = Path(temp) / "install/app0"
            for directory in play.DIRECTORIES:
                (game / directory).mkdir(parents=True)
            (game / "eboot.bin").write_bytes(b"local title")
            (game / "sce_sys/param.json").write_text("{}")
            pak = play.PAKS / "test.pak"
            (game / play.PAKS).mkdir()
            (game / pak).write_bytes(b"local data")
            self.assertEqual(play.discover(game / "eboot.bin"), game.resolve())
            play.stage_assets(game, app, True, True)
            self.assertTrue((app / pak).samefile(game / pak))
            self.assertEqual(json.loads((app / play.PROJECT).read_bytes()), {"FileVersion": 3})
            self.assertFalse((game / play.PROJECT).exists())
            self.assertIn("-ResX=1280 -ResY=720", (app / play.COMMAND_LINE).read_text())
            (game / play.PROJECT).write_text('{"FileVersion": 3, "Description": "original"}')
            (game / play.COMMAND_LINE).write_text("-ResX=740 -ResY=480 -Sound")
            play.stage_assets(game, app, True, False)
            self.assertTrue((app / play.PROJECT).samefile(game / play.PROJECT))
            cmd = (app / play.COMMAND_LINE).read_text()
            self.assertEqual(cmd.count("-ResX="), 1)
            self.assertIn("-ResX=2560 -ResY=1440", cmd)
            self.assertEqual((game / play.COMMAND_LINE).read_text(), "-ResX=740 -ResY=480 -Sound")

    def test_in_place_resume_and_replaced_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first, second, workspace = root / "first", root / "second", root / "workspace"
            for path in (first, second, workspace):
                path.mkdir()
            (first / "eboot.bin").write_bytes(b"first SELF")
            (second / "eboot.bin").write_bytes(b"unrelated source")
            self.assertTrue(play.record_source(first, first, workspace, True, False))
            stamp = workspace / "prepared.json"
            stamp.write_text("{}")
            self.assertTrue(play.record_source(first, first, workspace, False, False))
            self.assertTrue(stamp.is_file())
            with self.assertRaisesRegex(ValueError, "different game files"):
                play.record_source(second, second, workspace, False, False)
            self.assertTrue(stamp.is_file())
            (first / "eboot.bin").write_bytes(b"corrected SELF wrapper")
            self.assertTrue(play.record_source(first, first, workspace, False, True))
            self.assertFalse(stamp.exists())

    def test_equivalent_layout_and_changed_code(self):
        # Only a tiny load segment is needed to cover both initializer VAs.
        data = bytearray(4096)
        data[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HH", data, 54, 56, 14)
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 2048, 0x20AEEE6, 0, 64, 64, 1)
        for offset, width in ((2048, 3840), (2081, 2160)):
            struct.pack_into("<3sI", data, offset, b"\x41\xc7\x07", width)
        identity = guest.segment_hash(data, guest.program_segments(data))
        with tempfile.TemporaryDirectory() as temp, patch.object(guest, "REFERENCE_SEGMENTS", identity):
            src, out = Path(temp) / "input", Path(temp) / "output"
            data[1500] = 1
            src.write_bytes(data)
            guest.native_title(src, out, low=True)
            self.assertEqual(struct.unpack_from("<I", out.read_bytes(), 2051)[0], 1280)
            data[2070] ^= 1
            src.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                guest.native_title(src, out)
            # Even an explicitly reported hash still has to pass the patch-site checks.
            data[2048] = 0
            src.write_bytes(data)
            with patch.object(guest, "REPORTED_ELF", hashlib.sha256(data).hexdigest()):
                with self.assertRaisesRegex(ValueError, "Unexpected display initializer"):
                    guest.native_title(src, out)

    def test_mismatched_relinker_result_is_never_installed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("prx", "sce_module"):
                (root / name).mkdir()
            elf, relinker, destination = root / "input.elf", root / "relinker", root / "play"
            elf.write_bytes(b"fixture")
            relinker.touch()
            args = ["recompile_guest", "--elf", str(elf), "--relinker", str(relinker),
                    "--modules", str(root), "--output", str(destination)]
            def relink(command, **kwargs):
                Path(command[-1]).write_bytes(b"different image")
            with patch.object(sys, "argv", args), patch.object(guest, "native_title"), \
                    patch.object(guest.subprocess, "run", side_effect=relink):
                with self.assertRaisesRegex(ValueError, "Saros.exe: got"):
                    guest.main()
            self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
