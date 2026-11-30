# Windows drop-in launcher

Extract the assembled kit and drop a Saros folder, its `eboot.bin`, or a `.zar` onto **Play Saros.exe**. Double-click to open the Windows GUI. Select your game, installation and saves folder, resolution, gameplay profile, display mode and camera input. Click **Play** to start or resume. **Prepare files** builds the installation and **Verify / repair** checks it. The window remembers these choices. Use a decrypted dump of PPSA07631 version 01.000.000. The launcher generates the Windows guest and display overlays from that input. It stores the prepared game, saves and logs in **Saros Windows** by default.

The launcher supports drag-and-drop and these arguments.

```text
Play Saros.exe [game folder, eboot.bin or .zar]
Play Saros.exe --gui
Play Saros.exe --game PATH --profile fast
Play Saros.exe --game PATH --profile reduced-detail
Play Saros.exe --game PATH [--build-dir PATH] [--fullscreen | --windowed]
Play Saros.exe --game PATH --prepare-only
Play Saros.exe --game PATH --check
Play Saros.exe --game "D:\Games\Saros" --in-place --preset 720p60 --aim controller
Play Saros.exe --game "E:\Games\Saros.zar" --fullscreen
```

On a single NTFS volume, the launcher hard-links large content files. On different volumes the default folder setup copies them. Use `--in-place` to link the original files, including across volumes. Cross-volume links require Windows Developer Mode or the symbolic-link privilege. The launcher writes the generated Windows images, project descriptor (if missing), command line, profile overlays and saves into its workspace.

Edit `display.ini` beside **Play Saros.exe** to choose `1440p120` or `720p60`, and `windowed` or `borderless`. The latter uses the current Windows desktop mode. Changing the preset rebuilds the title and the two overlays. The lower preset requests a 1280 × 720 game output, 60 Hz guest vblank and a 60 FPS cap. In the same file, set `aim = controller` to stop automatic mouse capture from overriding the physical right stick. Command-line options override these settings for one launch.

### Gameplay profiles

| Profile | Behavior |
| --- | --- |
| Performance | Default at 1440p. Native FXAA, ray tracing disabled and standard performance detail. |
| Fast | Adds the transient render-target refresh optimization at the same detail settings. |
| Fast � reduced detail | Adds coarser Nanite geometry and lower scene detail. |
| Classic | Uses the earlier renderer and display profile. Available at both resolutions and selected automatically at 720p. |

Switching profiles within one installation keeps the saves. Each renderer builds its shader cache during play. The CLI accepts `--profile auto|performance|fast|reduced-detail|classic`. [Native movement measurements](../experiments/renderer-nov30/README.md)

### ZArchive

Drop a ZArchive on the executable, put it in **Game Files**, or pass it to `--game`. The archive must contain the decrypted title at its root or inside `app0`. The launcher mounts it read-only for preparation and play. Original assets are linked into the workspace and read from the compressed archive on demand. Keep the archive at the selected path. This mode requires a local NTFS workspace, permission to create symbolic links, the x64 .NET 10 runtime, Dokan 2, and `tools/SimpleXisoDrive.exe` from the 1.6.0 Windows x64 ZIP. [SimpleXisoDrive 1.6.0](https://github.com/purelogiccode/SimpleXisoDrive/releases/tag/release_1.6.0) · [Dokan](https://github.com/dokan-dev/dokany/releases) · [.NET 10 runtime](https://dotnet.microsoft.com/download/dotnet/10.0)

### Identifying a dump

The reference PPSA07631 01.000.000 decrypted SELF has SHA-256 `e718e782207d811f18bf5b667e3f25dfc28f45e7a00e1392bf21eee254879b3b`. The bundled `tools/unwrap_self.py` reconstructs a 191,497,732-byte ELF with SHA-256 `7340d93dc9e90a3590c00c49c73b2f26373696b29afa214aeb6fffd80e7afc24`. The reference records identify the input bytes and conversion tool. The original console extraction method is undocumented.

The launcher also recognizes the reconstructed hash reported in issue #4 (`36f8db0dc070701b46d8b7a72af97f94c08005de7991442bdde52afacf581049`) and alternative layouts with matching ELF identity and program segments. A whole-file hash covers headers and padding as well as game code. The two matching display instructions alone cannot establish the cause of the reported difference. The launcher checks the instructions and accepts the build only if the generated executable and all 40 modules match the reference SHA-256 values for the selected preset. A mismatch reports filenames and hashes that can be shared without uploading game files. [Issue #4](https://github.com/portingpete/Saros-Recomp/issues/4)

## Building a kit

The packaging script accepts a manifest with flat host library filenames and their SHA-256 digests under `files`, a digest under `relinker_sha256`, and optional per-game launch variables under `environment`. Use the host and renderer notices for the particular binaries being assembled. Corresponding-source archives and their build instructions belong alongside the release. Pass the rebuilt November 30 renderer with `--performance-renderer`. For the corrected relinker use `"guest_framing": "late-frame-pointer"` in the JSON manifest and supply the new `relinker_sha256`. [Release-candidate source and build notes](../experiments/renderer-nov30/README.md) The v0.1.0 release contains the original developer kit.

The assembler checks the pinned Python, pywin32 and repak archives and the original LF-encoded unwrap script before extraction. Pass `--xiso release_1.6.0_win-x64.zip` to include the verified mount helper and its license. The assembler compiles the Windows entry point with MinGW and checks imports using the embedded interpreter.

| Packaging input | Source |
| --- | --- |
| Windows x64 embedded Python 3.13.17 | [Python embeddable ZIP](https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip) |
| pywin32 311, cp313, win_amd64 | [pywin32 release files](https://pypi.org/project/pywin32/311/#files) |
| repak CLI v0.2.3, x86_64 Windows MSVC | [repak release](https://github.com/trumank/repak/releases/tag/v0.2.3) |
| AnyPS5 unwrap script | [Pinned source](https://github.com/simnJS/AnyPS5/blob/35419f3c75ae73354fa551f52415cbd07c9c562c/tools/unwrap_self.py) |

```powershell
python windows/drop_in/assemble.py --help
```

Run the launcher regressions with the kit's `tools/python/python.exe -I -B windows/drop_in/test_compatibility.py` from this checkout. To include the two-mount archive test, set `SAROS_TEST_KIT` to the assembled kit and `ZARCHIVE_EXE` to the Exzap ZArchive writer.
