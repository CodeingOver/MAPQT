#!/usr/bin/env python3
"""Fast asset-only APK repacker for MAPQT (Project QT).

Takes an already-compiled MAPQT base APK (arm64-v8a), replaces `assets/pi.zip`
with freshly built MAPQT pipeline/resource assets, patches `android:versionCode`
and `android:versionName` in binary `AndroidManifest.xml` (AXML), strips old
v1 signature entries from `META-INF/`, and writes an unsigned APK ready for
`zipalign` + `apksigner`.

Requires no external dependencies (pure Python 3 standard library).
"""

from __future__ import annotations

import argparse
import io
import os
import struct
import zipfile
from pathlib import Path

RES_XML_TYPE = 0x0003
RES_STRING_POOL_TYPE = 0x0001
RES_XML_RESOURCE_MAP_TYPE = 0x0180
RES_XML_START_ELEMENT_TYPE = 0x0102

FLAG_SORTED = 1 << 0
FLAG_UTF8 = 1 << 8

ATTR_VERSION_CODE = 0x0101021B
ATTR_VERSION_NAME = 0x0101021C
TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10

SIGNATURE_SUFFIXES = (".sf", ".rsa", ".dsa", ".ec")


def _encode_utf8_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    return bytes([0x80 | ((n >> 8) & 0x7F), n & 0xFF])


def _encode_utf16_len(n: int) -> bytes:
    if n < 0x8000:
        return struct.pack("<H", n)
    return struct.pack("<HH", 0x8000 | ((n >> 16) & 0x7FFF), n & 0xFFFF)


def _encode_pool_string(text: str, is_utf8: bool) -> bytes:
    if is_utf8:
        utf8_bytes = text.encode("utf-8")
        # UTF-16 code-unit length followed by UTF-8 byte length, data, and NUL
        utf16_len = len(text.encode("utf-16le")) // 2
        return _encode_utf8_len(utf16_len) + _encode_utf8_len(len(utf8_bytes)) + utf8_bytes + b"\x00"
    utf16_bytes = text.encode("utf-16le")
    return _encode_utf16_len(len(utf16_bytes) // 2) + utf16_bytes + b"\x00\x00"


def _decode_string_pool(buf: bytes, off: int) -> tuple[list[str], int]:
    ctype, hsize, csize = struct.unpack_from("<HHI", buf, off)
    if ctype != RES_STRING_POOL_TYPE:
        raise RuntimeError(f"Expected ResStringPool (0x0001) at {off}, got {ctype:#x}")
    scount, _stcount, flags, sstart, _ststart = struct.unpack_from("<IIIII", buf, off + 8)
    is_utf8 = bool(flags & FLAG_UTF8)
    offsets = struct.unpack_from(f"<{scount}I", buf, off + hsize)
    base = off + sstart
    strings: list[str] = []
    for rel in offsets:
        p = base + rel
        if is_utf8:
            b = buf[p]
            p += 1
            if b & 0x80:
                p += 1
            blen = buf[p]
            p += 1
            if blen & 0x80:
                blen = ((blen & 0x7F) << 8) | buf[p]
                p += 1
            strings.append(buf[p : p + blen].decode("utf-8"))
        else:
            clen = struct.unpack_from("<H", buf, p)[0]
            p += 2
            if clen & 0x8000:
                clen = ((clen & 0x7FFF) << 16) | struct.unpack_from("<H", buf, p)[0]
                p += 2
            strings.append(buf[p : p + clen * 2].decode("utf-16le"))
    return strings, off + csize


def parse_manifest_version(axml: bytes) -> dict[str, object]:
    """Read package, versionCode, and versionName from binary AndroidManifest.xml."""
    ctype, hsize, csize = struct.unpack_from("<HHI", axml, 0)
    if ctype != RES_XML_TYPE or csize != len(axml):
        raise RuntimeError(f"Invalid AXML header: type={ctype:#x}, size={csize}, actual={len(axml)}")
    strings, pos = _decode_string_pool(axml, hsize)
    res_ids: list[int] = []
    info: dict[str, object] = {}
    while pos < len(axml):
        t, h, s = struct.unpack_from("<HHI", axml, pos)
        if s == 0:
            raise RuntimeError(f"Zero-sized chunk at offset {pos}")
        if t == RES_XML_RESOURCE_MAP_TYPE:
            res_ids = list(struct.unpack_from(f"<{(s - h) // 4}I", axml, pos + h))
        elif t == RES_XML_START_ELEMENT_TYPE:
            _ns, name_idx, attr_start, attr_size, attr_cnt = struct.unpack_from("<IIHHH", axml, pos + h)
            if name_idx < len(strings) and strings[name_idx] == "manifest":
                aoff = pos + h + attr_start
                for i in range(attr_cnt):
                    _ans, aname, araw, _tvs, _tvr, tvtype, tvdata = struct.unpack_from(
                        "<IIIHBBI", axml, aoff + i * attr_size
                    )
                    rid = res_ids[aname] if aname < len(res_ids) else 0
                    attr_name = strings[aname] if aname < len(strings) else ""
                    if rid == ATTR_VERSION_CODE and tvtype == TYPE_INT_DEC:
                        info["versionCode"] = tvdata
                    elif rid == ATTR_VERSION_NAME and tvtype == TYPE_STRING:
                        info["versionName"] = strings[tvdata]
                    elif attr_name == "package" and tvtype == TYPE_STRING:
                        info["package"] = strings[tvdata]
                break
        pos += s
    return info


def patch_manifest_version(axml: bytes, version_code: int, version_name: str) -> bytes:
    """Update android:versionCode and android:versionName in binary AndroidManifest.xml."""
    if not (1 <= version_code <= 0x7FFFFFFF):
        raise ValueError(f"versionCode out of 32-bit signed int range: {version_code}")
    if not version_name:
        raise ValueError("versionName must be non-empty")

    root_type, root_hsize, root_size = struct.unpack_from("<HHI", axml, 0)
    if root_type != RES_XML_TYPE or root_size != len(axml):
        raise RuntimeError(f"Invalid AXML root chunk: type={root_type:#x}, size={root_size}, actual={len(axml)}")

    # Parse ResStringPool right after the root header
    sp_off = root_hsize
    sp_type, sp_hsize, sp_size = struct.unpack_from("<HHI", axml, sp_off)
    if sp_type != RES_STRING_POOL_TYPE:
        raise RuntimeError(f"Expected ResStringPool at {sp_off}, got {sp_type:#x}")
    scount, stcount, flags, sstart, ststart = struct.unpack_from("<IIIII", axml, sp_off + 8)
    is_utf8 = bool(flags & FLAG_UTF8)
    new_flags = flags & ~FLAG_SORTED  # appending a string breaks sorted invariant if set

    str_offsets = list(struct.unpack_from(f"<{scount}I", axml, sp_off + sp_hsize))
    style_offsets = list(struct.unpack_from(f"<{stcount}I", axml, sp_off + sp_hsize + scount * 4))

    str_data_start = sp_off + sstart
    str_data_end = (sp_off + ststart) if (stcount > 0 and ststart > 0) else (sp_off + sp_size)
    old_str_data = axml[str_data_start:str_data_end]
    old_style_data = axml[str_data_end : sp_off + sp_size]

    # Append the new versionName string at index `new_str_idx = scount`
    new_str_idx = scount
    new_str_offsets = str_offsets + [len(old_str_data)]
    new_str_data = old_str_data + _encode_pool_string(version_name, is_utf8)
    # Pad string data to a 4-byte boundary (required by AOSP ResStringPool)
    pad = (-len(new_str_data)) % 4
    if pad:
        new_str_data += b"\x00" * pad

    new_scount = scount + 1
    new_sstart = sp_hsize + new_scount * 4 + stcount * 4
    new_ststart = (new_sstart + len(new_str_data)) if (stcount > 0 and ststart > 0) else 0
    new_sp_size = new_sstart + len(new_str_data) + len(old_style_data)
    if new_sp_size % 4 != 0:
        tail_pad = 4 - (new_sp_size % 4)
        old_style_data += b"\x00" * tail_pad
        new_sp_size += tail_pad

    new_sp_header = struct.pack(
        "<HHIIIIII",
        RES_STRING_POOL_TYPE,
        sp_hsize,
        new_sp_size,
        new_scount,
        stcount,
        new_flags,
        new_sstart,
        new_ststart,
    )
    # Preserve any extra bytes between standard 28-byte header and sp_hsize
    if sp_hsize > 28:
        new_sp_header += axml[sp_off + 28 : sp_off + sp_hsize]

    new_sp_chunk = (
        new_sp_header
        + struct.pack(f"<{new_scount}I", *new_str_offsets)
        + (struct.pack(f"<{stcount}I", *style_offsets) if stcount else b"")
        + new_str_data
        + old_style_data
    )
    assert len(new_sp_chunk) == new_sp_size

    # Splice the rebuilt string pool and patch <manifest> attributes in the tail
    tail = bytearray(axml[sp_off + sp_size :])
    strings, _ = _decode_string_pool(new_sp_chunk, 0)

    pos = 0
    res_ids: list[int] = []
    patched_code = False
    patched_name = False
    while pos < len(tail):
        t, h, s = struct.unpack_from("<HHI", tail, pos)
        if s == 0:
            raise RuntimeError(f"Zero-sized chunk in AXML tail at {pos}")
        if t == RES_XML_RESOURCE_MAP_TYPE:
            res_ids = list(struct.unpack_from(f"<{(s - h) // 4}I", tail, pos + h))
        elif t == RES_XML_START_ELEMENT_TYPE:
            _ns, name_idx, attr_start, attr_size, attr_cnt = struct.unpack_from("<IIHHH", tail, pos + h)
            if name_idx < len(strings) and strings[name_idx] == "manifest":
                aoff = pos + h + attr_start
                for i in range(attr_cnt):
                    entry_off = aoff + i * attr_size
                    _ans, aname, _araw, _tvs, _tvr, tvtype, _tvdata = struct.unpack_from(
                        "<IIIHBBI", tail, entry_off
                    )
                    rid = res_ids[aname] if aname < len(res_ids) else 0
                    if rid == ATTR_VERSION_CODE and tvtype == TYPE_INT_DEC:
                        struct.pack_into("<I", tail, entry_off + 16, version_code)
                        patched_code = True
                    elif rid == ATTR_VERSION_NAME and tvtype == TYPE_STRING:
                        struct.pack_into("<I", tail, entry_off + 8, new_str_idx)
                        struct.pack_into("<I", tail, entry_off + 16, new_str_idx)
                        patched_name = True
                break
        pos += s

    if not patched_code or not patched_name:
        raise RuntimeError(
            f"Failed to patch manifest attributes (versionCode={patched_code}, versionName={patched_name})"
        )

    new_total_size = root_hsize + len(new_sp_chunk) + len(tail)
    new_root_header = struct.pack("<HHI", root_type, root_hsize, new_total_size)
    if root_hsize > 8:
        new_root_header += axml[8:root_hsize]

    out = bytes(new_root_header + new_sp_chunk + tail)

    # Self-verify parsed manifest matches requested values
    verified = parse_manifest_version(out)
    if verified.get("versionCode") != version_code or verified.get("versionName") != version_name:
        raise RuntimeError(f"Manifest verification failed: got {verified}")
    return out


def build_pi_zip(assets_dir: Path) -> bytes:
    """Pack MAPQT install directory into assets/pi.zip matching android/pi-profile.yaml."""
    if not (assets_dir / "interface.json").is_file():
        raise RuntimeError(f"Missing interface.json in {assets_dir}")

    files: list[tuple[str, Path]] = []
    for top_name in ("interface.json", "LICENSE"):
        p = assets_dir / top_name
        if p.is_file():
            files.append((top_name, p))
    for top_dir in ("locales", "resource"):
        root = assets_dir / top_dir
        if not root.is_dir():
            raise RuntimeError(f"Missing required directory {root}")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__", ".venv", "node_modules"))
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = full.relative_to(assets_dir).as_posix()
                files.append((rel, full))

    files.sort(key=lambda item: item[0])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as pz:
        for rel, full in files:
            zi = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o100644 << 16
            pz.writestr(zi, full.read_bytes())
    return buf.getvalue()


def _is_v1_signature_entry(name: str) -> bool:
    if not name.startswith("META-INF/"):
        return False
    lower = name.lower()
    if lower == "meta-inf/manifest.mf":
        return True
    # Only top-level META-INF/*.SF, *.RSA, *.DSA, *.EC are APK v1 signatures
    return "/" not in name[len("META-INF/") :] and lower.endswith(SIGNATURE_SUFFIXES)


def repack_apk(
    base_apk: Path,
    assets_dir: Path,
    version_name: str,
    version_code: int,
    output_apk: Path,
) -> None:
    pi_zip_bytes = build_pi_zip(assets_dir)
    output_apk.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(base_apk, "r") as zin:
        old_manifest = zin.read("AndroidManifest.xml")
        old_info = parse_manifest_version(old_manifest)
        new_manifest = patch_manifest_version(old_manifest, version_code, version_name)
        new_info = parse_manifest_version(new_manifest)

        with zipfile.ZipFile(output_apk, "w") as zout:
            for item in zin.infolist():
                name = item.filename
                if _is_v1_signature_entry(name):
                    continue
                if name == "AndroidManifest.xml":
                    zi = zipfile.ZipInfo("AndroidManifest.xml", date_time=item.date_time)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.external_attr = item.external_attr
                    zout.writestr(zi, new_manifest)
                elif name == "assets/pi.zip":
                    zi = zipfile.ZipInfo("assets/pi.zip", date_time=(2026, 1, 1, 0, 0, 0))
                    zi.compress_type = zipfile.ZIP_STORED
                    zi.external_attr = item.external_attr
                    zout.writestr(zi, pi_zip_bytes)
                else:
                    raw = zin.read(name)
                    zi = zipfile.ZipInfo(name, date_time=item.date_time)
                    zi.compress_type = item.compress_type
                    zi.external_attr = item.external_attr
                    zi.create_system = item.create_system
                    zout.writestr(zi, raw, compress_type=item.compress_type)

    print(
        f"[ok] Repacked {base_apk.name} ({old_info.get('versionName')} / {old_info.get('versionCode')}) "
        f"-> {output_apk.name} ({new_info.get('versionName')} / {new_info.get('versionCode')}, "
        f"pi.zip={len(pi_zip_bytes):,} bytes)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fast MAPQT asset-only APK repacker")
    parser.add_argument("--base-apk", required=True, type=Path)
    parser.add_argument("--assets-dir", required=True, type=Path)
    parser.add_argument("--version-name", required=True)
    parser.add_argument("--version-code", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    repack_apk(args.base_apk, args.assets_dir, args.version_name, args.version_code, args.output)


if __name__ == "__main__":
    main()
