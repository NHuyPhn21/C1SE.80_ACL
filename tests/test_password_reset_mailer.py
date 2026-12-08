import os
import smtplib
import unittest
from unittest.mock import Mock, patch

from services.password_reset_mailer import (
    PasswordResetDeliveryError,
    send_password_reset_email,
)


class PasswordResetMailerTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_missing_smtp_configuration_is_an_error(self) -> None:
        with self.assertRaisesRegex(PasswordResetDeliveryError, "not configured"):
            send_password_reset_email(
                "user@example.com", "https://acl.example/reset?token=secret"
            )

    @patch.dict(
        os.environ,
        {
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": "587",
            "SMTP_FROM_NAME": "ACL Studio — Automated Comic Localization",
            "SMTP_USER": "aclstudio.c1se80@gmail.com",
            "SMTP_PASSWORD": "abcd efgh ijkl mnop",
        },
        clear=True,
    )
    @patch("services.password_reset_mailer.smtplib.SMTP")
    def test_gmail_smtp_completes_delivery_and_strips_spaces(self, smtp_cls: Mock) -> None:
        smtp_ctx = smtp_cls.return_value.__enter__.return_value

        send_password_reset_email(
            "reader@example.com", "https://acl.example/reset-password?token=xyz"
        )

        smtp_ctx.starttls.assert_called_once()
        smtp_ctx.login.assert_called_once_with(
            "aclstudio.c1se80@gmail.com", "abcdefghijklmnop"
        )
        sent_msg = smtp_ctx.send_message.call_args.args[0]
        self.assertEqual(sent_msg["To"], "reader@example.com")
        self.assertIn("ACL Studio", sent_msg["From"])
        self.assertIn("aclstudio.c1se80@gmail.com", sent_msg["From"])

    @patch.dict(
        os.environ,
        {
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "aclstudio.c1se80@gmail.com",
            "SMTP_PASSWORD": "abcdefghijklmnop",
        },
        clear=True,
    )
    @patch("services.password_reset_mailer.smtplib.SMTP")
    def test_smtp_failure_is_reported(self, smtp_cls: Mock) -> None:
        smtp_ctx = smtp_cls.return_value.__enter__.return_value
        smtp_ctx.login.side_effect = smtplib.SMTPAuthenticationError(535, b"auth failed")

        with self.assertRaisesRegex(PasswordResetDeliveryError, "could not be sent"):
            send_password_reset_email(
                "user@example.com", "https://acl.example/reset?token=secret"
            )


if __name__ == "__main__":
    unittest.main()
