"""What changes with the Varve release: the record schema a pack must carry, and sizes 0.4 leaves unknown."""
import pytest

import pack
import record as rec


@pytest.mark.parametrize("version, schema", [
    ("v0.3.0", 2), ("0.3.1", 2), ("v0.4.0-rc.1", 6), ("v0.4.0", 6), ("v0.4.0-rc.1+dirty", 6),
    ("v0.2.0", None), ("v0.5.0", None), ("0.4", None), ("dev", None),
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

    # Varve 0.3 has no such count, and its answers are not refused.
    earlier = GroupedRecord([{"value": "results", "size_bytes": 2 * 1024 ** 4}, {"value": "work", "size_bytes": 1024 ** 4}])
    assert rec.view_answer(earlier, "megatests", VIEW) == "results 2.0 TiB · work 1.0 TiB"
