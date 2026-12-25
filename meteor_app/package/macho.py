"""Reads the head of Mac programs and libraries (Mach-O files), so that build_mac.py can prove on Windows what a Mac will need:
the processor, the oldest macOS, the libraries they load, and their signature.   python macho.py <file or folder> ...

Layout of a Mach-O file: a head (magic number, processor, number of load commands), the load commands, the data.  A "fat" file holds one
such file per processor.  The signature lies at the end of the file (load command LC_CODE_SIGNATURE): a list of blocks, one of which, the code
directory, holds the SHA-256 of every 4 or 16 kB of the file before it.  check_signature calculates these sums again.
"""
import hashlib
import struct
import sys
from pathlib import Path

ARM64, X86_64 = 0x0100000C, 0x01000007
KINDS = {2: "program", 6: "library", 8: "module"}            # MH_EXECUTE, MH_DYLIB, MH_BUNDLE
LOADS = {0xC: "load", 0x80000018: "weak", 0x8000001F: "reexport", 0x20: "lazy", 0x80000023: "upward"}
CD_MAGIC, SUPER = 0xFADE0C02, 0xFADE0CC0


def is_macho(b):
    return b[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xce\xfa\xed\xfe") and not (b[:4] == b"\xca\xfe\xba\xbe" and struct.unpack(">I", b[4:8])[0] > 20)


def slices(b):
    """[(processor, first byte, size)]: one entry per processor."""
    if b[:4] == b"\xcf\xfa\xed\xfe":
        return [(struct.unpack_from("<I", b, 4)[0], 0, len(b))]
    n, big = struct.unpack_from(">I", b, 4)[0], b[:4] == b"\xca\xfe\xba\xbf"
    f, k = (">IIQQII", 32) if big else (">IIIII", 20)
    return [(v[0], v[2], v[3]) for v in (struct.unpack_from(f, b, 8 + k * i) for i in range(n))]


def ver(v):
    return (v >> 16, v >> 8 & 255, v & 255)


def info(b):
    """What one Mach-O file (one processor) says about itself."""
    magic, cpu, sub, kind, ncmd, _, flags = struct.unpack_from("<7I", b)
    assert magic == 0xFEEDFACF, "not a 64-bit Mach-O file"
    d = dict(cpu=cpu, kind=KINDS.get(kind, kind), id=None, libs=[], rpaths=[], minos=None, sdk=None, sig=None, sections={}, entry=None, flags=flags)
    at = 32
    text = lambda o: b[at + o:b.index(b"\0", at + o)].decode("utf-8")
    for _ in range(ncmd):
        cmd, size = struct.unpack_from("<II", b, at)
        if cmd in LOADS:
            d["libs"].append((text(struct.unpack_from("<I", b, at + 8)[0]), LOADS[cmd]))
        elif cmd == 0xD:
            d["id"] = text(struct.unpack_from("<I", b, at + 8)[0])
        elif cmd == 0x8000001C:
            d["rpaths"].append(text(struct.unpack_from("<I", b, at + 8)[0]))
        elif cmd == 0x32:                                                     # LC_BUILD_VERSION
            d["platform"], m, s = struct.unpack_from("<III", b, at + 8)
            d["minos"], d["sdk"] = ver(m), ver(s)
        elif cmd == 0x24:                                                     # LC_VERSION_MIN_MACOSX
            m, s = struct.unpack_from("<II", b, at + 8)
            d["minos"], d["sdk"], d["platform"] = ver(m), ver(s), 1
        elif cmd == 0x1D:
            d["sig"] = struct.unpack_from("<II", b, at + 8)
        elif cmd == 0x80000028:
            d["entry"] = struct.unpack_from("<Q", b, at + 8)[0]
        elif cmd == 0x19:
            seg = b[at + 8:at + 24].rstrip(b"\0").decode()
            for i in range(struct.unpack_from("<I", b, at + 64)[0]):
                q = at + 72 + 80 * i
                d["sections"][seg + "," + b[q:q + 16].rstrip(b"\0").decode()] = struct.unpack_from("<QI", b, q + 40)
        at += size
    return d


def signature(b, d=None):
    """The signature blocks of one Mach-O file: {type: bytes}; {} without a signature."""
    d = d or info(b)
    if not d["sig"]:
        return {}
    s = b[d["sig"][0]:d["sig"][0] + d["sig"][1]]
    magic, _, n = struct.unpack_from(">III", s)
    assert magic == SUPER, "damaged signature"
    out = {}
    for i in range(n):
        typ, off = struct.unpack_from(">II", s, 12 + 8 * i)
        out[typ] = s[off:off + struct.unpack_from(">I", s, off + 4)[0]]
    return out


def code_directory(c):
    """The fields of a code directory block."""
    magic, length, version, flags, hash_at, ident_at, n_special, n_code, limit, hsize, htype, _, page = struct.unpack_from(">9I4B", c)
    assert magic == CD_MAGIC and htype == 2 and hsize == 32, "not a SHA-256 code directory"
    text = lambda o: c[o:c.index(b"\0", o)].decode("utf-8")
    team = struct.unpack_from(">I", c, 48)[0] if version >= 0x20200 else 0
    if version >= 0x20300 and struct.unpack_from(">Q", c, 56)[0]:
        limit = struct.unpack_from(">Q", c, 56)[0]
    return dict(version=version, flags=flags, ident=text(ident_at), n_special=n_special, limit=limit, page=1 << page, team=text(team) if team else "",
                code=[c[hash_at + 32 * i:hash_at + 32 * i + 32] for i in range(n_code)],
                special={i: c[hash_at - 32 * i:hash_at - 32 * i + 32] for i in range(1, n_special + 1)}, adhoc=bool(flags & 2), linker=bool(flags & 0x20000))


def check_signature(b, d=None, special=None):
    """'' if every sum in the signature fits the file, else what is wrong.  special: {1: Info.plist bytes, 3: CodeResources bytes} of a bundle."""
    d = d or info(b)
    s = signature(b, d)
    if not s:
        return "no signature"
    dirs = [c for t, c in s.items() if c[:4] == struct.pack(">I", CD_MAGIC) and c[37] == 2]
    if not dirs:
        return "no SHA-256 code directory"
    for c in dirs:
        v = code_directory(c)
        if v["limit"] != d["sig"][0]:
            return f"the signature covers {v['limit']} bytes, not {d['sig'][0]}"
        if len(v["code"]) != -(-v["limit"] // v["page"]):
            return "wrong number of pages"
        for i, h in enumerate(v["code"]):
            if hashlib.sha256(b[i * v["page"]:min((i + 1) * v["page"], v["limit"])]).digest() != h:
                return f"page {i} was changed after signing"
        have = {2: s.get(2), 5: s.get(5), 7: s.get(7)} | (special or {})      # 1 Info.plist, 2 requirements, 3 CodeResources, 5 and 7 entitlements
        for i, h in v["special"].items():
            want = hashlib.sha256(have[i]).digest() if have.get(i) else bytes(32)
            if h != want and not (i in (1, 3) and special is None):
                return f"block {i} does not fit its sum"
    return ""


def main():
    for a in sys.argv[1:]:
        for f in sorted(Path(a).rglob("*")) if Path(a).is_dir() else [Path(a)]:
            b = f.read_bytes() if f.is_file() else b""
            if not is_macho(b):
                continue
            for cpu, at, n in slices(b):
                s = b[at:at + n]
                d = info(s)
                c = [code_directory(c) for c in signature(s, d).values() if c[:4] == struct.pack(">I", CD_MAGIC) and c[37] == 2]
                print(f, {ARM64: "arm64", X86_64: "x86_64"}.get(cpu, hex(cpu)), d["kind"], "macOS", ".".join(map(str, d["minos"] or ())), "sdk", d["sdk"], "signature:", check_signature(s, d) or "fits",
                      [(x["ident"], hex(x["flags"]), hex(x["version"]), x["page"]) for x in c], "\n    id", d["id"], "\n    rpaths", d["rpaths"], "\n    " + "\n    ".join(map(str, d["libs"])))


if __name__ == "__main__":
    main()
