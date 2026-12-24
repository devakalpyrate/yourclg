import time
import unittest
from unittest.mock import MagicMock

from backend.auth import _LOCAL_OTP_CHALLENGES, _verify_local_otp_challenge
from backend.email_service import (
    build_sign_in_code_email_payload,
    generate_otp_code,
    hash_otp_code,
    sendSignInCodeEmail,
    send_sign_in_code_email,
    validate_sender_email,
    verify_otp_hash,
)


class TestEmailOtpService(unittest.TestCase):
    def test_generate_otp_code_is_6_digits(self):
        codes = {generate_otp_code(6) for _ in range(25)}
        for code in codes:
            self.assertEqual(len(code), 6)
            self.assertTrue(code.isdigit())
        self.assertGreater(len(codes), 1)

    def test_hash_and_verify_otp(self):
        email = "Student@Example.com"
        code = "482910"
        digest = hash_otp_code(email, code, secret="unit-test-secret")
        self.assertNotIn(code, digest)
        self.assertTrue(verify_otp_hash("student@example.com", "482910", digest, secret="unit-test-secret"))
        self.assertFalse(verify_otp_hash("student@example.com", "000000", digest, secret="unit-test-secret"))
        self.assertFalse(verify_otp_hash("other@example.com", "482910", digest, secret="unit-test-secret"))

    def test_local_challenge_ttl_and_max_attempts_invalidation(self):
        cid_expired = "test-expired"
        expected = hash_otp_code("a@example.com", "123456")
        _LOCAL_OTP_CHALLENGES[cid_expired] = {
            "email": "a@example.com",
            "otp_hash": expected,
            "attempts": 0,
            "max_attempts": 5,
            "expires_at": time.time() - 1,
        }
        self.assertFalse(_verify_local_otp_challenge(cid_expired, "a@example.com", expected))
        self.assertNotIn(cid_expired, _LOCAL_OTP_CHALLENGES)

        cid_max = "test-max"
        _LOCAL_OTP_CHALLENGES[cid_max] = {
            "email": "a@example.com",
            "otp_hash": expected,
            "attempts": 0,
            "max_attempts": 2,
            "expires_at": time.time() + 300,
        }
        wrong = hash_otp_code("a@example.com", "999999")
        self.assertFalse(_verify_local_otp_challenge(cid_max, "a@example.com", wrong))
        self.assertIn(cid_max, _LOCAL_OTP_CHALLENGES)
        self.assertFalse(_verify_local_otp_challenge(cid_max, "a@example.com", wrong))
        self.assertNotIn(cid_max, _LOCAL_OTP_CHALLENGES)

    def test_sender_rejects_free_gmail_domain(self):
        with self.assertRaises(ValueError):
            validate_sender_email("someone@gmail.com")
        self.assertEqual(validate_sender_email("noreply@btechx.online"), "noreply@btechx.online")

    def test_email_payload_dark_card_and_plain_text_fallback(self):
        payload = build_sign_in_code_email_payload(
            to="user@btechx.online",
            code="739104",
            expires_in_minutes=10,
            from_email="auth@btechx.online",
            from_name="BTechX",
        )
        self.assertEqual(payload["from"], "BTechX <auth@btechx.online>")
        self.assertEqual(payload["to"], "user@btechx.online")
        self.assertIn("Sign-In Code", payload["html"])
        self.assertIn("739104", payload["html"])
        self.assertIn("monospace", payload["html"])
        self.assertIn("Valid for", payload["html"])
        self.assertIn("10 minutes", payload["html"])
        self.assertIn("Never share this code with anyone.", payload["html"])
        self.assertIn("739104", payload["text"])
        self.assertIn("Valid for 10 minutes.", payload["text"])
        self.assertIn("Never share this code with anyone.", payload["text"])

    def test_send_sign_in_code_email_with_mocked_resend_and_sendgrid(self):
        mock_client = MagicMock(return_value={"id": "msg_123"})
        res = send_sign_in_code_email(
            to="student@btechx.online",
            code="518293",
            expires_in_minutes=10,
            provider="resend",
            from_email="noreply@btechx.online",
            mailer_client=mock_client,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "resend")
        self.assertEqual(res["id"], "msg_123")
        url, _, body = mock_client.call_args[0]
        self.assertEqual(url, "https://api.resend.com/emails")
        self.assertEqual(body["to"], ["student@btechx.online"])
        self.assertIn("518293", body["text"])

        from unittest.mock import patch

        mock_sg = MagicMock(return_value={"ok": True})
        with patch("backend.email_service.EMAIL_PROVIDER", ""), patch("backend.email_service.RESEND_API_KEY", ""), patch("backend.email_service.SENDGRID_API_KEY", "sg_test_key"):
            res_sg = sendSignInCodeEmail(
                {"to": "student@btechx.online", "code": "619204", "expiresInMinutes": 10},
                mailer_client=mock_sg,
            )
        self.assertTrue(res_sg["ok"])
        self.assertEqual(res_sg["provider"], "sendgrid")

    def test_console_provider_disabled_in_prod_or_without_dev_otp(self):
        from unittest.mock import patch
        from backend.email_service import resolve_email_provider

        with patch("backend.email_service.ALLOW_DEV_OTP", False), patch.dict("os.environ", {}, clear=False):
            self.assertEqual(resolve_email_provider("console"), "")
        with patch("backend.email_service.ALLOW_DEV_OTP", True), patch.dict("os.environ", {"VERCEL": "1"}, clear=False):
            self.assertEqual(resolve_email_provider("console"), "")
        with patch("backend.email_service.ALLOW_DEV_OTP", True), patch.dict("os.environ", {"VERCEL": ""}, clear=False):
            self.assertEqual(resolve_email_provider("console"), "console")


if __name__ == "__main__":
    unittest.main()
