"""Recompile a locally supplied Saros ELF and its 40 guest modules for Windows."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

CLEAN_ELF = "7340d93dc9e90a3590c00c49c73b2f26373696b29afa214aeb6fffd80e7afc24"
NATIVE_ELF = "2bf0b49a214223c949c37c9743c6a75003c079b4701b1b7c21a4928b9cea0d6c"
REPORTED_ELF = "36f8db0dc070701b46d8b7a72af97f94c08005de7991442bdde52afacf581049"
LOW_ELF = "a8b980effdef4d2c223fd5f0aa3de8b5a6da1f936e4a94d74ad15b00dde20306"
LOW_EXE = "87b865670071270b131b9521eb1424f2519f7f64cdf411dd816d7e265a6652a3"
REFERENCE_SEGMENTS = "f1c6737687d32e342c35cbdb6162afeec3ae6893845f9435fb241938dfafa006"


FRAMED_EXE = "6a87f5e2031b16683217cf7eb8d1fc3a659385f884de096373f29b02a393cffa"
FRAMED_LOW_EXE = "b9de51eb68ef5909e15c1e9a1a37b9128299bcac22adef2787b72c16037487ac"


def guest_manifest(low=False, updated_framing=False):
    expected = json.loads(Path(__file__).with_name("guest-files.json").read_text(encoding="utf-8"))
    if updated_framing:
        expected["Saros.exe"] = FRAMED_LOW_EXE if low else FRAMED_EXE
    elif low:
        expected["Saros.exe"] = LOW_EXE
    return expected


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def program_segments(image):
    if len(image) < 64 or image[:6] != b"\x7fELF\x02\x01":
        raise ValueError("Expected a little-endian ELF64 title")
    table = struct.unpack_from("<Q", image, 32)[0]
    stride, count = struct.unpack_from("<HH", image, 54)
    if stride != 56 or count != 14 or table + stride * count > len(image):
        raise ValueError("Unexpected Saros ELF program header table")
    segments = list(struct.iter_unpack("<IIQQQQQQ", image[table:table + stride * count]))
    if any(offset + size > len(image) for _, _, offset, _, _, size, _, _ in segments):
        raise ValueError("A Saros ELF segment extends past the end of the file")
    return segments


def segment_hash(image, segments):
    # Hash ELF identity, entry point, flags, program headers and their payloads.
    # Reconstruction may relocate segments or change unused file padding.
    h = hashlib.sha256(image[:32])
    h.update(image[48:52])
    view = memoryview(image)
    for kind, flags, offset, va, pa, size, memory, align in segments:
        h.update(struct.pack("<IIQQQQQ", kind, flags, va, pa, size, memory, align))
        h.update(view[offset:offset + size])
    return h.hexdigest()


def native_title(elf, output, low=False):
    image = bytearray(elf.read_bytes())
    original = hashlib.sha256(image).hexdigest()
    segments = program_segments(image)
    reference = original in (CLEAN_ELF, NATIVE_ELF)
    if not reference and original != REPORTED_ELF and segment_hash(image, segments) != REFERENCE_SEGMENTS:
        raise ValueError(f"Unrecognized Saros ELF SHA-256 {original}")
    if original != NATIVE_ELF or low:
        before = (2560, 1440) if original == NATIVE_ELF else (3840, 2160)
        after = (1280, 720) if low else (2560, 1440)
        for va, old, new in zip((0x20AEEE6, 0x20AEF07), before, after):
            matches = [s for s in segments if s[0] == 1 and s[3] <= va and va + 7 <= s[3] + s[5]]
            if len(matches) != 1:
                raise ValueError(f"Invalid segment for display initializer at {va:#x}")
            offset = matches[0][2] + va - matches[0][3]
            if image[offset:offset + 7] != bytes.fromhex("41c707") + struct.pack("<I", old):
                raise ValueError(f"Unexpected display initializer at {va:#x}")
            struct.pack_into("<I", image, offset + 3, new)
    # Reconstruction can differ in bytes the relinker doesn't use. For the
    # reported dump, equivalence is established by the final 41 output hashes.
    if reference and hashlib.sha256(image).hexdigest() != (LOW_ELF if low else NATIVE_ELF):
        raise ValueError("The patched title does not match the reference input")
    output.write_bytes(image)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relinker", type=Path, required=True, help="Path to the Windows AnyPS5 relinker.exe")
    parser.add_argument("--elf", type=Path, required=True, help="Decoded ELF for PPSA07631, version 01.000.000")
    parser.add_argument("--updated-framing", action="store_true", help="Verify output of the late-frame-pointer relinker")
    parser.add_argument("--720p", dest="low", action="store_true", help="Build the 1280 by 720 title")
    parser.add_argument("--modules", type=Path, required=True, help="Directory containing decoded prx/ and sce_module/")
    parser.add_argument("--output", type=Path, required=True, help="New directory for the verified Windows guest images")
    args = parser.parse_args()
    dest = args.output.resolve()
    if dest.exists() or not dest.parent.is_dir():
        parser.error("--output must name a new directory beneath an existing parent")
    modules = args.modules.resolve(strict=True)
    for name in ("prx", "sce_module"):
        if not (modules / name).is_dir():
            parser.error(f"Missing module directory {modules / name}")
    expected = guest_manifest(args.low, args.updated_framing)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="saros-build-") as temporary:
        work = Path(temporary)
        title = work / "Saros.elf"
        native_title(args.elf, title, args.low)
        images = work / "images"
        images.mkdir()
        subprocess.run([str(args.relinker.resolve(strict=True)), "--windows", "--to-intel", "--frame-red-zone",
                        "--sce-module-path", str(modules), str(title), str(images / "Saros.exe")],
                       cwd=work, check=True)
        actual = {p.relative_to(images).as_posix(): file_hash(p) for p in images.rglob("*") if p.is_file()}
        if actual != expected:
            changes = [f"{path}: got {actual.get(path, 'missing')}, expected {expected.get(path, 'absent')}"
                       for path in sorted(actual.keys() | expected.keys()) if actual.get(path) != expected.get(path)]
            raise ValueError("The relinker produced different Windows images. Input ELF SHA-256 "
                             + file_hash(args.elf) + "\n" + "\n".join(changes))
        images.rename(dest)
    print(f"Verified {len(expected)} Windows images in {dest}")


if __name__ == "__main__":
    main()
