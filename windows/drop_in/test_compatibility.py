"""Windows launcher regression checks using small, locally generated fixtures."""
import hashlib
import json
import os
from pathlib import Path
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
            for _ in range(2):
                with play.mounted_archive(archive, workspace, tools) as mounted:
                    play.stage_assets(mounted, app, True, False)
                    self.assertTrue((app / pak).is_symlink())
                    with (app / pak).open("rb") as stream:
                        stream.seek(65530)
                        self.assertEqual(stream.read(32), data[65530:65562])
                self.assertFalse(os.path.lexists(workspace / "archive-view"))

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
