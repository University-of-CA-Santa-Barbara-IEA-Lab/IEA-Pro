import base64
import unittest
from email import policy
from email.parser import BytesParser

from app import gmail


class GmailAttachmentTests(unittest.TestCase):
    def test_message_builder_creates_multipart_attachment(self):
        raw = gmail._message_raw("guest@example.com", "Review", "Agenda", [{
            "filename": "review.pdf", "mime_type": "application/pdf", "content": b"pdf-content",
        }])
        message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
        self.assertTrue(message.is_multipart())
        attachments = list(message.iter_attachments())
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0].get_filename(), "review.pdf")
        self.assertEqual(attachments[0].get_content_type(), "application/pdf")
        self.assertEqual(attachments[0].get_payload(decode=True), b"pdf-content")


if __name__ == "__main__":
    unittest.main()
