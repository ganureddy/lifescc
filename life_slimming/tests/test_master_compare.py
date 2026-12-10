import unittest

from life_slimming.api.master_compare import compare_records, _identity


class MasterCompareTest(unittest.TestCase):
    def test_classifies_create_update_and_unchanged(self):
        source = [
            {"_row": 7, "Code": "A", "Title": "Alpha", "Status": "Active"},
            {"_row": 8, "Code": "B", "Title": "Beta", "Status": "Active"},
            {"_row": 9, "Code": "C", "Title": "Gamma", "Status": "Active"},
        ]
        targets = [
            {"name": "Alpha", "code": "A", "status": "Active"},
            {"name": "Beta", "code": "B", "status": "Inactive"},
        ]
        rows = compare_records(
            source, targets, source_key="Code", target_key="code", source_name="Title",
            field_map=[("Code", "code", _identity), ("Status", "status", _identity)],
        )
        self.assertEqual([row["state"] for row in rows], ["unchanged", "update", "create"])
        self.assertEqual(rows[1]["changes"][0]["field"], "status")

    def test_duplicate_source_key_is_conflict(self):
        source = [{"_row": 7, "Code": "A", "Title": "One"}, {"_row": 8, "Code": "a", "Title": "Two"}]
        rows = compare_records(source, [], source_key="Code", target_key="code", source_name="Title", field_map=[])
        self.assertTrue(all(row["state"] == "conflict" for row in rows))


if __name__ == "__main__":
    unittest.main()
