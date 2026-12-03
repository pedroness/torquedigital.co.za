from django.contrib.auth.models import Group, User
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .enquiries import roll_out_enquiry
from .models import ClientCompany, ClientProfile, Company, ProjectApplication, Rollout
from .permissions import ROLLOUT_GROUP_NAME, is_admin_user


class ClientCompanyLinkTests(TestCase):
    def setUp(self):
        self.http = Client(HTTP_HOST="localhost", enforce_csrf_checks=False)
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.user = User.objects.create_user("client1", password="torque-test-pass-123")
        self.user.groups.add(Group.objects.get_or_create(name=ROLLOUT_GROUP_NAME)[0])
        self.profile = self.user.client_profile
        self.c1 = Company.objects.create(brand_name="Alpha", legal_name="Alpha Ltd")
        self.c2 = Company.objects.create(brand_name="Beta", legal_name="Beta Ltd")
        self.c3 = Company.objects.create(brand_name="Gamma", legal_name="Gamma Ltd")
        self.http.login(username="boss", password="torque-test-pass-123")
        self.url = reverse("clients_detail", args=[self.profile.pk])

    def add(self, company, owner=False):
        data = {"company": str(company.pk)}
        if owner:
            data["is_owner"] = "on"
        return self.http.post(reverse("clients_company_add", args=[self.profile.pk]), data)

    def test_one_client_linked_to_multiple_companies(self):
        for company in (self.c1, self.c2, self.c3):
            self.assertRedirects(self.add(company), self.url)
        self.assertEqual(set(self.profile.companies.all()), {self.c1, self.c2, self.c3})
        self.assertFalse(ClientCompany.objects.filter(is_owner=True).exists())
        self.assertEqual(set(self.c1.clients.all()), {self.profile})

    def test_link_is_unique_per_client_and_company(self):
        ClientCompany.objects.create(client=self.profile, company=self.c1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClientCompany.objects.create(client=self.profile, company=self.c1)

    def test_owner_flag_is_per_link_and_several_clients_can_own_one_company(self):
        self.add(self.c1, owner=True)
        self.add(self.c2)
        self.assertTrue(ClientCompany.objects.get(client=self.profile, company=self.c1).is_owner)
        self.assertFalse(ClientCompany.objects.get(client=self.profile, company=self.c2).is_owner)
        other = User.objects.create_user("client2")
        other.groups.add(Group.objects.get(name=ROLLOUT_GROUP_NAME))
        ClientCompany.objects.create(client=other.client_profile, company=self.c1, is_owner=True)
        self.assertEqual(ClientCompany.objects.filter(company=self.c1, is_owner=True).count(), 2)

    def test_owner_boxes_save_for_several_companies_and_untick(self):
        self.add(self.c1)
        self.add(self.c2)
        link1 = ClientCompany.objects.get(client=self.profile, company=self.c1)
        link2 = ClientCompany.objects.get(client=self.profile, company=self.c2)
        url = reverse("clients_company_owners", args=[self.profile.pk])
        self.http.post(url, {"owner": [str(link1.pk), str(link2.pk)]})
        link1.refresh_from_db(); link2.refresh_from_db()
        self.assertTrue(link1.is_owner and link2.is_owner)
        self.http.post(url, {"owner": [str(link2.pk)]})
        link1.refresh_from_db(); link2.refresh_from_db()
        self.assertFalse(link1.is_owner)
        self.assertTrue(link2.is_owner)

    def test_admin_can_remove_a_link(self):
        self.add(self.c1)
        link = ClientCompany.objects.get()
        self.http.post(reverse("clients_company_remove", args=[self.profile.pk, link.pk]))
        self.assertFalse(ClientCompany.objects.exists())
        self.assertTrue(Company.objects.filter(pk=self.c1.pk).exists())

    def test_client_page_shows_links_owner_and_add_form(self):
        self.add(self.c1, owner=True)
        html = self.http.get(self.url).content.decode()
        self.assertIn("Linked companies", html)
        self.assertIn("Alpha", html)
        self.assertIn("checked", html)
        self.assertIn("Link company", html)
        self.assertIn('name="address"', html)
        self.assertIn("Google share link", html)
        # Already linked companies are not offered again.
        add_form = self.http.get(self.url).context["add_form"]
        self.assertNotIn(self.c1, add_form.fields["company"].queryset)

    def test_address_and_google_share_saved_on_client_profile(self):
        response = self.http.post(
            self.url,
            {"name": "Client One", "company": "Alpha", "phone": "", "address": "1 Main Rd, Cape Town",
             "google_maps_url": "https://maps.app.goo.gl/Abc123"},
        )
        self.assertRedirects(response, self.url)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.address, "1 Main Rd, Cape Town")
        self.assertEqual(self.profile.google_maps_url, "https://maps.app.goo.gl/Abc123")
        self.assertEqual(ClientProfile._meta.get_field("google_maps_url").verbose_name, "Google share link")
        self.assertEqual(self.profile.company, "Alpha")  # the text field is kept

    def test_non_admin_cannot_set_links(self):
        self.http.logout()
        self.http.login(username="client1", password="torque-test-pass-123")
        self.assertEqual(self.add(self.c1).status_code, 403)
        self.assertFalse(ClientCompany.objects.exists())

    def test_company_page_shows_linked_clients_and_owner(self):
        self.add(self.c1, owner=True)
        html = self.http.get(reverse("companies_detail", args=[self.c1.pk])).content.decode()
        self.assertIn("Linked clients", html)
        self.assertIn("Owner", html)


class RollOutClientTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.enquiry = ProjectApplication.objects.create(
            name="Thandi Nkosi", email="Thandi@Acme.example", company="Acme Plumbing",
            company_size="11-50", what_to_automate="Quotes", modules=["ai_team"],
            address="12 Main Rd, Cape Town", google_maps_url="https://maps.app.goo.gl/Share1",
        )

    def roll(self, enquiry=None):
        return roll_out_enquiry((enquiry or self.enquiry).pk, self.admin)

    def test_creates_client_and_company_links_and_marks_owner(self):
        _, created, details = self.roll()
        self.assertTrue(created)
        company = Company.objects.get()
        user = User.objects.get(email__iexact="thandi@acme.example")
        profile = user.client_profile
        self.assertEqual(user.username, "thandi@acme.example")
        self.assertEqual(profile.name, "Thandi Nkosi")
        self.assertEqual(profile.company, "Acme Plumbing")
        self.assertEqual(profile.address, "12 Main Rd, Cape Town")
        self.assertEqual(profile.google_maps_url, "https://maps.app.goo.gl/Share1")
        link = ClientCompany.objects.get(client=profile, company=company)
        self.assertTrue(link.is_owner)
        self.assertTrue(details["client_created"])
        self.assertEqual(Rollout.objects.get().home_company, company)
        self.assertTrue(user.groups.filter(name=ROLLOUT_GROUP_NAME).exists())

    def test_new_client_user_is_not_staff_or_admin_and_has_no_usable_password(self):
        self.roll()
        user = User.objects.get(email__iexact="thandi@acme.example")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(is_admin_user(user))
        self.assertFalse(user.has_usable_password())
        self.assertFalse(User.objects.filter(username="admin").exists())

    def test_client_appears_on_clients_page(self):
        self.roll()
        http = Client(HTTP_HOST="localhost")
        http.login(username="boss", password="torque-test-pass-123")
        self.assertContains(http.get(reverse("clients_list")), "Thandi Nkosi")

    def test_existing_client_matched_by_email_and_filled_fields_kept(self):
        user = User.objects.create_user("thandi", email="thandi@acme.example")
        profile = user.client_profile
        profile.name = "T. Nkosi"
        profile.company = "Old Co"
        profile.address = "Kept Address"
        profile.save()
        self.roll()
        self.assertEqual(User.objects.filter(email__iexact="thandi@acme.example").count(), 1)
        profile.refresh_from_db()
        self.assertEqual(profile.name, "T. Nkosi")
        self.assertEqual(profile.company, "Old Co")
        self.assertEqual(profile.address, "Kept Address")
        self.assertEqual(profile.google_maps_url, "https://maps.app.goo.gl/Share1")  # was empty
        self.assertTrue(ClientCompany.objects.get(client=profile).is_owner)
        self.assertTrue(user.groups.filter(name=ROLLOUT_GROUP_NAME).exists())

    def test_existing_filled_company_fields_are_kept(self):
        company = Company.objects.create(
            brand_name="Acme Plumbing", legal_name="Acme Plumbing (Pty) Ltd", address="Kept Company Address"
        )
        self.roll()
        company.refresh_from_db()
        self.assertEqual(company.address, "Kept Company Address")
        self.assertEqual(company.google_maps_url, "https://maps.app.goo.gl/Share1")

    def test_existing_owner_is_not_replaced_and_no_second_owner_added(self):
        company = Company.objects.create(brand_name="Acme Plumbing", legal_name="Acme Plumbing")
        boss_user = User.objects.create_user("owner1", email="owner@acme.example")
        ClientCompany.objects.create(client=boss_user.client_profile, company=company, is_owner=True)
        _, _, details = self.roll()
        new_user = User.objects.get(email__iexact="thandi@acme.example")
        link = ClientCompany.objects.get(client=new_user.client_profile, company=company)
        self.assertFalse(link.is_owner)
        self.assertTrue(details["other_owner"])
        self.assertEqual(ClientCompany.objects.filter(company=company, is_owner=True).count(), 1)

    def test_existing_link_owner_flag_is_not_changed(self):
        company = Company.objects.create(brand_name="Acme Plumbing", legal_name="Acme Plumbing")
        user = User.objects.create_user("thandi", email="thandi@acme.example")
        ClientCompany.objects.create(client=user.client_profile, company=company, is_owner=False)
        self.roll()
        self.assertFalse(ClientCompany.objects.get(client=user.client_profile, company=company).is_owner)

    def test_second_roll_out_does_nothing_more(self):
        self.roll()
        _, created, _ = self.roll()
        self.assertFalse(created)
        self.assertEqual(Rollout.objects.count(), 1)
        self.assertEqual(ClientCompany.objects.count(), 1)
        self.assertEqual(User.objects.filter(email__iexact="thandi@acme.example").count(), 1)

    def test_username_collision_gets_a_suffix(self):
        User.objects.create_user("thandi@acme.example", email="someone-else@example.com")
        self.roll()
        self.assertTrue(User.objects.filter(username="thandi@acme.example-2", email__iexact="thandi@acme.example").exists())
