from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from .captcha import issue_captcha, refresh_captcha_on_form
from django.contrib.auth.models import User

from .forms import (
    AdminUserCreateForm,
    AdminUserEditForm,
    CaptchaAuthenticationForm,
    CaptchaPasswordResetForm,
    ClientProfileForm,
    SignUpForm,
)
from .models import ClientProfile
from .permissions import ROLLOUT_GROUP_NAME, is_admin_user, is_rollout_user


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
    clients = (
        ClientProfile.objects.select_related("user")
        .filter(user__groups__name=ROLLOUT_GROUP_NAME)
        .distinct()
    )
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
    profile = get_object_or_404(
        ClientProfile.objects.select_related("user").filter(
            user__groups__name=ROLLOUT_GROUP_NAME
        ),
        pk=pk,
    )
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


@login_required
def users_list(request):
    _require_admin(request)
    query = request.GET.get("q", "").strip()
    users = User.objects.all().order_by("username")
    if query:
        users = users.filter(
            Q(username__icontains=query) | Q(email__icontains=query)
        )
    rows = []
    for user in users:
        rows.append({
            "user": user,
            "is_admin": is_admin_user(user),
            "is_rollout": is_rollout_user(user),
            "has_password": user.has_usable_password(),
        })
    return render(
        request,
        "accounts/users_list.html",
        {"rows": rows, "query": query, "nav_section": "users"},
    )


@login_required
def users_create(request):
    _require_admin(request)
    if request.method == "POST":
        form = AdminUserCreateForm(request.POST)
        if form.is_valid():
            user = form.save()
            messages.success(request, f"User {user.username} has been created.")
            return redirect("users_edit", pk=user.pk)
    else:
        form = AdminUserCreateForm(initial={"is_active": True})
    return render(
        request,
        "accounts/user_form.html",
        {"form": form, "nav_section": "users", "heading": "Add user", "submit_label": "Create user"},
    )


@login_required
def users_edit(request, pk):
    _require_admin(request)
    user = get_object_or_404(User, pk=pk)
    if request.method == "POST":
        form = AdminUserEditForm(request.POST, instance=user, actor=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, f"User {user.username} has been updated.")
            return redirect("users_edit", pk=user.pk)
    else:
        form = AdminUserEditForm(instance=user, actor=request.user)
    return render(
        request,
        "accounts/user_form.html",
        {
            "form": form,
            "edited_user": user,
            "nav_section": "users",
            "heading": user.username,
            "submit_label": "Save changes",
            "has_password": user.has_usable_password(),
        },
    )
