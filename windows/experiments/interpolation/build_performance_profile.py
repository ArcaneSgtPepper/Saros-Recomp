"""Build the measured Saros performance profile from the local 1440p display overlay."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

ENTRY = "Guest/Config/PS5/PS5DeviceProfiles.ini"
INPUT = "d1027b46543044b962b5661dfc0c96c5a2c934822cc25adce6678f88bbebed8a"
LOW_INPUT = "a18ad81d5a27228884b7d08ee4df1bd7501630800600f9db0986be2dcdce9ad1"
LOW_SELECTABLE = "51a88440e906b92674883e3e219d1502c289fe4c62537d06997bf7a85aa7c13e"
PAKS = {
    "native-fxaa": "430e671e050ded1f5a6c3f32684f13f7ec3df14a940c9699aef764271c88a59f",
    "interpolation": "a74e247081009eeb51ab97e1af643504d38b53f99597364492c49381c2c8dfa8",
    "retail-interpolation": "512e87a78790f0a34b0dc4e35552372260188ff40a3ad84da22c7ba986ad4cac",
    "selectable": "283e8065dd5ac01dc1aaf2efcdc43b0902770204ff14980278dff6b676742af6",
}

NATIVE_PAKS = {
    "performance": "deaafc1b0ba811f5c51f753b76204fcfc2a2dc50f2dd8b069b13898dfe39663d",
    "reduced-detail": "9cce7becdc6b0171eb50dfc7b041b4e664e426325c70e7ad0400e490a0a27683",
}
REDUCED_GROUPS = {
    "sg.ViewDistanceQuality": "0", "sg.PostProcessQuality": "0", "sg.ShadingQuality": "0",
    "sg.FoliageQuality": "1", "sg.LandscapeQuality": "1",
}


def native_profile(data, reduced):
    start = data.index(b"[SarosNativeFXAA DeviceProfile]")
    end = data.index(b"\n[", start)
    edge = 32 if reduced else 4
    additions = (f"\n+CVars=r.Nanite.MaxPixelsPerEdge={edge}\n"
                 "\n+CVars=r.DynamicRes.OperationMode=2\n"
                 "+CVars=r.DynamicRes.MinScreenPercentage=100\n"
                 "+CVars=r.DynamicRes.MaxScreenPercentage=100\n"
                 "+CVars=r.ScreenPercentage=100\n"
                 "\n+CVars=r.RayTracing=0\n"
                 "\n+CVars=Hmq.VolFog.DownsampleShift=2\n"
                 "\n+CVars=Hmq.Reflections.Trace.Ssr.SampleCount=8\n"
                 "\n+CVars=r.VolumetricFog.GridPixelSize=32\n").encode("ascii")
    if reduced:
        for key, value in REDUCED_GROUPS.items():
            additions += f"\n+CVars={key}={value}\n".encode("ascii")
    return data[:end] + additions + data[end:]


def configure(data, mode, low=False):
    if hashlib.sha256(data).hexdigest() != (LOW_INPUT if low else INPUT):
        raise ValueError("Expected the display profile produced by windows/build_display_profile.py")
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    marker = b"[DeviceProfiles]"
    profiles = {"SarosPerformance": mode}
    if mode == "selectable":
        profiles = {
            "SarosPerformance": "standard", "SarosNativeFXAA": "native-fxaa",
            "SarosInterpolated": "interpolation", "SarosRetailInterpolation": "retail-interpolation",
        }
    registrations = [f"+DeviceProfileNameAndTypes={name},PS5".encode() for name in profiles]
    registered = data.replace(marker, newline.join([marker, *registrations]), 1)
    lines = []
    for name, variant in profiles.items():
        lines.extend((
            "", f"[{name} DeviceProfile]", "DeviceType=PS5", "BaseProfileName=PS5",
            "+CVars=Hmq.Reflections.Trace.RTMode=0", "+CVars=r.RDG.AsyncCompute=0",
        ))
        if variant == "native-fxaa":
            lines.append("+CVars=r.AntiAliasingMethod=1")
        if variant in ("interpolation", "retail-interpolation"):
            lines.append("+CVars=r.FidelityFX.FI.Enabled=1")
        if variant == "retail-interpolation":
            lines.extend((
                "+CVars=r.DynamicRes.OperationMode=2", "+CVars=r.DynamicRes.MinScreenPercentage=41.666",
                "+CVars=r.DynamicRes.MaxScreenPercentage=60", "+CVars=r.ScreenPercentage=60",
            ))
    return registered.rstrip(b"\r\n") + newline + newline.join(line.encode() for line in lines) + newline


def build(repak, source, destination, mode, *, low=False):
    if low and mode != "selectable":
        raise ValueError("The 720p launcher uses the selectable device profiles")
    expected = LOW_SELECTABLE if low else (PAKS | NATIVE_PAKS)[mode]
    if destination.exists():
        if hashlib.sha256(destination.read_bytes()).hexdigest() == expected:
            return
        raise FileExistsError(f"Another file occupies {destination}")
    data = subprocess.check_output([repak, "get", source, ENTRY])
    if mode in NATIVE_PAKS:
        profile = native_profile(configure(data, "selectable"), mode == "reduced-detail")
    else:
        profile = configure(data, mode, low)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        config = root / "src" / ENTRY
        config.parent.mkdir(parents=True)
        config.write_bytes(profile)
        pak = root / "profile.pak"
        subprocess.run([repak, "pack", "--version", "V11", "--mount-point", "../../../",
                        "--path-hash-seed", "0", root / "src", pak], check=True)
        if hashlib.sha256(pak.read_bytes()).hexdigest() != expected:
            raise ValueError("Packed output differs from the measured profile. Check the repak version.")
        if os.name == "nt":
            os.rename(pak, destination)
        else:
            os.link(pak, destination)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repak", type=Path, required=True)
    parser.add_argument("--display-profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=PAKS | NATIVE_PAKS, required=True)
    args = parser.parse_args()
    build(args.repak.resolve(strict=True), args.display_profile.resolve(strict=True), args.output.resolve(), args.mode)
    print(f"Verified {args.mode} profile at {args.output}")
