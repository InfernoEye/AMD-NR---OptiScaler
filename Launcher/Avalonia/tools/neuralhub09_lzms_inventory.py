#!/usr/bin/env python3
"""Offline, bounded decoder for the observed NeuralHub 0.9 LZMS buffers.
No game writes, no GPU execution, no proprietary binary redistribution.
"""
import ctypes as C
import struct
import hashlib
import argparse
from pathlib import Path

MAGIC = b"\x0a\x51\xe5\xc0"
LIMIT = 64 * 1024 * 1024

def decode(data, offset, lib):
    header, _, algorithm, total, block = struct.unpack_from("<HBBQQ", data, offset + 4)
    if header != 24 or algorithm != 5 or not 0 < block <= LIMIT or not 0 < total <= LIMIT:
        raise ValueError("unsupported header")
    ctx = C.c_void_p()
    if lib.wimlib_create_decompressor(3, block, C.byref(ctx)):
        raise ValueError("cannot create LZMS decoder")
    cursor = offset + header
    out = bytearray()
    try:
        while len(out) < total:
            expected = min(block, total - len(out))
            size, = struct.unpack_from("<I", data, cursor)
            cursor += 4
            if not 0 < size <= expected or cursor + size > len(data):
                raise ValueError("invalid chunk")
            src = data[cursor:cursor + size]
            cursor += size
            if size == expected:
                out.extend(src)
            else:
                dst = C.create_string_buffer(expected)
                if lib.wimlib_decompress(src, size, dst, expected, ctx):
                    raise ValueError("LZMS decoding failed")
                out.extend(dst.raw)
        return bytes(out), cursor
    finally:
        lib.wimlib_free_decompressor(ctx)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("host", type=Path)
    args = p.parse_args()
    data = args.host.read_bytes()
    if hashlib.sha256(data).hexdigest() != "2a45c7cd9714af30314997574237547f83d58f3b1f0c9bfcec48331f01b40c53":
        raise SystemExit("Unreviewed host checksum")
    lib = C.CDLL("libwim.so.15")
    lib.wimlib_create_decompressor.argtypes = [C.c_int,C.c_size_t,C.POINTER(C.c_void_p)]
    lib.wimlib_create_decompressor.restype = C.c_int
    lib.wimlib_decompress.argtypes = [C.c_void_p,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p]
    lib.wimlib_decompress.restype = C.c_int
    lib.wimlib_free_decompressor.argtypes = [C.c_void_p]
    lib.wimlib_free_decompressor.restype = None
    pos = count = 0
    while (pos := data.find(MAGIC, pos)) >= 0:
        output, end = decode(data, pos, lib)
        if len(output) < 64 or output[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H",output,18)[0] != 0xe0:
            raise SystemExit("Unexpected decoded object")
        print(hex(pos), "compressed", end-pos, "decoded", len(output), "sha256", hashlib.sha256(output).hexdigest())
        count += 1
        pos = end
    print("Decoded objects:", count)
    return 0 if count == 16 else 1

if __name__ == "__main__":
    raise SystemExit(main())
