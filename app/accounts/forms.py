from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.contrib.auth.models import User

from .captcha import CAPTCHA_ERROR, captcha_field, check_captcha
from .models import ClientProfile, ProjectApplication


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
        fields = ("name", "company", "phone")


class ProjectApplicationForm(CaptchaFormMixin, forms.ModelForm):
    modules = forms.MultipleChoiceField(
        choices=ProjectApplication.MODULE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=True,
        label="Modules of interest",
    )

    class Meta:
        model = ProjectApplication
        fields = ("name", "email", "company", "company_size", "modules", "what_to_automate")
        labels = {
            "company_size": "Company size",
            "what_to_automate": "What do you want to automate?",
        }
        widgets = {
            "what_to_automate": forms.Textarea(attrs={"rows": 4}),
        }
