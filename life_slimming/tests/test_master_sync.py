import base64
import unittest
from io import BytesIO
from unittest.mock import patch
from unittest.mock import Mock

from openpyxl import Workbook
import frappe

from life_slimming.api import master_sync


def workbook_content(overrides=None):
    book = Workbook()
    book.remove(book.active)
    rows = {
        "04_MAIN_CATEGORY": ["SL", "Slimming", "Active"],
        "05_THERAPY_GROUP": ["TG-01", "Body Contouring", "Active"],
        "06_SUB_GROUP": ["SG-01", "Cryolipolysis", "TG-01", "SL", "Active"],
        "07_BODY_PART": ["TUM", "Tummy", "Active"],
        "08_SERVICE_MASTER": ["SRV-01", "SG-01", "TUM", "Cryo Tummy"],
        "09_RULE_SET": ["RS-01"],
        "10_PACKAGE_MASTER": ["PKG-01", "SINGLE", "SG-01"],
        "11_PACKAGE_LINES": ["PL-01", "PKG-01", "SRV-01"],
        "12_SERVICE_BOM": ["BOM-01", "SRV-01", "MAT-01"],
        "13_CONSUMABLE_KIT": ["KIT-01", "MAT-01"],
        "14_MATERIAL_MASTER": ["MAT-01"],
        "15_RESULT_TRACKING": ["RT-01", "PARAM-01"],
        "16_CARE_PROTOCOL": ["CP-01", "Body Contouring"],
        "17_ERP_FIELD_MAP": ["08_SERVICE_MASTER", "Therapy Type", "item_code", "Exists"],
        "18_LIVE_ERP_SNAPSHOT": ["Therapy Types in ERP"],
        "19_LEGACY_MAP": ["ERP", "Old Cryo", "SRV-01", "Rename"],
    }
    for name, config in master_sync.SHEETS.items():
        sheet = book.create_sheet(name)
        headers = config["required"]
        for column, header in enumerate(headers, 1):
            sheet.cell(master_sync.HEADER_ROW, column, header)
        values = (overrides or {}).get(name, rows[name])
        for column, value in enumerate(values, 1):
            sheet.cell(master_sync.DATA_ROW, column, value)
    settings = book.create_sheet("02_SETTINGS")
    settings.cell(7, 1, "S01")
    settings.cell(7, 3, "TEST-V1")
    output = BytesIO()
    book.save(output)
    return base64.b64encode(output.getvalue()).decode()


class MasterSyncTest(unittest.TestCase):
    def setUp(self):
        frappe.local.flags = frappe._dict(in_test=True)
        frappe.local.session = frappe._dict(user="manager@example.test")
        frappe.local.form_dict = frappe._dict()

    def tearDown(self):
        frappe.destroy()

    def test_valid_workbook_returns_fingerprint_and_never_enables_writes(self):
        result = master_sync.parse_workbook(workbook_content())
        self.assertTrue(result["valid"])
        self.assertFalse(result["write_enabled"])
        self.assertEqual(result["version"], "TEST-V1")
        self.assertEqual(result["counts"]["08_SERVICE_MASTER"], 1)
        self.assertEqual(len(result["sha256"]), 64)
        self.assertEqual(len(result["xlsx_sha256"]), 64)

    def test_semantic_fingerprint_is_stable_for_same_cells(self):
        first = master_sync.parse_workbook(workbook_content())
        second = master_sync.parse_workbook(workbook_content())
        self.assertEqual(first["sha256"], second["sha256"])

    def test_unknown_parent_is_reported_with_source_row(self):
        result = master_sync.parse_workbook(workbook_content({"06_SUB_GROUP": ["SG-01", "Cryo", "MISSING", "SL", "Active"]}))
        self.assertFalse(result["valid"])
        issue = next(error for error in result["errors"] if error["field"] == "Therapy Group Code")
        self.assertEqual(issue["row"], 7)

    def test_preview_requires_system_manager(self):
        with patch.object(master_sync.frappe, "get_roles", return_value=["Sales User"]):
            with self.assertRaises(master_sync.frappe.PermissionError):
                master_sync.preview(content=workbook_content())

    def test_google_fetch_rejects_non_workbook_response(self):
        response = Mock()
        response.headers = {"Content-Type": "text/html"}
        response.raise_for_status.return_value = None
        with patch.object(master_sync.requests, "get", return_value=response):
            with self.assertRaisesRegex(ValueError, "Excel workbook"):
                master_sync.fetch_google_workbook()

    def test_google_check_detects_changed_fingerprint_without_enabling_writes(self):
        raw = base64.b64decode(workbook_content())
        cache = Mock()
        cache.get_value.return_value = {"sha256": "old"}
        with patch.object(master_sync, "fetch_google_workbook", return_value=raw), patch.object(master_sync, "_cache", return_value=cache):
            result = master_sync.check_google_sheet()
        self.assertTrue(result["changed"])
        self.assertEqual(result["state"], "validated")
        self.assertFalse(result["write_enabled"])
        cache.set_value.assert_called_once()

    def test_sheet_page_supports_search_and_pagination(self):
        raw = base64.b64decode(workbook_content())
        result = master_sync.workbook_sheet_page(raw, "08_SERVICE_MASTER", page=1, page_size=10, query="Cryo")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0]["_row"], 7)
        self.assertEqual(result["rows"][0]["Service Code (ERP Item Code)"], "SRV-01")

    def test_sheet_page_rejects_ungoverned_sheet(self):
        with self.assertRaisesRegex(ValueError, "16 governed"):
            master_sync.workbook_sheet_page(base64.b64decode(workbook_content()), "02_SETTINGS")


if __name__ == "__main__":
    unittest.main()
