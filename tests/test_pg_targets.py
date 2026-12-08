"""PostgreSQL targets: ?env= -> database.schema (no database needed)."""
import unittest

from app.config import parse_env_schemas
from app.db import schema_of, split_target
from app.repository import PgRepository


class TargetTests(unittest.TestCase):
    def test_parse_database_and_schema(self):
        self.assertEqual(parse_env_schemas("dev=main.ecom;test=test.ecom"), {"dev": "main.ecom", "test": "test.ecom"})

    def test_parse_plain_schema_still_works(self):
        self.assertEqual(parse_env_schemas("dev=dbo"), {"dev": "dbo"})

    def test_parse_rejects_bad_names(self):
        for bad in ("dev=a.b.c", "dev=main.ec-om", "dev=main.", "dev=x;y"):
            with self.assertRaises(ValueError, msg=bad):
                parse_env_schemas(bad)

    def test_split(self):
        self.assertEqual(split_target("test.ecom"), ("test", "ecom"))
        self.assertEqual(split_target("ecom"), (None, "ecom"))
        self.assertEqual(schema_of("main.ecom"), "ecom")

    def test_sql_uses_schema_only(self):
        self.assertEqual(PgRepository._t("test.ecom", "ORDER_HEAD"), "ecom.ORDER_HEAD")


if __name__ == "__main__":
    unittest.main()
