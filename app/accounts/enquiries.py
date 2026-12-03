"""Enquiries tab: roll an enquiry (ProjectApplication) out into a rollout.

Pressing "Roll out" on an enquiry:

* finds the Company with the enquiry's company name (brand or legal name,
  case-insensitive) or creates it, and copies the enquiry's fields onto it,
* finds the client for the enquiry's email (or creates a client user with an
  unusable password in the "rollout" group), fills empty client fields, links
  the client to the company and makes them its owner when it has none,
* creates a Rollout named after the enquiry's company, dated today in
  Africa/Johannesburg, with that Company as the rollout's home company,
* links the enquiry to the rollout, so a second press does nothing.

Fields already filled on an existing Company are never overwritten.
"""

import os

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .bible import record_admin_change
from .models import ClientCompany, ClientProfile, Company, ProjectApplication, Rollout
from .permissions import ROLLOUT_GROUP_NAME, is_agent_user

# (enquiry field, Company field). The enquiry's contact person is not the company.
FIELD_MAP = [
    ("company", "brand_name"),
    ("company", "legal_name"),
    ("name", "contact_name"),
    ("email", "contact_email"),
    ("company_size", "company_size"),
    ("number_of_employees", "number_of_employees"),
    ("company_turnover", "company_turnover"),
    ("type_of_work", "type_of_work"),
    ("modules", "modules"),
    ("what_to_automate", "what_to_automate"),
    ("website", "website"),
    ("google_maps_url", "google_maps_url"),
    ("logo_source_url", "logo_source_url"),
    ("registration_number", "registration_number"),
    ("address", "address"),
    ("location", "location"),
    ("latitude", "latitude"),
    ("longitude", "longitude"),
]


def _empty(value):
    return value is None or value == "" or value == [] or value == {}


def _change(model, obj, action, fields=None, **extra):
    entry = {"model": model, "id": str(obj.pk), "label": str(obj), "action": action}
    if fields:
        entry["fields"] = fields
    entry.update(extra)
    return entry


def _find_company(name):
    return (
        Company.objects.filter(Q(brand_name__iexact=name) | Q(legal_name__iexact=name))
        .order_by("brand_name", "pk")
        .first()
    )


def _fill_company(company, enquiry):
    """Copy enquiry fields into empty Company fields. Returns (filled, kept)."""
    filled, kept = {}, []
    for source, target in FIELD_MAP:
        new = getattr(enquiry, source)
        if isinstance(new, str):
            new = new.strip()
        if _empty(new):
            continue
        current = getattr(company, target)
        if _empty(current):
            setattr(company, target, list(new) if isinstance(new, list) else new)
            filled[target] = {
                "from": None,
                "to": new if isinstance(new, (str, int, list)) else str(new),
            }
        elif current != new and target not in ("brand_name", "legal_name"):
            kept.append(target)
    # The logo file is copied (not shared) so either record can change it later.
    if enquiry.logo:
        if not company.logo:
            try:
                with enquiry.logo.open("rb") as handle:
                    data = handle.read()
            except (FileNotFoundError, OSError):
                data = None  # file missing from media; nothing to copy
            if data:
                company.logo.save(os.path.basename(enquiry.logo.name), ContentFile(data), save=False)
                filled["logo"] = {"from": None, "to": company.logo.name}
        else:
            kept.append("logo")
    return filled, kept


def _unique_username(email):
    base = (email or "client").strip().lower()[:150]
    username, number = base, 1
    while User.objects.filter(username__iexact=username).exists():
        number += 1
        suffix = f"-{number}"
        username = base[: 150 - len(suffix)] + suffix
    return username


def _client_user(enquiry):
    """The Django user for the enquiry's email. Returns (user, created)."""
    email = enquiry.email.strip()
    user = User.objects.filter(email__iexact=email).order_by("pk").first()
    if user is not None:
        return user, False
    parts = enquiry.name.strip().split()
    # create_user without a password sets an unusable one; nothing is emailed or shown.
    user = User.objects.create_user(
        username=_unique_username(email),
        email=email,
        password=None,
        first_name=(parts[0] if parts else "")[:150],
        last_name=(" ".join(parts[1:]) if len(parts) > 1 else "")[:150],
    )
    return user, True


def _populate_client(enquiry, company):
    """Create or update the client for the enquiry and link it to the company.

    Only empty client fields are filled. The link's owner flag is set only when
    the link is new and the company has no owner yet; an existing link, or a
    company with another owner, is left as an admin set it.
    """
    user, user_created = _client_user(enquiry)
    if not is_agent_user(user):
        user.groups.add(Group.objects.get_or_create(name=ROLLOUT_GROUP_NAME)[0])
    profile, _ = ClientProfile.objects.get_or_create(
        user=user, defaults={"name": enquiry.name.strip() or user.get_username()}
    )
    wanted = {
        "name": enquiry.name.strip(),
        "company": enquiry.company.strip(),
        "address": enquiry.address.strip(),
        "google_maps_url": enquiry.google_maps_url.strip(),
    }
    filled = []
    for field, value in wanted.items():
        current = getattr(profile, field)
        # The signal gives a new profile the username as its name; that is a placeholder.
        placeholder = field == "name" and current == user.get_username()
        if value and (not current or placeholder):
            setattr(profile, field, value)
            filled.append(field)
    if filled:
        profile.save(update_fields=filled)

    Company.objects.select_for_update().get(pk=company.pk)
    owner_exists = ClientCompany.objects.filter(company=company, is_owner=True).exists()
    link, link_created = ClientCompany.objects.get_or_create(
        client=profile, company=company, defaults={"is_owner": not owner_exists}
    )
    return {
        "client": profile,
        "client_created": user_created,
        "client_filled": filled,
        "link_created": link_created,
        "is_owner": link.is_owner,
        "other_owner": owner_exists and not link.is_owner,
    }


def roll_out_enquiry(enquiry_pk, admin_user):
    """Roll one enquiry out. Returns (enquiry, created, details).

    ``created`` is False when the enquiry had already been rolled out; nothing
    is changed in that case.
    """
    with transaction.atomic():
        enquiry = ProjectApplication.objects.select_for_update().get(pk=enquiry_pk)
        if enquiry.rollout_id:
            return enquiry, False, {}

        name = enquiry.company.strip()
        company = _find_company(name)
        company_created = company is None
        if company_created:
            company = Company(brand_name="", legal_name="")
        filled, kept = _fill_company(company, enquiry)
        company.save()

        client_info = _populate_client(enquiry, company)
        client = client_info["client"]

        rollout = Rollout.objects.create(
            name=name, date=timezone.localdate(), home_company=company
        )
        enquiry.rollout = rollout
        enquiry.rolled_out_at = timezone.now()
        enquiry.process_status = ProjectApplication.STATUS_ROLLED_OUT
        enquiry.save(update_fields=["rollout", "rolled_out_at", "process_status"])

        changes = [
            _change(
                "company",
                company,
                "create" if company_created else "update",
                filled,
                source="enquiry",
                enquiry_id=enquiry.pk,
            ),
            _change(
                "client",
                client,
                "create" if client_info["client_created"] else "update",
                {name: {"from": None, "to": getattr(client, name)} for name in client_info["client_filled"]},
                source="enquiry",
                enquiry_id=enquiry.pk,
                company_id=str(company.pk),
                link_created=client_info["link_created"],
                is_owner=client_info["is_owner"],
            ),
            _change(
                "rollout",
                rollout,
                "create",
                source="enquiry",
                enquiry_id=enquiry.pk,
                home_company_id=str(company.pk),
            ),
        ]
        # Only a name change reaches an agent's Operating Bible; the contact and
        # profile fields do not, so existing agents are not re-versioned for them.
        names_changed = not company_created and ({"brand_name", "legal_name"} & set(filled))
        record_admin_change(admin_user, changes, company.agents.all() if names_changed else [])
        return enquiry, True, {
            "company": company,
            "company_created": company_created,
            "rollout": rollout,
            "filled": sorted(filled),
            "kept": kept,
            **client_info,
        }
