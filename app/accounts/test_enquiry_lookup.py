import shutil
import socket
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import enquiry_lookup as lookup
from .enquiries import roll_out_enquiry
from .forms import ProjectApplicationForm
from .models import Company, ProjectApplication
from .tests import post_with_captcha

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

HOME = """<html><head>
<link rel="icon" href="/favicon.png">
<link rel="apple-touch-icon" href="/apple.png">
<meta property="og:image" content="https://acme.example/banner.jpg">
</head><body>
<header class="site-header"><a class="brand" href="/"><img src="/img/acme-logo.png" alt="Acme Plumbing"></a>
<nav><a href="/about/">About</a><a href="/contact-us/">Contact us</a></nav></header>
<main><p>Company registration 1999/000000/99 is mentioned in the body, not the footer.</p></main>
<div id="site-footer"><p>&copy; Acme Plumbing (Pty) Ltd. Reg No: 2019/123456/07</p>
{maps}</div>
</body></html>"""

CONTACT = """<html><body><h1>Contact</h1>
<form action="/send"><input name="email"></form>
<address>Unit 4, 12 Main Road<br>Observatory, Cape Town, 7925</address>
</body></html>"""

MAPS_PLACE = (
    "https://www.google.com/maps/place/Acme+Plumbing,+5+Long+Street,+Cape+Town,+8001/"
    "@-33.9200000,18.4200000,17z/data=!3m1!4b1!4m6!3m5!1s0x0:0x0!8m2!3d-33.9212345!4d18.4198765"
)


def public_dns(host, port, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


class FakeWeb:
    """Maps URLs to (status, headers, body). Unknown URLs are 404."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url, ip, timeout, max_bytes):
        self.calls.append(url)
        status, headers, body = self.pages.get(url, (404, {"content-type": "text/html"}, b"nope"))
        if isinstance(body, str):
            body = body.encode()
        return status, headers, body[:max_bytes], len(body) > max_bytes


def html(body):
    return (200, {"content-type": "text/html; charset=utf-8"}, body)


def image(body, kind="image/png"):
    return (200, {"content-type": kind}, body)


def redirect(location):
    return (302, {"location": location}, b"")


class TempMediaMixin:
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        super().tearDown()


def make_enquiry(**overrides):
    data = dict(
        name="Thandi", email="thandi@acme.example", company="Acme Plumbing",
        company_size="11-50", what_to_automate="Quotes", modules=["ai_team"],
        website="https://acme.example/",
    )
    data.update(overrides)
    return ProjectApplication.objects.create(**data)


class FormTests(TestCase):
    def payload(self, **overrides):
        data = {
            "name": "Alex", "email": "alex@example.com", "company": "Buyer Co",
            "company_link": "buyer.example.com", "company_size": "11-50",
            "number_of_employees": "5", "company_turnover": "R1m", "modules": ["ai_team"],
            "type_of_work": "Retail", "what_to_automate": "Invoices",
        }
        data.update(overrides)
        return data

    def test_form_has_one_required_field_with_exact_label(self):
        form = ProjectApplicationForm()
        self.assertEqual(form.fields["company_link"].label, "Company website or Google share link")
        self.assertTrue(form.fields["company_link"].required)
        self.assertNotIn("website", form.fields)
        self.assertNotIn("google_maps_url", form.fields)
        self.assertContains(self.client.get(reverse("home")), "Company website or Google share link")

    def test_website_or_share_link_is_required(self):
        response = post_with_captcha(self.client, reverse("home"), self.payload(company_link=""))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProjectApplication.objects.exists())
        self.assertIn("company_link", response.context["form"].errors)

    def test_bare_domain_is_normalised_to_https_website(self):
        post_with_captcha(self.client, reverse("home"), self.payload(company_link="buyer.example.com"))
        enquiry = ProjectApplication.objects.get()
        self.assertEqual(enquiry.website, "https://buyer.example.com")
        self.assertEqual(enquiry.google_maps_url, "")
        self.assertEqual(enquiry.lookup_status, "pending")

    def test_google_share_link_is_stored_as_maps_link(self):
        post_with_captcha(
            self.client, reverse("home"), self.payload(company_link="https://maps.app.goo.gl/AbCdEf123")
        )
        enquiry = ProjectApplication.objects.get()
        self.assertEqual(enquiry.google_maps_url, "https://maps.app.goo.gl/AbCdEf123")
        self.assertEqual(enquiry.google_maps_source, "submitted")
        self.assertEqual(enquiry.website, "")

    def test_invalid_values_rejected(self):
        for value in ("javascript:alert(1)", "ftp://buyer.example.com", "https://www.google.com/search?q=x",
                      "https://goo.gl/abc", "localhost", "not a url"):
            form = ProjectApplicationForm(data=self.payload(company_link=value))
            form.is_valid()
            self.assertIn("company_link", form.errors, value)

    def test_maps_url_recognition(self):
        for url in ("https://maps.app.goo.gl/x1", "https://goo.gl/maps/x1", "https://www.google.com/maps/place/A",
                    "https://maps.google.com/?q=-33.9,18.4", "https://www.google.co.za/maps/@-33.9,18.4,15z"):
            self.assertTrue(lookup.is_google_maps_url(url), url)
        for url in ("https://google.com/", "https://evil.example/maps/place/x", "https://goo.gl/abc",
                    "https://maps.app.goo.gl/"):
            self.assertFalse(lookup.is_google_maps_url(url), url)


class ExtractionTests(TestCase):
    def test_registration_number_only_from_footer(self):
        page = lookup.parse_page(HOME.format(maps=""), "https://acme.example/")
        self.assertEqual(lookup.find_registration_number(page), "2019/123456/07")
        no_footer = lookup.parse_page("<p>Reg No: 2019/123456/07</p>", "https://acme.example/")
        self.assertEqual(lookup.find_registration_number(no_footer), "")

    def test_labelled_registration_in_footer_element(self):
        page = lookup.parse_page("<footer>Company registration number: K2015123456</footer>", "https://a.example/")
        self.assertEqual(lookup.find_registration_number(page), "K2015123456")
        page = lookup.parse_page("<footer>Registered trademark of Acme. Kind regards</footer>", "https://a.example/")
        self.assertEqual(lookup.find_registration_number(page), "")

    def test_contact_page_address_from_address_element(self):
        page = lookup.parse_page(CONTACT, "https://acme.example/contact-us/")
        self.assertEqual(lookup.find_address(page), "Unit 4, 12 Main Road, Observatory, Cape Town, 7925")

    def test_contact_page_address_from_json_ld(self):
        body = """<script type="application/ld+json">{"@type": "LocalBusiness", "address":
        {"@type": "PostalAddress", "streetAddress": "5 Long Street", "addressLocality": "Cape Town",
        "postalCode": "8001", "addressCountry": "ZA"}}</script><p>Hello</p>"""
        page = lookup.parse_page(body, "https://acme.example/contact/")
        self.assertEqual(lookup.find_address(page), "5 Long Street, Cape Town, 8001, ZA")

    def test_labelled_address_and_no_invented_address(self):
        page = lookup.parse_page("<p>Physical address:</p><p>7 Bree Street, Cape Town</p>", "https://a.example/")
        self.assertEqual(lookup.find_address(page), "7 Bree Street, Cape Town")
        page = lookup.parse_page("<p>Call us any time. We love plumbing.</p>", "https://a.example/")
        self.assertEqual(lookup.find_address(page), "")

    def test_contact_link_found_on_same_site(self):
        page = lookup.parse_page(HOME.format(maps=""), "https://acme.example/")
        self.assertEqual(lookup.find_contact_url(page, "https://acme.example/"), "https://acme.example/contact-us/")

    def test_logo_selection_order(self):
        page = lookup.parse_page(HOME.format(maps=""), "https://acme.example/")
        candidates = lookup.find_logo_candidates(page)
        self.assertEqual(candidates[0], ("https://acme.example/img/acme-logo.png", "header logo"))
        sources = [source for _, source in candidates]
        self.assertLess(sources.index("apple-touch-icon"), sources.index("favicon"))
        self.assertEqual(sources[-1], "og:image")

    def test_svg_logo_skipped_and_falls_back(self):
        body = ('<header><img class="logo" src="/logo.svg"></header>'
                '<link rel="apple-touch-icon" href="/apple.png">')
        page = lookup.parse_page(body, "https://acme.example/")
        self.assertEqual(lookup.find_logo_candidates(page)[0], ("https://acme.example/apple.png", "apple-touch-icon"))

    def test_maps_links_found_in_links_and_iframes(self):
        body = ('<footer><a href="https://maps.app.goo.gl/Share1">Find us</a></footer>'
                '<iframe src="https://www.google.com/maps/embed?pb=!1m18"></iframe>'
                '<a href="https://www.google.com/search?q=acme">search</a>')
        page = lookup.parse_page(body, "https://acme.example/")
        self.assertEqual(
            lookup.find_maps_links(page),
            ["https://maps.app.goo.gl/Share1", "https://www.google.com/maps/embed?pb=!1m18"],
        )


class MapsParsingTests(TestCase):
    def test_place_url_gives_name_address_and_exact_coordinates(self):
        data = lookup.parse_maps_url(MAPS_PLACE)
        self.assertEqual(data["name"], "Acme Plumbing")
        self.assertEqual(data["address"], "5 Long Street, Cape Town, 8001")
        self.assertEqual(data["lat"], Decimal("-33.921235"))
        self.assertEqual(data["lng"], Decimal("18.419877"))

    def test_query_and_viewport_urls(self):
        data = lookup.parse_maps_url("https://maps.google.com/?q=-33.9249,18.4241")
        self.assertEqual((data["lat"], data["lng"]), (Decimal("-33.924900"), Decimal("18.424100")))
        data = lookup.parse_maps_url("https://www.google.com/maps/@-26.2041,28.0473,12z")
        self.assertEqual(data["lat"], Decimal("-26.204100"))
        data = lookup.parse_maps_url("https://www.google.com/maps/search/?api=1&query=Acme+Plumbing")
        self.assertEqual(data["name"], "Acme Plumbing")
        self.assertIsNone(data["lat"])

    def test_out_of_range_coordinates_ignored(self):
        data = lookup.parse_maps_url("https://www.google.com/maps/@-133.9,18.4,12z")
        self.assertIsNone(data["lat"])

    @patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
    def test_short_link_redirect_followed_to_google_only(self, _dns):
        web = FakeWeb({
            "https://maps.app.goo.gl/Share1": redirect(MAPS_PLACE),
            MAPS_PLACE: html('<meta property="og:title" content="Acme Plumbing · 5 Long Street, Cape Town, 8001">'),
        })
        with patch("accounts.enquiry_lookup._raw_get", web):
            data = lookup.lookup_maps("https://maps.app.goo.gl/Share1", lookup.Budget(), [])
        self.assertEqual(data["name"], "Acme Plumbing")
        self.assertEqual(data["lat"], Decimal("-33.921235"))

        notes = []
        web = FakeWeb({"https://maps.app.goo.gl/Evil": redirect("https://evil.example/steal")})
        with patch("accounts.enquiry_lookup._raw_get", web):
            data = lookup.lookup_maps("https://maps.app.goo.gl/Evil", lookup.Budget(), notes)
        self.assertNotIn("https://evil.example/steal", web.calls)
        self.assertTrue(any("not allowed" in note for note in notes))

    @patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
    def test_maps_page_meta_used_when_url_has_no_place(self, _dns):
        url = "https://maps.app.goo.gl/Share2"
        final = "https://www.google.com/maps?cid=123"
        web = FakeWeb({
            url: redirect(final),
            final: html('<meta property="og:title" content="Acme · 9 Loop St, Cape Town">'
                        '<meta property="og:image" content="https://maps.google.com/maps/api/staticmap?center=-33.91%2C18.41&amp;zoom=15">'),
        })
        with patch("accounts.enquiry_lookup._raw_get", web):
            data = lookup.lookup_maps(url, lookup.Budget(), [])
        self.assertEqual((data["name"], data["address"]), ("Acme", "9 Loop St, Cape Town"))
        self.assertEqual(data["lat"], Decimal("-33.910000"))


class SsrfTests(TestCase):
    def test_loopback_and_private_literals_refused(self):
        for url in ("http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/", "http://192.168.1.1/",
                    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://0.0.0.0/",
                    "http://224.0.0.1/", "http://[::ffff:127.0.0.1]/"):
            with patch("accounts.enquiry_lookup._raw_get") as raw:
                with self.assertRaises(lookup.Blocked, msg=url):
                    lookup.fetch(url, lookup.Budget())
                raw.assert_not_called()

    def test_hostname_resolving_to_private_ip_refused(self):
        def private(host, port, *a, **k):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port))]

        with patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=private), \
                patch("accounts.enquiry_lookup._raw_get") as raw:
            with self.assertRaises(lookup.Blocked):
                lookup.fetch("https://sneaky.example/", lookup.Budget())
            raw.assert_not_called()

    def test_mixed_public_and_private_answer_refused(self):
        def mixed(host, port, *a, **k):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        with patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=mixed):
            with self.assertRaises(lookup.Blocked):
                lookup.check_url("https://mixed.example/")

    @patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
    def test_redirect_to_internal_address_refused(self, _dns):
        web = FakeWeb({"https://acme.example/": redirect("http://127.0.0.1:8000/admin/")})
        with patch("accounts.enquiry_lookup._raw_get", web):
            with self.assertRaises(lookup.Blocked):
                lookup.fetch("https://acme.example/", lookup.Budget())
        self.assertEqual(web.calls, ["https://acme.example/"])

    def test_non_http_schemes_and_credentials_refused(self):
        for url in ("file:///etc/passwd", "ftp://acme.example/", "gopher://acme.example/",
                    "https://user:pass@acme.example/"):
            with self.assertRaises(lookup.Blocked, msg=url):
                lookup.check_url(url)

    @patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
    def test_redirect_limit(self, _dns):
        pages = {f"https://acme.example/{i}": redirect(f"https://acme.example/{i + 1}") for i in range(10)}
        with patch("accounts.enquiry_lookup._raw_get", FakeWeb(pages)):
            with self.assertRaises(lookup.LookupError_):
                lookup.fetch("https://acme.example/0", lookup.Budget())


@patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
class LookupEnquiryTests(TempMediaMixin, TestCase):
    def site(self, maps=""):
        return {
            "https://acme.example/": html(HOME.format(maps=maps)),
            "https://acme.example/contact-us/": html(CONTACT),
            "https://acme.example/img/acme-logo.png": image(PNG),
            "https://acme.example/apple.png": image(PNG),
        }

    def test_website_without_maps_link_uses_contact_address(self, _dns):
        enquiry = make_enquiry()
        with patch("accounts.enquiry_lookup._raw_get", FakeWeb(self.site())):
            lookup.lookup_enquiry(enquiry)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.registration_number, "2019/123456/07")
        self.assertEqual(enquiry.address, "Unit 4, 12 Main Road, Observatory, Cape Town, 7925")
        self.assertEqual(enquiry.google_maps_url, "")
        self.assertEqual(enquiry.logo_source_url, "https://acme.example/img/acme-logo.png")
        self.assertTrue(enquiry.logo.name.endswith(".png"))
        self.assertEqual(enquiry.lookup_status, "done")

    def test_share_link_found_on_website_is_preferred_for_location_and_address(self, _dns):
        pages = self.site(maps='<a href="https://maps.app.goo.gl/Share1">Directions</a>')
        pages["https://maps.app.goo.gl/Share1"] = redirect(MAPS_PLACE)
        pages[MAPS_PLACE] = html("<title>Google Maps</title>")
        enquiry = make_enquiry()
        with patch("accounts.enquiry_lookup._raw_get", FakeWeb(pages)):
            lookup.lookup_enquiry(enquiry)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.google_maps_url, "https://maps.app.goo.gl/Share1")
        self.assertEqual(enquiry.google_maps_source, "website")
        self.assertEqual(enquiry.address, "5 Long Street, Cape Town, 8001")
        self.assertEqual(enquiry.latitude, Decimal("-33.921235"))
        self.assertEqual(enquiry.location, "Acme Plumbing (-33.921235, 18.419877)")
        # Logo and registration still come from the website.
        self.assertEqual(enquiry.registration_number, "2019/123456/07")
        self.assertTrue(enquiry.logo)

    def test_submitted_share_link_used_without_website(self, _dns):
        enquiry = make_enquiry(website="", google_maps_url=MAPS_PLACE, google_maps_source="submitted")
        pages = {MAPS_PLACE: html("<title>Google Maps</title>")}
        with patch("accounts.enquiry_lookup._raw_get", FakeWeb(pages)):
            lookup.lookup_enquiry(enquiry)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.google_maps_source, "submitted")
        self.assertEqual(enquiry.address, "5 Long Street, Cape Town, 8001")
        self.assertEqual(enquiry.longitude, Decimal("18.419877"))

    def test_logo_rejects_svg_and_oversize(self, _dns):
        pages = self.site()
        pages["https://acme.example/img/acme-logo.png"] = image(SVG, "image/svg+xml")
        pages["https://acme.example/apple.png"] = image(PNG + b"\x00" * lookup.MAX_LOGO_BYTES)
        pages["https://acme.example/favicon.png"] = image(JPEG, "image/jpeg")
        enquiry = make_enquiry()
        with patch("accounts.enquiry_lookup._raw_get", FakeWeb(pages)):
            lookup.lookup_enquiry(enquiry)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.logo_source_url, "https://acme.example/favicon.png")
        self.assertTrue(enquiry.logo.name.endswith(".jpg"))

    def test_unreachable_site_is_recorded_not_raised(self, _dns):
        enquiry = make_enquiry()
        with patch("accounts.enquiry_lookup._raw_get", side_effect=OSError("down")):
            lookup.lookup_enquiry(enquiry)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.lookup_status, "failed")
        self.assertIn("could not fetch", enquiry.lookup_note)


class SubmissionTests(TestCase):
    def payload(self):
        return {
            "name": "Alex", "email": "alex@example.com", "company": "Buyer Co",
            "company_link": "buyer.example.com", "company_size": "11-50",
            "number_of_employees": "5", "company_turnover": "R1m", "modules": ["ai_team"],
            "type_of_work": "Retail", "what_to_automate": "Invoices",
        }

    @override_settings(ENQUIRY_LOOKUP_ENABLED=True, ENQUIRY_LOOKUP_ASYNC=False)
    @patch("accounts.enquiry_lookup.socket.getaddrinfo", side_effect=public_dns)
    def test_lookup_failure_does_not_prevent_saving(self, _dns):
        with patch("accounts.enquiry_lookup._raw_get", side_effect=OSError("down")):
            response = post_with_captcha(self.client, reverse("home"), self.payload())
        self.assertEqual(response.status_code, 302)
        enquiry = ProjectApplication.objects.get()
        self.assertEqual(enquiry.lookup_status, "failed")

    @override_settings(ENQUIRY_LOOKUP_ENABLED=True, ENQUIRY_LOOKUP_ASYNC=False)
    def test_lookup_crash_does_not_prevent_saving(self):
        with patch("accounts.enquiry_lookup.lookup_enquiry", side_effect=RuntimeError("boom")):
            response = post_with_captcha(self.client, reverse("home"), self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ProjectApplication.objects.exists())

    def test_notification_email_includes_website(self):
        from django.core import mail

        post_with_captcha(self.client, reverse("home"), self.payload())
        notify = [m for m in mail.outbox if "alex@example.com" not in m.to][0]
        self.assertIn("Website: https://buyer.example.com", notify.body)


class RollOutCopiesLookupFieldsTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)

    def lookup_enquiry(self, **overrides):
        enquiry = make_enquiry(
            google_maps_url="https://maps.app.goo.gl/Share1", google_maps_source="website",
            registration_number="2019/123456/07", address="5 Long Street, Cape Town",
            location="Acme Plumbing (-33.921235, 18.419877)", latitude=Decimal("-33.921235"),
            longitude=Decimal("18.419877"), logo_source_url="https://acme.example/img/acme-logo.png",
            **overrides,
        )
        enquiry.logo.save("acme-plumbing.png", ContentFile(PNG), save=True)
        return enquiry

    def test_new_company_gets_all_lookup_fields_and_logo_copy(self):
        enquiry = self.lookup_enquiry()
        _, created, details = roll_out_enquiry(enquiry.pk, self.admin)
        self.assertTrue(created)
        company = details["company"]
        company.refresh_from_db()
        self.assertEqual(company.website, "https://acme.example/")
        self.assertEqual(company.google_maps_url, "https://maps.app.goo.gl/Share1")
        self.assertEqual(company.registration_number, "2019/123456/07")
        self.assertEqual(company.address, "5 Long Street, Cape Town")
        self.assertEqual(company.latitude, Decimal("-33.921235"))
        self.assertEqual(company.longitude, Decimal("18.419877"))
        self.assertEqual(company.location, "Acme Plumbing (-33.921235, 18.419877)")
        self.assertTrue(company.logo.name.startswith("company_logos/"))
        self.assertNotEqual(company.logo.name, enquiry.logo.name)
        with company.logo.open("rb") as handle:
            self.assertEqual(handle.read(), PNG)

    def test_existing_company_fields_are_not_overwritten(self):
        existing = Company.objects.create(
            brand_name="Acme Plumbing", legal_name="Acme Plumbing (Pty) Ltd",
            address="1 Old Road, Durban", registration_number="2001/000001/07",
        )
        existing.logo.save("existing.png", ContentFile(JPEG), save=True)
        enquiry = self.lookup_enquiry()
        _, _, details = roll_out_enquiry(enquiry.pk, self.admin)
        existing.refresh_from_db()
        self.assertEqual(existing.address, "1 Old Road, Durban")
        self.assertEqual(existing.registration_number, "2001/000001/07")
        self.assertEqual(existing.google_maps_url, "https://maps.app.goo.gl/Share1")
        with existing.logo.open("rb") as handle:
            self.assertEqual(handle.read(), JPEG)
        self.assertIn("address", details["kept"])
        self.assertIn("logo", details["kept"])

    def test_enquiries_tab_shows_lookup_fields(self):
        self.lookup_enquiry()
        client = Client(HTTP_HOST="localhost")
        client.login(username="boss", password="torque-test-pass-123")
        html_text = client.get(reverse("enquiries")).content.decode()
        for text in ("https://acme.example/", "https://maps.app.goo.gl/Share1", "Found on the website",
                     "2019/123456/07", "5 Long Street, Cape Town", "-33.921235", "enquiry_logos/",
                     "Look up again"):
            self.assertIn(text, html_text)

    def test_company_form_edits_lookup_fields_and_rejects_svg(self):
        company = Company.objects.create(brand_name="Acme", legal_name="Acme")
        client = Client(HTTP_HOST="localhost")
        client.login(username="boss", password="torque-test-pass-123")
        page = client.get(reverse("companies_detail", args=[company.pk]))
        self.assertContains(page, 'enctype="multipart/form-data"')
        for name in ("website", "google_maps_url", "logo", "registration_number", "address",
                     "location", "latitude", "longitude"):
            self.assertContains(page, f'name="{name}"')
        data = {"brand_name": "Acme", "legal_name": "Acme", "settings": "{}", "modules": "[]",
                "address": "9 Loop St, Cape Town", "registration_number": "2020/111111/07"}
        svg = ContentFile(SVG, name="logo.svg")
        response = client.post(reverse("companies_detail", args=[company.pk]), {**data, "logo": svg})
        self.assertEqual(response.status_code, 200)
        self.assertIn("logo", response.context["form"].errors)
        png = ContentFile(PNG, name="logo.png")
        response = client.post(reverse("companies_detail", args=[company.pk]), {**data, "logo": png})
        self.assertEqual(response.status_code, 302)
        company.refresh_from_db()
        self.assertEqual(company.address, "9 Loop St, Cape Town")
        self.assertTrue(company.logo.name.startswith("company_logos/"))
