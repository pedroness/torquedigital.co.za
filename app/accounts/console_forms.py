"""Forms for the Rollouts, Agents and Companies console tabs."""

from django import forms
from django.core.files.uploadedfile import UploadedFile

from .enquiry_lookup import image_extension

from .models import (
    Agent,
    AgentServiceAccess,
    AgentWorkflow,
    Company,
    Connector,
    AgentType,
    AgentTypeServiceAccess,
    Rollout,
    Service,
    Workflow,
    WorkflowAction,
)

JSON_WIDGET = forms.Textarea(attrs={"rows": 8, "class": "mono", "spellcheck": "false"})


class RolloutForm(forms.ModelForm):
    class Meta:
        model = Rollout
        fields = ("name", "date", "home_company")
        widgets = {"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        help_texts = {
            "home_company": "The company this rollout is home to. Optional; agents keep their own home company.",
        }


class CompanyForm(forms.ModelForm):
    class Meta:
        model = Company
        fields = (
            "brand_name",
            "legal_name",
            "contact_name",
            "contact_email",
            "company_size",
            "company_turnover",
            "type_of_work",
            "what_to_automate",
            "website",
            "google_maps_url",
            "logo",
            "logo_source_url",
            "registration_number",
            "address",
            "location",
            "latitude",
            "longitude",
            "settings",
        )
        widgets = {
            "settings": JSON_WIDGET,
            "type_of_work": forms.Textarea(attrs={"rows": 3}),
            "what_to_automate": forms.Textarea(attrs={"rows": 4}),
            "address": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {
            "company_size": "Company size (number of employees)",
        }
        help_texts = {
            "settings": (
                "JSON object merged into this company's entry in each assigned agent's "
                'Operating Bible, e.g. {"domain": "example.co.za", "work_types_handled": ["Web"]}. '
                "Keys you leave out keep the template value. Never put secrets here."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Keep a previously saved free-text turnover selectable so editing the
        # company does not reject a value from before the range dropdown.
        self._legacy_turnover = ""
        current = ""
        if self.instance is not None:
            current = (self.instance.company_turnover or "").strip()
        if current:
            field = self.fields["company_turnover"]
            known = {value for value, _label in field.choices}
            if current not in known:
                field.choices = list(field.choices) + [(current, current)]
                self._legacy_turnover = current

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        posted = ""
        if self.is_bound:
            posted = (self.data.get(self.add_prefix("company_turnover")) or "").strip()
        # Model choice validation would reject the pre-dropdown free-text value
        # even after the form field has accepted it.
        if self._legacy_turnover and posted == self._legacy_turnover:
            exclude.add("company_turnover")
        return exclude

    def clean_settings(self):
        value = self.cleaned_data.get("settings")
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise forms.ValidationError("Settings must be a JSON object.")
        return value

    def clean_logo(self):
        """PNG, JPEG, GIF or WebP up to 2 MB. No SVG: media is served from our domain."""
        logo = self.cleaned_data.get("logo")
        if not isinstance(logo, UploadedFile):
            return logo  # unchanged, cleared (False) or empty
        if logo.size > 2_000_000:
            raise forms.ValidationError("The logo must be 2 MB or smaller.")
        head = logo.read(16)
        logo.seek(0)
        if not image_extension(head):
            raise forms.ValidationError("The logo must be a PNG, JPEG, GIF or WebP image.")
        return logo

class AgentForm(forms.ModelForm):
    companies = forms.ModelMultipleChoiceField(
        queryset=Company.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Companies this agent works for.",
    )
    home_company = forms.ModelChoiceField(
        queryset=Company.objects.all(),
        required=False,
        empty_label="No home company",
        help_text="Must be one of the ticked companies. One home company per agent.",
    )
    workflows = forms.ModelMultipleChoiceField(
        queryset=Workflow.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    can_alter_workflows = forms.ModelMultipleChoiceField(
        queryset=Workflow.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Can alter workflows",
        help_text=(
            "Workflows this agent may alter. Only these can be triggered by the agent "
            "through an incoming webhook. Must also be ticked under Workflows."
        ),
    )

    class Meta:
        model = Agent
        fields = (
            "rollout",
            "name",
            "title",
            "role",
            "agent_type",
            "job_specification",
            "picture",
            "birthday",
            "phone_number",
            "voice",
            "implementation_plan",
            "webhook_url",
            "webhook_secret_ref",
        )
        widgets = {
            "job_specification": forms.Textarea(attrs={"rows": 4}),
            "implementation_plan": forms.Textarea(attrs={"rows": 6}),
            "birthday": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }
        labels = {
            "webhook_secret_ref": "Webhook secret reference",
            "picture": "Picture URL",
            "implementation_plan": "Implementation plan (inception instructions)",
        }
        help_texts = {
            "implementation_plan": (
                "Originally sourced from the agent type's initial inception set (left blank on a new "
                "agent, it is filled from that set). Then updated for this agent. Onboard does not "
                "overwrite a plan already set for this agent."
            ),
            "role": "Job role, e.g. Operations. This is not the Django agent group, and not the agent type.",
            "agent_type": "Onboard triggers this type's initial inception set.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rollout"].empty_label = None
        self.fields["agent_type"].required = False
        self.fields["agent_type"].empty_label = "No agent type"
        if not self.instance._state.adding:
            self.fields["companies"].initial = list(
                self.instance.companies.values_list("pk", flat=True)
            )
            home = self.instance.home_company
            self.fields["home_company"].initial = home.pk if home else None
            self.fields["workflows"].initial = list(
                self.instance.workflows.values_list("pk", flat=True)
            )
            self.fields["can_alter_workflows"].initial = list(
                AgentWorkflow.objects.filter(agent=self.instance, can_alter=True).values_list(
                    "workflow_id", flat=True
                )
            )

    def clean(self):
        cleaned = super().clean()
        home = cleaned.get("home_company")
        companies = cleaned.get("companies") or []
        if home is not None and home not in companies:
            self.add_error("home_company", "Tick the home company under Companies too.")
        workflows = set(cleaned.get("workflows") or [])
        extra = [w for w in (cleaned.get("can_alter_workflows") or []) if w not in workflows]
        if extra:
            self.add_error("can_alter_workflows", "Tick these workflows under Workflows too.")
        return cleaned


class ServiceAccessForm(forms.ModelForm):
    service_name = forms.CharField(
        max_length=200,
        label="Service",
        help_text="Pick an existing service or type a new one.",
        widget=forms.TextInput(attrs={"list": "service-names"}),
    )
    operations = forms.CharField(
        required=False,
        label="Allowed operations",
        help_text="Comma separated, e.g. read, create_invoice, post_invoice",
    )

    class Meta:
        model = AgentServiceAccess
        fields = ("company", "credential_ref")
        labels = {"credential_ref": "Credential reference"}
        help_texts = {
            "credential_ref": "Vault reference only (e.g. vault://yebosmart/torque). Never a password.",
        }

    def __init__(self, *args, agent, **kwargs):
        self.agent = agent
        super().__init__(*args, **kwargs)
        self.fields["company"].queryset = agent.companies.all()
        self.fields["company"].required = False
        self.fields["company"].empty_label = "Shared scope (all assigned companies)"
        if not self.instance._state.adding:
            self.fields["service_name"].initial = self.instance.service.name
            self.fields["operations"].initial = ", ".join(self.instance.allowed_operations or [])
        self.service_names = list(Service.objects.values_list("name", flat=True))

    def clean_operations(self):
        raw = self.cleaned_data.get("operations") or ""
        return [op.strip() for op in raw.split(",") if op.strip()]

    def save(self, commit=True):
        grant = super().save(commit=False)
        grant.agent = self.agent
        grant.service, _ = Service.objects.get_or_create(name=self.cleaned_data["service_name"].strip())
        grant.allowed_operations = self.cleaned_data["operations"]
        grant.credential_ref = grant.credential_ref or None
        if commit:
            grant.save()
        return grant


class AgentTypeForm(forms.ModelForm):
    inception_workflows = forms.ModelMultipleChoiceField(
        queryset=Workflow.objects.filter(workflow_type=Workflow.TYPE_INCEPTION),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Initial inception set",
        help_text=(
            "Triggered when an administrator presses Onboard for an agent of this type. "
            "Only inception-type workflows appear here."
        ),
    )

    service_permissions = forms.CharField(
        required=False,
        label="Base service permissions",
        widget=forms.Textarea(attrs={"rows": 5, "placeholder": "Yebo360: create_invoice, post_invoice\nIMAP mailbox: blank_slate"}),
        help_text=(
            "One service per line as Service name: operation, operation. Every agent of this type gets these "
            "in addition to its own service access (read live; not copied to agents). No credentials here: "
            "an agent's credential reference lives on its own service access. Remove a line to remove the permission."
        ),
    )

    class Meta:
        model = AgentType
        fields = ("name", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}
        help_texts = {
            "name": "The agent type's name.",
            "description": "Optional description of this agent type.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["inception_workflows"].queryset = Workflow.objects.filter(
            workflow_type=Workflow.TYPE_INCEPTION
        )
        if not self.instance._state.adding:
            self.fields["inception_workflows"].initial = list(
                self.instance.inception_workflows.values_list("pk", flat=True)
            )
            self.fields["service_permissions"].initial = format_service_permissions(
                self.instance.service_permissions.select_related("service")
            )

    def clean_name(self):
        return (self.cleaned_data.get("name") or "").strip()

    def clean_service_permissions(self):
        parsed = {}
        for number, line in enumerate((self.cleaned_data.get("service_permissions") or "").splitlines(), 1):
            if not line.strip():
                continue
            name, _, ops = line.partition(":")
            name = name.strip()
            if not name:
                raise forms.ValidationError(f"Line {number}: the service name is missing.")
            if len(name) > 200:
                raise forms.ValidationError(f"Line {number}: the service name is too long.")
            if name.lower() in {k.lower() for k in parsed}:
                raise forms.ValidationError(f"Line {number}: {name} is listed twice.")
            parsed[name] = [op.strip() for op in ops.split(",") if op.strip()]
        return parsed

    def save(self, commit=True):
        agent_type = super().save(commit=commit)
        if commit:
            agent_type.inception_workflows.set(self.cleaned_data.get("inception_workflows") or [])
            self.save_service_permissions(agent_type)
        return agent_type

    def save_service_permissions(self, agent_type):
        wanted = self.cleaned_data.get("service_permissions") or {}
        keep = []
        for name, operations in wanted.items():
            service = Service.objects.filter(name__iexact=name).first() or Service.objects.create(name=name)
            row, _ = AgentTypeServiceAccess.objects.update_or_create(
                agent_type=agent_type, service=service, defaults={"allowed_operations": operations}
            )
            keep.append(row.pk)
        agent_type.service_permissions.exclude(pk__in=keep).delete()


def format_service_permissions(rows):
    return "\n".join(
        f"{row.service.name}: {', '.join(row.allowed_operations)}" if row.allowed_operations else row.service.name
        for row in rows
    )


class WorkflowForm(forms.ModelForm):
    class Meta:
        model = Workflow
        fields = ("name", "workflow_type", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class ConnectorForm(forms.ModelForm):
    class Meta:
        model = Connector
        fields = ("name",)
        help_texts = {
            "name": (
                "A connector has no credential of its own. A bot authenticates with its API key, and any "
                "service login a connector needs comes from the calling agent's service access."
            ),
        }


class WorkflowActionForm(forms.ModelForm):
    connectors = forms.ModelMultipleChoiceField(
        queryset=Connector.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Our tools this action uses. Used only when Connector enabled is ticked.",
    )

    class Meta:
        model = WorkflowAction
        fields = (
            "position", "name", "instruction", "judgment",
            "connector_enabled", "connectors", "connector_input_mapping",
        )
        widgets = {
            "instruction": forms.Textarea(attrs={"rows": 3}),
            "judgment": JSON_WIDGET,
            "connector_input_mapping": JSON_WIDGET,
        }
        labels = {"connector_enabled": "Connector enabled"}
        help_texts = {
            "position": "Order of this step in the workflow (1, 2, 3 …).",
            "judgment": (
                "JSON object with the rule the agent should apply at this step, e.g. "
                '{"rule": "If exactly one assigned company matches the work type, select it; '
                'otherwise ask the owner to confirm."}. Optional "requires": '
                '{"service": "Yebo360", "operation": "create_invoice"} makes the runner check '
                "that service permission before dispatch."
            ),
            "connector_enabled": (
                "Ticked: the agent is asked to use our tool (the connector). "
                "Unticked: the agent does the action itself."
            ),
            "connector_input_mapping": (
                'JSON object mapping connector inputs to run data, e.g. '
                '{"company_id": "billing_company.id", "invoice": "workflow.input.invoice"}'
            ),
        }

    def __init__(self, *args, workflow, **kwargs):
        self.workflow = workflow
        super().__init__(*args, **kwargs)

    def clean_connector_input_mapping(self):
        value = self.cleaned_data.get("connector_input_mapping")
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise forms.ValidationError("Connector input mapping must be a JSON object.")
        return value

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("connector_enabled") and not cleaned.get("connectors"):
            self.add_error("connectors", "Pick at least one connector, or untick Connector enabled.")
        return cleaned

    def clean_judgment(self):
        value = self.cleaned_data.get("judgment")
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise forms.ValidationError("Judgment must be a JSON object.")
        return value

    def clean_position(self):
        position = self.cleaned_data["position"]
        clash = WorkflowAction.objects.filter(workflow=self.workflow, position=position)
        if not self.instance._state.adding:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("Another action already uses this position.")
        return position

    def save(self, commit=True):
        action = super().save(commit=False)
        action.workflow = self.workflow
        if commit:
            action.save()
            self.save_m2m()
        return action


class SaveRolloutTemplateForm(forms.Form):
    name = forms.CharField(max_length=200, label="Template name")
    description = forms.CharField(
        required=False, widget=forms.Textarea(attrs={"rows": 3}), label="Description"
    )


class UseRolloutTemplateForm(forms.Form):
    """New names for a rollout created from a template, one field per company and agent slot."""

    rollout_name = forms.CharField(max_length=200, label="New rollout name")
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    replace_labels = forms.BooleanField(
        required=False,
        initial=True,
        label="Replace the old names in agent texts and company settings",
        help_text=(
            "Where the old rollout, company or agent names appear as whole words in an agent's title, role, "
            "job specification or implementation plan, or in company settings, they are replaced by the new names."
        ),
    )

    def __init__(self, *args, template, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.template = template
        self.company_slots = list(template.company_slots.all())
        self.agent_slots = list(template.agent_slots.select_related("agent_type"))
        self.fields["rollout_name"].initial = template.rollout_label or template.name
        self.fields["date"].initial = today
        for n, slot in enumerate(self.company_slots, start=1):
            home = " (home company)" if slot.is_home else ""
            self.fields[f"company_{slot.pk}_brand"] = forms.CharField(
                max_length=255,
                label=f"Company {n}{home}: new brand name",
                initial=slot.label,
                help_text=f"Template label: {slot.label}",
            )
            self.fields[f"company_{slot.pk}_legal"] = forms.CharField(
                max_length=255,
                required=False,
                label=f"Company {n}: new legal name",
                initial=slot.legal_name_label,
                help_text=f"Template label: {slot.legal_name_label or '—'}. Left blank, the brand name is used.",
            )
        for n, slot in enumerate(self.agent_slots, start=1):
            kind = slot.agent_type.name if slot.agent_type else "no agent type"
            self.fields[f"agent_{slot.pk}_name"] = forms.CharField(
                max_length=200,
                label=f"Agent {n} ({slot.title} · {kind}): new name",
                initial=slot.label,
                help_text=f"Template label: {slot.label}",
            )

    def company_names(self):
        data = self.cleaned_data
        return {
            slot.pk: (
                data[f"company_{slot.pk}_brand"].strip(),
                (data.get(f"company_{slot.pk}_legal") or "").strip() or data[f"company_{slot.pk}_brand"].strip(),
            )
            for slot in self.company_slots
        }

    def agent_names(self):
        return {slot.pk: self.cleaned_data[f"agent_{slot.pk}_name"].strip() for slot in self.agent_slots}
