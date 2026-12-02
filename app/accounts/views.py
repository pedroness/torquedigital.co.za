from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from .captcha import issue_captcha, refresh_captcha_on_form
from .forms import (
    CaptchaAuthenticationForm,
    CaptchaPasswordResetForm,
    ClientProfileForm,
    SignUpForm,
)
from .models import ClientProfile
from .permissions import is_admin_user


def _require_admin(request):
    if not is_admin_user(request.user):
        raise PermissionDenied("Only administrators can view client profiles.")


def signup(request):
    if request.user.is_authenticated:
        return redirect("profile")
    if request.method == "POST":
        form = SignUpForm(request.POST, request=request)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, "Welcome to Torque Digital. Your client profile is ready.")
            return redirect("profile")
        refresh_captcha_on_form(form, request)
    else:
        issue_captcha(request)
        form = SignUpForm(request=request)
    return render(request, "registration/signup.html", {"form": form, "nav_section": "signup"})


@login_required
def profile(request):
    profile = request.user.client_profile
    if request.method == "POST":
        form = ClientProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Your profile has been updated.")
            return redirect("profile")
    else:
        form = ClientProfileForm(instance=profile)
    return render(
        request,
        "accounts/profile.html",
        {"form": form, "profile": profile, "nav_section": "profile"},
    )


@login_required
def clients_list(request):
    _require_admin(request)
    query = request.GET.get("q", "").strip()
    clients = ClientProfile.objects.select_related("user").all()
    if query:
        clients = clients.filter(
            Q(name__icontains=query)
            | Q(company__icontains=query)
            | Q(phone__icontains=query)
            | Q(user__username__icontains=query)
        )
    return render(
        request,
        "accounts/clients_list.html",
        {"clients": clients, "query": query, "nav_section": "clients"},
    )


@login_required
def clients_detail(request, pk):
    _require_admin(request)
    profile = get_object_or_404(ClientProfile.objects.select_related("user"), pk=pk)
    if request.method == "POST":
        form = ClientProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Client profile has been updated.")
            return redirect("clients_detail", pk=profile.pk)
    else:
        form = ClientProfileForm(instance=profile)
    return render(
        request,
        "accounts/clients_detail.html",
        {"form": form, "profile": profile, "nav_section": "clients"},
    )


class CaptchaLoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    authentication_form = CaptchaAuthenticationForm
    extra_context = {"nav_section": "login"}

    def get(self, request, *args, **kwargs):
        issue_captcha(request)
        return super().get(request, *args, **kwargs)

    def form_invalid(self, form):
        refresh_captcha_on_form(form, self.request)
        return super().form_invalid(form)


class CaptchaPasswordResetView(auth_views.PasswordResetView):
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")
    form_class = CaptchaPasswordResetForm
    extra_context = {"nav_section": "login"}

    def get(self, request, *args, **kwargs):
        issue_captcha(request)
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["request"] = self.request
        return kwargs

    def form_invalid(self, form):
        refresh_captcha_on_form(form, self.request)
        return super().form_invalid(form)
