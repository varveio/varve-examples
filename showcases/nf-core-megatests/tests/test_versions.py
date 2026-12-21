"""What changes with the Varve release: the record schema a pack must carry, and sizes 0.4 leaves unknown."""
import os
import sqlite3

import pytest

import pack
import record as rec


@pytest.mark.parametrize("version, schema", [
    ("v0.3.0", 2), ("0.3.1", 2), ("v0.4.0-rc.1", 6), ("v0.4.0", 6), ("v0.4.0-rc.1+dirty", 6),
    ("v0.2.0", None), ("v0.5.0", None), ("0.4", None), ("dev", None), ("v0.4.", None), ("v0.4.bogus", None),
    ("0.1.0-dev", None), ("v0.3.0-42-gfa5263d", None), ("v0.3.0-42-gfa5263d+dirty", None),
])
def test_schema_version_follows_the_release_line(version, schema):
    assert pack.schema_version(version) == schema


class GroupedRecord:
    """A record whose grouped find answers with the given values of one tag."""

    def __init__(self, values):
        self.values = values

    def has_query(self):
        return True

    def json(self, *arguments):
        return {"groups": {"area": {"values": self.values, "total_values": len(self.values)}}}


VIEW = {"search": {"q": None}, "answer": {"groups": "area", "by": "size"}}


def test_a_size_varve_left_unknown_is_refused_not_written_as_zero():
    unanalyzed = GroupedRecord([{"value": "results", "size_bytes": None, "without_stored_totals_count": 12},
                                {"value": "work", "size_bytes": None, "without_stored_totals_count": 3}])
    with pytest.raises(rec.VarveError, match="inventory analyze megatests"):
        rec.view_answer(unanalyzed, "megatests", VIEW)

    analyzed = GroupedRecord([{"value": "results", "size_bytes": 2 * 1024 ** 4, "without_stored_totals_count": 0},
                              {"value": "work", "size_bytes": 1024 ** 4, "without_stored_totals_count": 0}])
    assert rec.view_answer(analyzed, "megatests", VIEW) == "results 2.0 TiB · work 1.0 TiB"

    # A size Varve leaves null is unknown, whatever says why.
    with pytest.raises(rec.VarveError, match="a size is unknown"):
        rec.view_answer(GroupedRecord([{"value": "results", "size_bytes": None}]), "megatests", VIEW)

    # Varve 0.3 has no such count, and its answers are not refused.
    earlier = GroupedRecord([{"value": "results", "size_bytes": 2 * 1024 ** 4}, {"value": "work", "size_bytes": 1024 ** 4}])
    assert rec.view_answer(earlier, "megatests", VIEW) == "results 2.0 TiB · work 1.0 TiB"


def home_at(tmp_path, schema, columns=()):
    """A home whose record is at schema, with a paths table of the given extra columns, and one listing file."""
    home = tmp_path / f"home-{schema}-{len(columns)}"
    os.makedirs(home / "db")
    os.makedirs(home / "inventories" / "bk_a" / "inv_a")
    (home / "inventories" / "bk_a" / "inv_a" / "manifest.json").write_text("{}")
    connection = sqlite3.connect(home / "db" / "varve.db")
    connection.execute("create table goose_db_version (version_id integer, is_applied integer)")
    connection.execute("insert into goose_db_version values (?, 1)", (schema,))
    connection.execute(f"create table paths (path text{''.join(f', {column} integer' for column in columns)})")
    connection.commit()
    connection.close()
    return str(home), ["db/varve.db", "inventories/bk_a/inv_a/manifest.json"]


def test_validate_home_takes_the_schema_of_the_release(tmp_path):
    home, names = home_at(tmp_path, 2)
    assert pack.validate_home(home, names, 2) == []
    assert any("schema version 2, not 6" in problem for problem in pack.validate_home(home, names, 6))

    # Stored figures (own_ columns) are part of the record from schema 3: a sign of another build only before.
    home, names = home_at(tmp_path, 6, ["own_size_bytes"])
    assert pack.validate_home(home, names, 6) == []
    home, names = home_at(tmp_path, 2, ["own_size_bytes"])
    assert any("columns of a newer schema" in problem for problem in pack.validate_home(home, names, 2))
