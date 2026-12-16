from __future__ import annotations

from pathlib import Path

import pytest

from gridpulse.storage import LocalStorage, MemoryStorage, StorageError


@pytest.mark.parametrize("bad", ["", "/abs/key", "a/../../etc/passwd", "dir/"])
def test_key_validation(tmp_path: Path, bad: str) -> None:
    for store in (LocalStorage(tmp_path), MemoryStorage()):
        with pytest.raises(StorageError):
            store.write(bad, b"x")


def test_local_overwrite_is_atomic_and_listable(tmp_path: Path) -> None:
    s = LocalStorage(tmp_path)
    s.write("a/b/c.gz", b"one")
    s.write("a/b/c.gz", b"two")
    s.write("a/d.gz", b"x")
    assert s.read("a/b/c.gz") == b"two"
    assert s.read("missing") is None
    assert s.list("a/") == ["a/b/c.gz", "a/d.gz"]
    assert not list(tmp_path.rglob(".tmp-*"))


def test_local_list_skips_git_dir(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref")
    s = LocalStorage(tmp_path)
    s.write("x.json", b"{}")
    assert s.list() == ["x.json"]


def test_memory_storage() -> None:
    m = MemoryStorage()
    m.write("k", b"v")
    assert m.read("k") == b"v" and m.list() == ["k"] and m.writes == 1
