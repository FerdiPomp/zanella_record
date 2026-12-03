import os

from zanella_record.catalog import Catalog


def create(catalog, start, end):
    ident, path = catalog.begin(start)
    path.write_bytes(b"SVO2 test")
    catalog.finish(ident, end)
    return ident, path


def test_pre_and_post_roll_keep_only_overlaps(tmp_path):
    c = Catalog(tmp_path)
    old, old_path = create(c, 0, 100)
    before, _ = create(c, 100, 200)
    after, _ = create(c, 200, 300)
    late, late_path = create(c, 400, 500)
    c.activity(250, pre=120, post=100, reason="motion")
    c.reconcile(1000, pre=120)
    assert {r["id"] for r in c.clips()} == {before, after}
    assert not old_path.exists() and not late_path.exists()
    assert c.db.execute("SELECT state FROM segments WHERE id=?", (old,)).fetchone()[0] == "discarded"
    assert c.db.execute("SELECT state FROM segments WHERE id=?", (late,)).fetchone()[0] == "discarded"
    c.close()


def test_future_preroll_prevents_early_deletion(tmp_path):
    c = Catalog(tmp_path)
    ident, path = create(c, 0, 120)
    c.reconcile(240, pre=120, grace=10)
    assert path.exists()
    c.activity(240, pre=120, post=10, reason="pose")
    c.reconcile(300, pre=120, grace=10)
    assert path.exists() or {r["id"] for r in c.clips()} == {ident}
    c.reconcile(500, pre=120, grace=10)
    assert {r["id"] for r in c.clips()} == {ident}
    c.close()


def test_recover_preserves_interrupted_file(tmp_path):
    c = Catalog(tmp_path)
    ident, path = c.begin(100)
    path.write_bytes(b"unfinished")
    c.close()
    c = Catalog(tmp_path)
    c.recover()
    assert path.exists()
    assert c.db.execute("SELECT state FROM segments WHERE id=?", (ident,)).fetchone()[0] == "interrupted"
    c.close()


def test_deletion_only_saved_and_not_symlink(tmp_path):
    c = Catalog(tmp_path)
    ident, path = create(c, 100, 200)
    assert not c.delete_clip(ident)
    c.activity(150, 0, 100, "motion")
    c.reconcile(1000, 0)
    clip = c.clips()[0]
    outside = tmp_path / "outside"
    outside.write_bytes(b"safe")
    os.unlink(clip["path"])
    os.symlink(outside, clip["path"])
    try:
        c.delete_clip(ident)
        assert False, "symlink should fail"
    except ValueError:
        pass
    assert outside.read_bytes() == b"safe"
    os.unlink(clip["path"])
    assert c.delete_clip(ident)
    assert not c.clips()
    c.close()
