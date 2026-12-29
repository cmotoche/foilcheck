"""Open archives, compressed files and base64 text, to see what is inside."""

from __future__ import annotations

import base64
import binascii
import bz2
import gzip
import io
import json
import lzma
import re
import tarfile
import zipfile
import zlib
from collections.abc import Iterator

_BASE64 = re.compile(rb"[A-Za-z0-9+/]{24,}={0,2}")
_ZLIB = re.compile(rb"\x78[\x01\x5e\x9c\xda]")  # inside PDF, git, MATLAB and HDF5 files
_PNG = b"\x89PNG"  # its pixels are compressed in the same way, and hold no text
MAX_PART = 50_000_000  # bytes


def unpack(path: str, content: bytes, depth: int = 3) -> Iterator[tuple[str, bytes]]:
    """A file and everything inside it, each with a path such as `a.zip > b.csv`."""
    yield path, content
    if depth == 0:
        return
    try:
        inner = [*_archived(content), *_encoded(content)]
    except (OSError, EOFError, KeyError, TypeError, ValueError, RuntimeError, zlib.error,
            lzma.LZMAError, zipfile.BadZipFile, tarfile.TarError):  # fmt: skip
        return  # it only looked like an archive, or it is protected
    for name, data in inner:
        yield from unpack(f"{path} > {name}", data, depth - 1)


def _archived(content: bytes) -> Iterator[tuple[str, bytes]]:
    if content.startswith(b"\x1f\x8b"):
        yield "unzipped", gzip.decompress(content)
    elif content.startswith(b"BZh"):
        yield "unzipped", bz2.decompress(content)
    elif content.startswith(b"\xfd7zXZ\0"):
        yield "unzipped", lzma.decompress(content)
    elif content.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for name in archive.namelist():
                try:
                    yield name, archive.read(name)
                except (RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
                    continue  # one closed file does not hide the others
    elif content[257:262] == b"ustar":
        with tarfile.open(fileobj=io.BytesIO(content)) as archive:
            for member in archive:
                # A link has no content of its own, and may lead out of the archive.
                if member.isreg() and (file := archive.extractfile(member)):
                    yield member.name, file.read()
    elif content.lstrip()[:1] == b"{" and b'"cell_type"' in content:  # a Jupyter notebook
        cells = json.loads(content)["cells"]
        yield "cells", "\n".join("".join(cell["source"]) for cell in cells).encode()
    elif not content.startswith(_PNG):
        yield from _streams(content)


def _streams(content: bytes) -> Iterator[tuple[str, bytes]]:
    """Compressed parts of a file in no archive format: git objects, PDF pages, MATLAB files."""
    view, start, number = memoryview(content), 0, 0
    while match := _ZLIB.search(content, start):
        start, at, size = match.end(), match.start(), 0
        stream, parts = zlib.decompressobj(), []
        try:
            while not stream.eof and at < len(content) and size < MAX_PART:
                parts.append(stream.decompress(view[at : at + 65536]))
                size, at = size + len(parts[-1]), at + 65536
        except zlib.error:
            continue
        if stream.eof:
            start, number = min(at, len(content)) - len(stream.unused_data), number + 1
            yield f"compressed part {number}", b"".join(parts)


def _encoded(content: bytes) -> Iterator[tuple[str, bytes]]:
    if b"\0" in content[:8192]:
        return
    for number, match in enumerate(_BASE64.finditer(content), start=1):
        try:
            decoded = base64.b64decode(match[0], validate=True)
        except binascii.Error:
            continue
        if decoded.isascii():  # otherwise it was a hash or a long word
            yield f"base64 text {number}", decoded
