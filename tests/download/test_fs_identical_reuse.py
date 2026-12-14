"""Re-running a transfer must not duplicate a file that is already in place.

A Retry after a failed post-transfer hook replays the whole import. Before this
behaviour the fs helpers renamed every collision to `_N`, so the library ended up
with two byte-identical copies of the same book. These tests pin both sides:
identical content is reused, different content still gets a `_N` name.

Upstream's atomic_hardlink reuses an existing link to the same inode (see
tests/core/test_hardlink.py); copy and move compare content, so those two are
what the reuse tests below cover.
"""

from pathlib import Path

import pytest

from shelfmark.download.fs import atomic_copy, atomic_hardlink, atomic_move


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("transfer", [atomic_copy, atomic_move])
def test_identical_existing_file_is_reused(tmp_path, transfer):
    # The destination already holds the same bytes from an earlier import.
    src_dir = tmp_path / "src"
    lib = tmp_path / "lib"
    src_dir.mkdir()
    lib.mkdir()
    source = _write(src_dir / "Book.m4b", b"audio" * 1000)
    dest = _write(lib / "Book.m4b", b"audio" * 1000)

    result = transfer(source, dest)

    assert result == dest
    assert sorted(p.name for p in lib.iterdir()) == ["Book.m4b"]
    assert dest.read_bytes() == b"audio" * 1000
    # Only a move consumes its source; a copy keeps it for seeding.
    assert source.exists() is (transfer is not atomic_move)


@pytest.mark.parametrize("transfer", [atomic_copy, atomic_hardlink, atomic_move])
def test_same_size_different_content_still_gets_suffix(tmp_path, transfer):
    # Equal size is not enough: a byte difference must keep today's `_N` naming.
    src_dir = tmp_path / "src"
    lib = tmp_path / "lib"
    src_dir.mkdir()
    lib.mkdir()
    source = _write(src_dir / "Book.m4b", b"A" * 4096)
    dest = _write(lib / "Book.m4b", b"B" * 4096)

    result = transfer(source, dest)

    assert result == lib / "Book_1.m4b"
    assert result.read_bytes() == b"A" * 4096
    assert dest.read_bytes() == b"B" * 4096


@pytest.mark.parametrize("transfer", [atomic_copy, atomic_move])
def test_identical_file_found_at_suffixed_slot_is_reused(tmp_path, transfer):
    # Multi-file books whose template has no part number land at Name, Name_1, ...
    # A rerun must find each file's earlier slot instead of appending past the end.
    src_dir = tmp_path / "src"
    lib = tmp_path / "lib"
    src_dir.mkdir()
    lib.mkdir()
    _write(lib / "Book.mp3", b"part-one")
    _write(lib / "Book_1.mp3", b"part-two")
    source = _write(src_dir / "02.mp3", b"part-two")

    result = transfer(source, lib / "Book.mp3")

    assert result == lib / "Book_1.mp3"
    assert sorted(p.name for p in lib.iterdir()) == ["Book.mp3", "Book_1.mp3"]


def test_rerun_of_multifile_batch_adds_no_files(tmp_path):
    # Replays the reported duplicate: every part maps to the same name, imported twice.
    src_dir = tmp_path / "src"
    lib = tmp_path / "lib"
    src_dir.mkdir()
    lib.mkdir()
    sources = [_write(src_dir / f"{i:02}.mp3", f"part-{i}".encode()) for i in range(5)]

    first = [atomic_copy(s, lib / "Book.mp3") for s in sources]
    second = [atomic_copy(s, lib / "Book.mp3") for s in sources]

    assert second == first
    assert len(list(lib.iterdir())) == 5


@pytest.mark.parametrize("transfer", [atomic_copy, atomic_hardlink, atomic_move])
def test_second_delivery_of_the_same_book_changes_nothing(tmp_path, transfer):
    # Delivering a book that is already in the library, by any transfer mode, must
    # return the earlier path and leave exactly one intact copy behind.
    src_dir = tmp_path / "src"
    lib = tmp_path / "lib"
    src_dir.mkdir()
    lib.mkdir()
    data = b"audio" * 1000
    source = _write(src_dir / "Book.m4b", data)

    first = transfer(source, lib / "Book.m4b")
    if transfer is atomic_move:
        # A move consumed the source; the retry or re-download stages the same bytes again.
        _write(source, data)
    second = transfer(source, lib / "Book.m4b")

    assert second == first == lib / "Book.m4b"
    assert [p.name for p in lib.iterdir()] == ["Book.m4b"]
    assert first.read_bytes() == data
    assert source.exists() is (transfer is not atomic_move)
    if transfer is atomic_hardlink:
        assert first.stat().st_ino == source.stat().st_ino
        assert source.stat().st_nlink == 2


def test_empty_source_is_never_matched(tmp_path):
    # A zero-byte destination may be another writer's O_EXCL placeholder, not a finished file.
    source = _write(tmp_path / "src.txt", b"")
    dest = _write(tmp_path / "dest.txt", b"")

    assert atomic_copy(source, dest) == tmp_path / "dest_1.txt"


def test_move_into_delete_denied_dir_onto_itself_keeps_the_file(tmp_path, monkeypatch):
    # The copy+unlink fallback must not unlink a source that atomic_copy reused in place.
    import shelfmark.download.fs as fs

    path = _write(tmp_path / "Book.m4b", b"audio")
    monkeypatch.setattr(fs, "is_delete_denied", lambda _parent: True)

    assert atomic_move(path, path) == path
    assert path.read_bytes() == b"audio"


def test_move_never_unlinks_a_source_that_is_the_only_name_of_the_result(tmp_path, monkeypatch):
    # On a case-insensitive share `book.m4b` and `Book.m4b` are one entry, yet resolve()
    # keeps them distinct. Simulate that: both names resolve apart but stat to one inode.
    import shelfmark.download.fs as fs

    real = _write(tmp_path / "book.m4b", b"audio")
    alias = tmp_path / "Book.m4b"
    original_stat = Path.stat
    original_exists = Path.exists
    original_lstat = Path.lstat

    monkeypatch.setattr(
        Path, "stat", lambda self, **kw: original_stat(real if self == alias else self, **kw)
    )
    monkeypatch.setattr(Path, "lstat", lambda self: original_lstat(real if self == alias else self))
    monkeypatch.setattr(
        Path, "exists", lambda self, **kw: True if self == alias else original_exists(self, **kw)
    )

    assert fs.atomic_move(real, alias) == alias
    assert real.read_bytes() == b"audio"
