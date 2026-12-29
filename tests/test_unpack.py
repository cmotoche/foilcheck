from __future__ import annotations

import base64
import bz2
import gzip
import io
import lzma
import tarfile
import zipfile
import zlib

import pytest

from foilcheck.unpack import unpack

SECRET = b"the price was 3.4182 in the old list\n"


def zipped(name: str, content: bytes) -> bytes:
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return file.getvalue()


def tarred(name: str, content: bytes) -> bytes:
    file = io.BytesIO()
    with tarfile.open(fileobj=file, mode="w:gz") as archive:
        link = tarfile.TarInfo("a/link")
        link.type, link.linkname = tarfile.SYMTYPE, "nowhere"
        archive.addfile(link)
        entry = tarfile.TarInfo(name)
        entry.size = len(content)
        archive.addfile(entry, io.BytesIO(content))
    return file.getvalue()


@pytest.mark.parametrize(
    ("content", "where"),
    [
        (gzip.compress(SECRET), "x > unzipped"),
        (bz2.compress(SECRET), "x > unzipped"),
        (lzma.compress(SECRET), "x > unzipped"),
        (zipped("a.txt", SECRET), "x > a.txt"),
        (tarred("a/b.txt", SECRET), "x > unzipped > a/b.txt"),
        (b"token = '" + base64.b64encode(SECRET) + b"'", "x > base64 text 1"),
        (zipped("a.gz", gzip.compress(SECRET)), "x > a.gz > unzipped"),
    ],
    ids=["gzip", "bzip2", "xz", "zip", "tar.gz", "base64", "gzip in zip"],
)
def test_what_is_inside_is_found(content, where):
    assert (where, SECRET) in list(unpack("x", content))


@pytest.mark.parametrize(
    "content",
    [
        b"PK\x03\x04 broken",
        b"\x1f\x8b broken",
        b"\x89PNG\r\n\x1a\n" + zlib.compress(b"pixels"),
        b"plain",
        b"",
    ],
    ids=["broken zip", "broken gzip", "picture", "text", "empty"],
)
def test_other_files_stay_as_they_are(content):
    assert list(unpack("x", content)) == [("x", content)]


def test_a_closed_file_does_not_hide_the_others():
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        for name in ("closed.txt", "open.txt"):
            archive.writestr(name, SECRET)
        archive.getinfo("closed.txt").flag_bits |= 1  # it needs a password
    assert [where for where, _ in unpack("x", file.getvalue())] == ["x", "x > open.txt"]
