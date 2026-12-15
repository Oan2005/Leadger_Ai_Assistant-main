"""deliver_email's connection handling (app/features/invitation/routes.py), with smtplib mocked."""
import smtplib
import ssl
import unittest
from email.message import EmailMessage
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from app.features.invitation import routes as mail  # noqa: E402


class DeliverEmailTests(unittest.TestCase):
    def setUp(self):
        self.blocked = set()
        self.tried = []
        self.smtp = mock.MagicMock()
        self.smtp.__enter__.return_value = self.smtp
        self.smtp.send_message.return_value = {}

        def connect(host, port, **_):
            self.tried.append(port)
            if port in self.blocked:
                raise OSError(101, "Network is unreachable")
            return self.smtp

        for p in [
            mock.patch.object(mail, "SMTP_USER", "me@x.test"),
            mock.patch.object(mail, "SMTP_PASSWORD", "secret"),
            mock.patch.object(mail, "_working_port", 587),
            mock.patch.object(mail.smtplib, "SMTP", side_effect=connect),
            mock.patch.object(mail.smtplib, "SMTP_SSL", side_effect=connect),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def send(self):
        self.msg = EmailMessage()
        self.msg["To"] = "you@x.test"
        return mail.deliver_email(self.msg, "you@x.test", "Test")

    def test_a_blocked_port_falls_back_and_the_working_one_is_remembered(self):
        self.blocked = {587}
        with self.assertLogs(mail.logger, "WARNING"):
            self.assertIsNone(self.send())
        self.assertIsNone(self.send())
        self.assertEqual(self.tried, [587, 465, 465])
        self.assertEqual(self.smtp.send_message.call_count, 2)

    def test_both_ports_blocked_is_reported(self):
        self.blocked = {587, 465}
        with self.assertLogs(mail.logger, "ERROR"):
            self.assertEqual(self.send(), mail._EMAIL_UNREACHABLE)

    def test_a_failure_while_sending_is_never_retried(self):
        self.smtp.send_message.side_effect = smtplib.SMTPServerDisconnected("gone")
        with self.assertLogs(mail.logger, "ERROR"):
            self.assertEqual(self.send(), mail._EMAIL_UNREACHABLE)
        self.assertEqual(self.tried, [587])

    def test_a_bad_certificate_is_not_worked_around(self):
        self.smtp.starttls.side_effect = ssl.SSLCertVerificationError("bad certificate")
        with self.assertLogs(mail.logger, "ERROR"):
            self.assertEqual(self.send(), mail._EMAIL_UNREACHABLE)
        self.assertEqual(self.tried, [587])

    def test_replies_go_to_the_support_address_when_set(self):
        self.send()
        self.assertIsNone(self.msg["Reply-To"])
        with mock.patch.object(mail, "SUPPORT_EMAIL", "support@x.test"):
            self.send()
        self.assertEqual(self.msg["Reply-To"], "support@x.test")


if __name__ == "__main__":
    unittest.main()
