# Saros on Windows

Open **Play Saros.exe** to choose the game folder or archive, gameplay profile, resolution, display mode and controls. The same window prepares the installation, verifies files and resumes play. [Windows launcher guide](windows/drop_in/README.md)

[![Saros prologue gameplay showing the character running in circles while the camera turns](media/prologue.gif)](https://portingpete.github.io/Saros-Recomp/)

[Watch the prologue recording and see the latest movement benchmark](https://portingpete.github.io/Saros-Recomp/).

This project tracks a Windows recompile using [AnyPS5](https://github.com/boykopovar/AnyPS5). The target is 120 FPS at a native render resolution of 2560 × 1440. Terra measures two 30-second prologue routes with simultaneous character movement and camera rotation. Each 10 FPS gain in their combined average gets a new recording and benchmark entry.

The benchmark runner reads the last published average from GitHub and checks the next 10 FPS gain or the final 120 FPS target. It counts completed game frames over the total time for both routes and checks the engine frame rate, internal render scale and clean exit. When a run qualifies, Terra reviews images from both routes and the new gameplay recording for visible movement and complete scenery. An accepted run publishes the recording and benchmark entry together.

## Play on Windows

1. Extract the entire [Windows release candidate](https://github.com/ArcaneSgtPepper/Saros-Recomp/releases/download/v0.4.0-rc1/Saros-Windows.zip). For the fastest setup, use the same NTFS drive as your game.
2. Open **Play Saros.exe**. Choose the folder containing `eboot.bin` or select your `.zar` archive. Use your decrypted PPSA07631 version 01.000.000. Dragging game files onto the launcher preselects them.
3. Choose **Performance**, **Fast**, **Fast · reduced detail**, or **Classic**, then click **Play**. At 720p the launcher selects Classic. Hold **Enter** on the first two welcome screens and use **WASD** to move.

The kit builds 41 Windows images from your game files. Saves live under `play/_sd` in the selected installation. To resume a prior drop-in installation, choose its folder containing `source.json` under **Installation and saves**. [Archive requirements](windows/drop_in/README.md) · [Previous stable download](https://github.com/portingpete/Saros-Recomp/releases/tag/v0.3.0-windows-drop-in)

## Native 1440p benchmarks

On November 30, the development renderer averaged **103.5 FPS** across both moving routes in Fast with reduced detail (4 of 5 qualifying launches), **93.5 FPS** in Fast (3 of 5), and **86.1 FPS** in Performance (5 of 5). Each average divides completed native frames by elapsed time across all qualifying route windows at 1440p with frame generation off. The portable renderer is a separate build. [Per-run results and build instructions](windows/experiments/renderer-nov30/README.md)

On November 27, the experimental x28 renderer averaged **63.21 completed flips per second** across three pairs of moving prologue routes, compared with **53.54** for the interleaved control. The wide route averaged **57.27 FPS** on x28. Both configurations skipped some compute dispatches, so image equivalence remains unverified. [November 27 results and renderer source](windows/experiments/renderer-nov27/README.md)

The v0.2.0 drop-in release averaged **33.57 in-game FPS** on the route-warmed run. The tight route reached **40.98 FPS** and the wide route **26.16 FPS**. The first pass with only the prologue cache averaged **26.23 FPS**. The wide runs followed different paths, and eight compute pipeline stalls of at least 100 ms overlapped 7.43 seconds of the warm wide run. [Release timings](windows/drop_in/release-benchmark.json) · [Six gameplay frames](media/drop-in-routes.jpg)

The earlier benchmark renderer averaged **41.02 FPS**, then **38.51 FPS** on a repeat. Its independently built counterpart averaged **39.76 FPS** with a warm cache. Those results cover two moving prologue routes at 100% internal scale, with FXAA enabled and frame generation disabled. The drop-in release uses a different renderer. [Route timings and renderer hashes](windows/experiments/native-uploads/measurements.json) · [Original v0.1.0 source kit](https://github.com/portingpete/Saros-Recomp/releases/tag/v0.1.0-native-1440p)

## Other rendering experiments

A separate frame-interpolation experiment produced 66.16 completed flips per second at native 1440p while the game advanced 33.11 frames per second. The benchmark includes both moving routes, six consecutive swapchain images and the renderer source changes. [Interpolation results and build instructions](windows/experiments/interpolation/README.md)

The Windows optical-flow build at 2560 × 1440 reached 122.04 and 123.15 driver-reported scanouts per second on the two moving routes. The game engine advanced at 29.80 and 29.91 FPS with five generated images per original frame. Repeating those routes with the same build produced 114.79 and 109.58 refresh-separated scanouts per second. [Display timing, source patch and launcher](windows/experiments/optical-flow/README.md)

The Windows build scripts reproduce the executable, all 40 guest modules and the native display configuration from your local game files. The 30.96 FPS milestone includes its measured settings and a launcher for an assembled installation.

[Build and launch instructions](windows/README.md) · [Measured milestones](benchmarks.json) · [Movement video](media/prologue.mp4)
