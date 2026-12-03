from urllib.parse import urlsplit

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .captcha import CAPTCHA_ERROR, captcha_field, check_captcha
from .enquiry_lookup import is_google_host, is_google_maps_url, normalise_url
from .models import ClientProfile, Company, ProjectApplication
from .permissions import is_admin_user, is_rollout_user, set_administrator, set_rollout


class CaptchaFormMixin:
    def __init__(self, *args, request=None, **kwargs):
        # AuthenticationForm takes request as the first positional argument.
        self._captcha_request = request
        super().__init__(*args, **kwargs)
        self.fields["captcha"] = captcha_field(request)

    def clean_captcha(self):
        submitted = self.cleaned_data.get("captcha", "")
        if not self._captcha_request or not check_captcha(self._captcha_request, submitted):
            raise forms.ValidationError(CAPTCHA_ERROR)
        return submitted


class SignUpForm(CaptchaFormMixin, UserCreationForm):
    name = forms.CharField(max_length=200, required=True, label="Full name")
    email = forms.EmailField(required=True, label="Email")
    company = forms.CharField(max_length=200, required=False)
    phone = forms.CharField(max_length=50, required=False)

    class Meta:
        model = User
        fields = ("username", "name", "email", "company", "phone", "password1", "password2")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        profile = user.client_profile
        profile.name = self.cleaned_data["name"]
        profile.company = self.cleaned_data.get("company", "")
        profile.phone = self.cleaned_data.get("phone", "")
        profile.save()
        return user


class CaptchaAuthenticationForm(AuthenticationForm):
    def __init__(self, request=None, *args, **kwargs):
        self._captcha_request = request
        super().__init__(request, *args, **kwargs)
        self.fields["captcha"] = captcha_field(request)

    def clean(self):
        submitted = self.data.get("captcha", "")
        if not self._captcha_request or not check_captcha(self._captcha_request, submitted):
            self.add_error("captcha", CAPTCHA_ERROR)
            # Do not attempt authentication when the captcha fails.
            raise forms.ValidationError(CAPTCHA_ERROR)
        return super().clean()


class CaptchaPasswordResetForm(CaptchaFormMixin, PasswordResetForm):
    pass


class ClientProfileForm(forms.ModelForm):
    class Meta:
        model = ClientProfile
        fields = ("name", "company", "phone", "address", "google_maps_url")
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}


class ClientCompanyAddForm(forms.Form):
    """Admin: link a client to one more company, optionally as an owner."""

    company = forms.ModelChoiceField(queryset=Company.objects.none(), empty_label="Choose a company")
    is_owner = forms.BooleanField(required=False, label="Owner")

    def __init__(self, *args, client, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company"].queryset = Company.objects.exclude(client_links__client=client).order_by(
            "brand_name"
        )


class ProjectApplicationForm(CaptchaFormMixin, forms.ModelForm):
    modules = forms.MultipleChoiceField(
        choices=ProjectApplication.MODULE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=True,
        label="Modules of interest",
    )
    company_link = forms.CharField(
        max_length=2048,
        required=True,
        label="Company website or Google share link",
        help_text="Your website (e.g. yourcompany.co.za) or your Google Maps share link.",
        widget=forms.TextInput(attrs={"inputmode": "url", "autocomplete": "url"}),
    )

    class Meta:
        model = ProjectApplication
        fields = (
            "name",
            "email",
            "company",
            "company_size",
            "number_of_employees",
            "company_turnover",
            "modules",
            "type_of_work",
            "what_to_automate",
        )
        labels = {
            "company_size": "Company size",
            "number_of_employees": "Number of employees",
            "company_turnover": "Company turnover",
            "type_of_work": "Type of work",
            "what_to_automate": "What do you want to automate?",
        }
        widgets = {
            "type_of_work": forms.Textarea(attrs={"rows": 4}),
            "what_to_automate": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("number_of_employees", "company_turnover", "type_of_work"):
            self.fields[name].required = True

    def clean_company_link(self):
        value = normalise_url(self.cleaned_data.get("company_link"))
        error = forms.ValidationError(
            "Enter your company website (e.g. yourcompany.co.za) or a Google Maps share link.",
            code="invalid",
        )
        try:
            URLValidator(schemes=["http", "https"])(value)
        except ValidationError:
            raise error
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        if is_google_maps_url(value):
            return value
        if is_google_host(host) or host in ("goo.gl",) or host.endswith(".goo.gl"):
            raise error  # a Google link that is not a Maps place/share link
        if "." not in host or len(value) > 500:
            raise error
        return value

    def save(self, commit=True):
        application = super().save(commit=False)
        link = self.cleaned_data["company_link"]
        if is_google_maps_url(link):
            application.google_maps_url = link
            application.google_maps_source = "submitted"
            application.website = ""
        else:
            application.website = link
            application.google_maps_url = ""
        application.lookup_status = "pending"
        if commit:
            application.save()
        return application


class AdminUserCreateForm(UserCreationForm):
    email = forms.EmailField(required=False, label="Email")
    is_admin = forms.BooleanField(
        required=False,
        label="Administrator",
        help_text="Administrators can manage users and change SMTP settings.",
    )
    is_rollout = forms.BooleanField(
        required=False,
        label="Rollout",
        help_text="Users with the rollout role are listed under Clients.",
    )
    is_active = forms.BooleanField(required=False, initial=True, label="Active")

    class Meta:
        model = User
        fields = ("username", "email")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data.get("email", "")
        user.is_active = self.cleaned_data.get("is_active", False)
        if commit:
            user.save()
            set_administrator(user, self.cleaned_data.get("is_admin", False))
            set_rollout(user, self.cleaned_data.get("is_rollout", False))
        return user


class AdminUserEditForm(forms.ModelForm):
    is_admin = forms.BooleanField(
        required=False,
        label="Administrator",
        help_text="Administrators can manage users and change SMTP settings.",
    )
    is_rollout = forms.BooleanField(
        required=False,
        label="Rollout",
        help_text="Users with the rollout role are listed under Clients.",
    )
    new_password1 = forms.CharField(
        required=False,
        label="New password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Leave both password fields empty to keep the current password.",
    )
    new_password2 = forms.CharField(
        required=False,
        label="Confirm new password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = User
        fields = ("username", "email", "is_active")

    def __init__(self, *args, actor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        self.fields["is_admin"].initial = is_admin_user(self.instance)
        self.fields["is_rollout"].initial = is_rollout_user(self.instance)
        if actor is not None and actor.pk == self.instance.pk:
            self.fields["is_admin"].disabled = True
            self.fields["is_active"].disabled = True
            self.fields["is_admin"].help_text = "You cannot remove your own administrator access."
            self.fields["is_active"].help_text = "You cannot deactivate your own account."

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("new_password1") or ""
        password2 = cleaned.get("new_password2") or ""
        if password1 or password2:
            if password1 != password2:
                self.add_error("new_password2", "The two password fields didn't match.")
            else:
                try:
                    validate_password(password1, self.instance)
                except forms.ValidationError as exc:
                    self.add_error("new_password1", exc)
        if self.actor is not None and self.actor.pk == self.instance.pk:
            if not cleaned.get("is_active", self.instance.is_active):
                self.add_error("is_active", "You cannot deactivate your own account.")
            if not cleaned.get("is_admin", True):
                self.add_error("is_admin", "You cannot remove your own administrator access.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get("new_password1") or ""
        if password:
            user.set_password(password)
        if commit:
            user.save()
            if not (self.actor is not None and self.actor.pk == user.pk):
                set_administrator(user, self.cleaned_data.get("is_admin", False))
            set_rollout(user, self.cleaned_data.get("is_rollout", False))
        return user
