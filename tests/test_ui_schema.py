import os
import unittest

from ui.core import config, schema

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def example():
    with open(os.path.join(REPO, "azure.conf.exemple"), encoding="utf-8") as f:
        return config.ConfigDocument(f.read())


class SchemaTest(unittest.TestCase):
    def test_unchanged_answers_change_nothing(self):
        old = example()
        new = config.ConfigDocument(old.text())
        for f in schema.FIELDS.values():
            schema.apply(new, f, schema.current_value(old, f))
        self.assertEqual(new.text(), old.text())

    def test_apply_values(self):
        doc = example()
        schema.apply(doc, schema.FIELDS["dry_run"], False)
        schema.apply(doc, schema.FIELDS["proxy"], "")
        schema.apply(doc, schema.FIELDS["basedn_user"], "OU=A,DC=x")
        schema.apply(doc, schema.FIELDS["enable_single_sign_on"], False)   # default, not in file: not written
        schema.apply(doc, schema.FIELDS["token_retry_max"], "10")
        self.assertFalse(doc.getboolean("dry_run"))
        self.assertEqual(doc.get("proxy"), "")
        self.assertEqual(doc.get("basedn_user"), "OU=A,DC=x")
        self.assertFalse(doc.has("enable_single_sign_on"))
        self.assertEqual(doc.get("token_retry_max"), "10")
        schema.apply(doc, schema.FIELDS["basedn_user"], "")
        self.assertFalse(doc.has("basedn_user"))
        doc.check()

    def test_validate(self):
        self.assertTrue(schema.validate(schema.FIELDS["azureadname"], " "))
        self.assertTrue(schema.validate(schema.FIELDS["token_retry_max"], "x"))
        self.assertTrue(schema.validate(schema.FIELDS["token_retry_sleep_multiplier"], "0"))
        self.assertEqual(schema.validate(schema.FIELDS["token_retry_max"], ""), "")

    def test_warnings(self):
        old = example()
        old.set("dry_run", False)
        new = config.ConfigDocument(old.text())
        new.set("basedn_user", "OU=A,DC=x")
        new.set("SourceAnchorAttr", "objectSid")
        texts = " ".join(schema.warnings(old, new))
        self.assertIn("source anchor changes", texts)
        self.assertIn("filtering changes while deletion is enabled", texts)
        self.assertEqual(schema.warnings(old, config.ConfigDocument(old.text())), [])


if __name__ == "__main__":
    unittest.main()


class DefaultTest(unittest.TestCase):
    def test_default_choice_not_written(self):
        doc = example()
        schema.apply(doc, schema.FIELDS["alternate_login_id_attr"], "userPrincipalName")
        schema.apply(doc, schema.FIELDS["token_retry_sleep"], "60")
        self.assertEqual(doc.text(), example().text())


class CertificateDaysTest(unittest.TestCase):
    def test_range(self):
        f = schema.FIELDS["entra_certificate_days"]
        self.assertEqual(schema.validate(f, "90"), "")
        self.assertTrue(schema.validate(f, "6"))
        self.assertTrue(schema.validate(f, "366"))

    def test_warn_days(self):
        from ui.pages.entra import warn_days
        days = lambda v: warn_days(config.ConfigDocument(f"[common]\nentra_certificate_days = {v}\n"))
        self.assertEqual([days(7), days(30), days(90), days(365)], [1, 5, 14, 14])
