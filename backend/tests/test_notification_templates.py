"""FR-09.6 notification content: 2 templates x 2 channels (no database, no sending)."""
import contextlib
import io
import unittest

from scripts import check_templates
from app.modules.notifications.templates import TEMPLATE_READY_PAID, TEMPLATE_READY_UNPAID, render_template
from app.modules.notifications.service import _email_message, _split_email


class NotificationTemplateTests(unittest.TestCase):
    def test_ready_email_handles_long_names_and_escapes_store_details(self):
        data = dict(check_templates.DATA, store_name="A & B\r\n" + "Store " * 20,
                    branch_address="<address>", contact_phone=None, preorder_code="PD-" + "A" * 40)
        for template in (TEMPLATE_READY_PAID, TEMPLATE_READY_UNPAID):
            message = render_template(template, data)
            self.assertLessEqual(len(message.email_subject), 68)
            self.assertNotRegex(message.email_subject, r"[\r\n]")
            self.assertNotIn(data["preorder_code"], message.email_subject)
            self.assertIn("A &amp; B", message.email_html)
            self.assertIn("&lt;address&gt;", message.email_html)
            self.assertNotIn("Điện thoại:", message.email_html)
            self.assertIn(data["preorder_code"], message.email_html)
            self.assertIn(data["preorder_code"], message.email_body)
            stored = _email_message(message.email_subject, message.email_body)
            self.assertEqual(_split_email(stored), (message.email_subject, message.email_body))

    def test_ready_email_fallback_and_payment_instructions(self):
        data = dict(check_templates.DATA, store_name=None, branch_address=None)
        for template in (TEMPLATE_READY_PAID, TEMPLATE_READY_UNPAID):
            message = render_template(template, data)
            self.assertTrue(message.email_subject.startswith("[DKat] "))
            for part in (message.email_body, message.email_html):
                self.assertNotIn("None", part)
                self.assertEqual("giao tận nơi" in part, template == TEMPLATE_READY_PAID)
                self.assertEqual("thanh toán khi nhận hàng" in part, template == TEMPLATE_READY_UNPAID)
                self.assertIn("21:30 ngày 01/12/2026", part)

    def test_ready_templates_sms_and_email(self):
        check_templates.results.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            failed = check_templates.main()
        failures = [f"{name}: {detail}" for ok, name, detail in check_templates.results if not ok]
        self.assertEqual(failed, 0, "\n".join(failures))
        self.assertGreaterEqual(len(check_templates.results), 15)


if __name__ == "__main__":
    unittest.main()
