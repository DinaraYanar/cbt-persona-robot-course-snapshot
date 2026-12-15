"""Tests: mail from the project's mailbox (server/mailer.py; 4 Dec 2026). No network."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("CBT_DATA_DIR", tempfile.mkdtemp(prefix="cbt-server-test-"))

from server import mailer  # noqa: E402


class MailerTests(unittest.TestCase):
    def test_the_login_letter(self) -> None:
        text = mailer.login_letter("Elifnaz Ünal", "AB12CD")
        self.assertIn("Dear Elifnaz,", text)
        self.assertIn("Your personal code: AB12CD", text)
        self.assertIn("https://cbtpersonarobot.com/login.html", text)

    def test_no_password_no_mail(self) -> None:
        with mock.patch.dict(os.environ, {"CBT_SMTP_PASSWORD": ""}), mock.patch.object(mailer, "_load_env"):
            with self.assertRaises(RuntimeError):
                mailer.send("someone@example.org", "s", "b")

    def test_a_letter_goes_over_tls_with_the_mailbox_login(self) -> None:
        env = {"CBT_SMTP_PASSWORD": "pw", "CBT_SMTP_USER": "contact@cbtpersonarobot.com", "CBT_SMTP_PORT": "465"}
        with mock.patch.dict(os.environ, env), mock.patch.object(mailer, "_load_env"), \
                mock.patch.object(mailer.smtplib, "SMTP_SSL") as smtp:
            mailer.send("someone@example.org", "Subject", "Body")
        server = smtp.return_value
        self.assertIn("context", smtp.call_args.kwargs)            # the certificate is checked
        server.login.assert_called_once_with("contact@cbtpersonarobot.com", "pw")
        sent = server.__enter__.return_value.send_message.call_args[0][0]
        self.assertEqual((sent["To"], sent["Subject"]), ("someone@example.org", "Subject"))
        self.assertIn("contact@cbtpersonarobot.com", sent["From"])


if __name__ == "__main__":
    unittest.main()
