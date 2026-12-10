import unittest
from unittest.mock import Mock, patch

import frappe

from life_slimming.api import master_schema


class MasterSchemaTest(unittest.TestCase):
    def test_definitions_have_unique_names_and_fieldnames(self):
        names = [definition["name"] for definition in master_schema.DOCTYPE_DEFINITIONS]
        self.assertEqual(len(names), len(set(names)))
        for definition in master_schema.DOCTYPE_DEFINITIONS:
            fields = [field["fieldname"] for field in definition["fields"]]
            self.assertEqual(len(fields), len(set(fields)), definition["name"])

    def test_execute_is_additive(self):
        created = []
        document = Mock()
        document.insert.side_effect = lambda **kwargs: created.append(1)
        meta = Mock()
        meta.has_field.return_value = False
        new_names = {definition["name"] for definition in master_schema.DOCTYPE_DEFINITIONS}

        def exists(doctype, name):
            if isinstance(name, dict):
                return False
            return name not in new_names

        frappe.local.db = Mock()
        frappe.local.db.exists.side_effect = exists
        try:
            with patch.object(master_schema.frappe, "get_doc", return_value=document), \
                    patch.object(master_schema.frappe, "get_meta", return_value=meta), \
                    patch.object(master_schema.frappe, "clear_cache"), \
                    patch.object(master_schema, "create_custom_fields") as create_fields:
                master_schema.execute()
        finally:
            frappe.destroy()

        self.assertEqual(len(created), len(master_schema.DOCTYPE_DEFINITIONS))
        self.assertEqual(create_fields.call_count, len(master_schema.CUSTOM_FIELDS))


if __name__ == "__main__":
    unittest.main()
