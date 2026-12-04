import pytest

from migrakit import DiscoveryError, discover


def test_numeric_ordering_not_lexicographic(make_migrations):
    d = make_migrations({"10_ten.sql": "SELECT 1;", "2_two.sql": "SELECT 1;", "0001_one.sql": "SELECT 1;"})
    assert [m.version for m in discover(d)] == [1, 2, 10]


def test_ignores_non_sql_files(make_migrations):
    d = make_migrations({"0001_a.sql": "SELECT 1;", "README.md": "notes"})
    assert [m.name for m in discover(d)] == ["a"]


@pytest.mark.parametrize("bad", ["0001-a.sql", "x_a.sql", "0001_A.sql", "0000_zero.sql"])
def test_rejects_bad_names(make_migrations, bad):
    d = make_migrations({bad: "SELECT 1;"})
    with pytest.raises(DiscoveryError):
        discover(d)


def test_rejects_duplicate_versions(make_migrations):
    d = make_migrations({"1_a.sql": "SELECT 1;", "0001_b.sql": "SELECT 1;"})
    with pytest.raises(DiscoveryError, match="duplicate"):
        discover(d)


def test_transaction_pragma(make_migrations):
    d = make_migrations({
        "0001_tx.sql": "CREATE TABLE t (x);",
        "0002_notx.sql": "\n-- migrakit:no-transaction\nVACUUM;\n",
        "0003_comment.sql": "-- just a comment\n-- migrakit:no-transaction\nSELECT 1;",
    })
    assert [m.transactional for m in discover(d)] == [True, False, True]


def test_checksum_tracks_content(make_migrations, tmp_path):
    d1 = make_migrations({"0001_a.sql": "SELECT 1;"}, tmp_path / "one")
    d2 = make_migrations({"0001_a.sql": "SELECT 2;"}, tmp_path / "two")
    assert discover(d1)[0].checksum != discover(d2)[0].checksum
