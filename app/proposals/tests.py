import sys
from types import ModuleType
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from .models import SignedProposal
from .signing import SignError, signature_png

TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
PDF_BYTES = b"%PDF-1.4 signed-proposal"


class FakeHTML:
    last = ""

    def __init__(self, string):
        self.string = string

    def write_pdf(self):
        FakeHTML.last = self.string
        return PDF_BYTES


class ColleenSigningTests(TestCase):
    def setUp(self):
        weasyprint = ModuleType("weasyprint")
        weasyprint.HTML = FakeHTML
        self.weasyprint = patch.dict(sys.modules, {"weasyprint": weasyprint})
        self.weasyprint.start()

    def tearDown(self):
        self.weasyprint.stop()

    def test_page_shows_the_proposal_and_the_signature_pad(self):
        response = self.client.get("/proposals/colleen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dear Colleen,")
        self.assertContains(response, "Use your finger or mouse to sign.")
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
        response = self.client.post("/proposals/colleen/", {
            "legal_name": "Creator Concierge (Pty) Ltd",
            "registration_number": "2020/123456/07",
            "billing_email": "colleen@example.com",
            "signed_place": "Cape Town",
            "signature": TINY_PNG,
        })
        self.assertRedirects(response, "/proposals/colleen/signed/")
        saved = SignedProposal.objects.get()
        self.assertEqual(saved.legal_name, "Creator Concierge (Pty) Ltd")
        self.assertEqual(saved.billing_email, "colleen@example.com")
        self.assertEqual(saved.signed_place, "Cape Town")
        self.assertTrue(bytes(saved.signature_png).startswith(b"\x89PNG"))
        self.assertTrue(bytes(saved.pdf).startswith(b"%PDF"))
        self.assertIn("Creator Concierge (Pty) Ltd", FakeHTML.last)
        self.assertIn("Authorised signatory", FakeHTML.last)
        self.assertIn("Cape Town", FakeHTML.last)
        self.assertIn("data:image/png;base64,", FakeHTML.last)
        self.assertNotIn('id="signature-pad"', FakeHTML.last)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("colleen@example.com", mail.outbox[0].to)
        filename, content, mime = mail.outbox[0].attachments[0]
        self.assertEqual(filename, "Colleen-Alves-signed-proposal.pdf")
        self.assertEqual(mime, "application/pdf")
        self.assertTrue(content.startswith(b"%PDF"))

        page = self.client.get("/proposals/colleen/signed/")
        self.assertContains(page, "Your signed proposal is downloading.")
        self.assertContains(page, 'id="signed-download"')
        download = self.client.get("/proposals/colleen/signed/?download=1")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/pdf")
        self.assertIn("Colleen-Alves-signed-proposal.pdf", download["Content-Disposition"])
        self.assertTrue(download.content.startswith(b"%PDF"))

    def test_missing_signature_is_rejected(self):
        response = self.client.post("/proposals/colleen/", {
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
        response = self.client.get("/proposals/colleen/signed/")
        self.assertRedirects(response, "/proposals/colleen/")

    def test_admin_opens_the_signed_pdf_from_the_console(self):
        self.client.post("/proposals/colleen/", {
            "legal_name": "Creator Concierge (Pty) Ltd",
            "billing_email": "colleen@example.com",
            "signature": TINY_PNG,
        })
        proposal = SignedProposal.objects.get()
        admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        viewer = User.objects.create_user("viewer", password="torque-test-pass-123")

        self.client.force_login(viewer)
        self.assertEqual(self.client.get(reverse("proposals")).status_code, 403)
        self.assertEqual(self.client.get(reverse("proposals_pdf", args=[proposal.pk])).status_code, 403)

        self.client.force_login(admin)
        listing = self.client.get(reverse("proposals"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Creator Concierge (Pty) Ltd")
        self.assertContains(listing, reverse("proposals_pdf", args=[proposal.pk]))
        pdf = self.client.get(reverse("proposals_pdf", args=[proposal.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertIn("inline", pdf["Content-Disposition"])
        self.assertTrue(pdf.content.startswith(b"%PDF"))
