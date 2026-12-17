from django.core import mail
from django.test import TestCase

from .models import SignedProposal
from .signing import SignError, signature_png

TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class ColleenSigningTests(TestCase):
    def test_page_shows_the_proposal_and_the_signature_pad(self):
        response = self.client.get("/colleen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dear Colleen,")
        self.assertContains(response, "Use your finger or mouse to sign here to agree.")
        self.assertContains(response, 'id="open-sign">Get Started</button>')
        self.assertContains(response, 'id="sign-wrap" hidden')
        self.assertContains(response, 'id="agreement-frame"')
        self.assertContains(response, 'id="signature-pad"')
        self.assertContains(response, 'id="confirm-sign">Confirm and sign</button>')
        self.assertContains(response, 'id="place-signed" hidden>Place Signed<input')
        html = response.content.decode()
        self.assertLess(html.index("By signing below"), html.index('id="open-sign"'))
        self.assertLess(html.index('id="open-sign"'), html.index('id="sign-wrap"'))
        self.assertNotIn('id="client"', html)
        self.assertNotIn("Authorised signatory", html)
        self.assertLess(html.index('id="signature-pad"'), html.index('id="place-signed"'))
        self.assertEqual(SignedProposal.objects.count(), 0)

    def test_signature_must_be_a_png(self):
        raw = signature_png(TINY_PNG)
        self.assertTrue(raw.startswith(b"\x89PNG"))
        with self.assertRaises(SignError):
            signature_png("data:image/jpeg;base64,aaaa")
        with self.assertRaises(SignError):
            signature_png("")

    def test_confirm_stores_the_signed_proposal_and_downloads_it(self):
        response = self.client.post("/colleen/", {
            "legal_name": "Creator Concierge (Pty) Ltd",
            "registration_number": "2020/123456/07",
            "billing_email": "colleen@example.com",
            "signed_place": "Cape Town",
            "signature": TINY_PNG,
        })
        self.assertRedirects(response, "/colleen/signed/")
        saved = SignedProposal.objects.get()
        self.assertEqual(saved.legal_name, "Creator Concierge (Pty) Ltd")
        self.assertEqual(saved.billing_email, "colleen@example.com")
        self.assertEqual(saved.signed_place, "Cape Town")
        self.assertTrue(bytes(saved.signature_png).startswith(b"\x89PNG"))
        self.assertIn("Creator Concierge (Pty) Ltd", saved.document_html)
        self.assertIn("Authorised signatory", saved.document_html)
        self.assertIn("Cape Town", saved.document_html)
        self.assertIn("data:image/png;base64,", saved.document_html)
        self.assertNotIn('id="signature-pad"', saved.document_html)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("colleen@example.com", mail.outbox[0].to)
        self.assertEqual(mail.outbox[0].attachments[0][0], "Colleen-Alves-signed-proposal.html")

        page = self.client.get("/colleen/signed/")
        self.assertContains(page, "Your signed proposal is downloading.")
        self.assertContains(page, 'id="signed-download"')
        download = self.client.get("/colleen/signed/?download=1")
        self.assertEqual(download.status_code, 200)
        self.assertIn("text/html", download["Content-Type"])
        self.assertIn("Colleen-Alves-signed-proposal.html", download["Content-Disposition"])
        self.assertIn(b"Creator Concierge (Pty) Ltd", download.content)

    def test_missing_signature_is_rejected(self):
        response = self.client.post("/colleen/", {
            "legal_name": "Creator Concierge (Pty) Ltd",
            "billing_email": "colleen@example.com",
            "signature": "",
        })
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Please sign before confirming.", status_code=400)
        self.assertContains(response, 'id="sign-wrap">', status_code=400)
        self.assertContains(response, 'id="open-sign" hidden', status_code=400)
        self.assertEqual(SignedProposal.objects.count(), 0)

    def test_signed_page_without_a_signature_returns_to_the_proposal(self):
        response = self.client.get("/colleen/signed/")
        self.assertRedirects(response, "/colleen/")
