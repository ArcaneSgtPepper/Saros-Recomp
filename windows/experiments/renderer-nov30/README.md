# November 30 Windows performance profiles

The local development renderer was tested five times per profile on an RTX 5080 and Core i9-14900K. Each qualifying run covered two moving prologue routes at 2560 × 1440 internal and window-client resolution with frame generation off. FPS counts consecutive native frame intervals over 30 seconds per route, including stalls. Figures below are the per-profile medians across qualifying launches.

| Profile | Tight route | Wide route | Qualifying launches |
| --- | ---: | ---: | ---: |
| Performance | 89.74 FPS | 82.99 FPS | 5 of 5 |
| Fast | 99.05 FPS | 88.56 FPS | 3 of 5 |
| Fast · reduced detail | 107.46 FPS | 99.95 FPS | 4 of 5 |

One Fast run dropped a telemetry record and another stopped completing frames. One reduced-detail run crashed during wide movement. Two reduced-detail launches exceeded 100 FPS on both routes. All three profiles used a warmed cache. [All 15 trials](measurements.json)

## Portable build

The kit uses the November 30 renderer changes, including deferred readbacks, upload and synchronization changes, native visibility mesh shading, and the optional transient render-target refresh. The previous renderer remains available as Classic. The performance renderer retains the November 27 command-fetch and depth-clear checks. It applies a Zstandard patch to the matching translated visibility shader at runtime and verifies the resulting module. A fresh installation builds its own shader caches. The benchmark table describes the development binary. The [portable binary hashes](release-manifest.json) identify this separate build.

The corrected relinker handles leaf routines that create their frame pointer after an entry check. VideoOut also recognizes the corrected 1440p executable before reading the local display signatures. Both 1440p and 720p preserve their own conversion checks, including the 40 guest modules.

## Rebuild from the published sources

1. Extract the [v0.2.0 renderer source kit](https://github.com/portingpete/Saros-Recomp/releases/download/v0.2.0-windows-drop-in/Saros-Windows-Renderer-Source.zip). Verify it with `python -B verify_source.py`. Apply the [November 27 renderer patch](../renderer-nov27/renderer.patch), then this directory's [renderer patch](renderer.patch) inside its `source` directory. Apply [fixture.patch](fixture.patch) in the extracted kit root. For each patch use `git -c core.autocrlf=false apply --whitespace=nowarn <absolute-patch-path>`.
2. Use the base kit's documented LLVM-MinGW, CMake, Ninja, glslang and SPIR-V tools. Run its `build.py`, `check.py` and `check_shader.py` as described in the [renderer build instructions](../renderer-nov27/README.md#rebuild-the-experimental-source). Keep the resulting `build/kyty_gpu.prx` as the performance renderer.
3. Extract the [v0.2.0 host source kit](https://github.com/portingpete/Saros-Recomp/releases/download/v0.2.0-windows-drop-in/Saros-Windows-Host-Source.zip). Apply [videoout.patch](videoout.patch) in `sources/videoout-rebuild` and run its `build.py --compiler-bin <WinLibs-bin> --output <output-dir>`. Use that VideoOut module with the base host libraries.
4. Apply [relinker.patch](relinker.patch) to the [pinned AnyPS5 source](https://github.com/simnJS/AnyPS5/tree/35419f3c75ae73354fa551f52415cbd07c9c562c). Follow the [relinker build](../../README.md#build-the-relinker). With this relinker, pass `--updated-framing` to `recompile_guest.py` for manual conversion.
5. Follow the [Windows kit assembly instructions](../../drop_in/README.md#building-a-kit) and pass `--performance-renderer`. The [release manifest](release-manifest.json) records the published binary digests. If rebuilding with a different toolchain or path, use the hashes of your verified build outputs.

The portable renderer passed the ABI and shader-generation fixtures. The packaged launcher generated both 1440p profile overlays with the measured hashes, loaded a private prologue save through the GUI, applied the visibility shader patch in-game, and exited normally after the window closed.
