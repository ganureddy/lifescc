import unittest
from unittest.mock import Mock, patch

import frappe

from life_slimming.api import master_apply


class MasterApplyTest(unittest.TestCase):
    def test_upsert_refuses_code_name_conflict(self):
        frappe.local.db = Mock()
        frappe.local.db.get_value.return_value = "By Code"
        frappe.local.db.exists.return_value = True
        try:
            with patch.object(master_apply.frappe, "throw", side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):
                    master_apply._find("Example", "custom_code", "X", "By Name")
        finally:
            frappe.destroy()

    def test_foundation_requires_exact_fingerprint(self):
        report = {"valid": True, "sha256": "new", "version": "V1"}
        workbook = Mock()
        with patch.object(master_apply, "schema_status", return_value={"ready": True}), \
                patch.object(master_apply, "_workbook", return_value=(b"x", report, workbook)), \
                patch.object(master_apply.frappe, "throw", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                master_apply.apply_foundation("old")
        workbook.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
