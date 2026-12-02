import random

from django import forms

SESSION_QUESTION_KEY = "math_captcha_question"
SESSION_ANSWER_KEY = "math_captcha_answer"
CAPTCHA_ERROR = "That answer is not correct. Please try the new question."


def issue_captcha(request):
    """Create a fresh sum, store only the answer in the session, and return the question."""
    left = random.randint(1, 9)
    right = random.randint(1, 9)
    question = f"What is {left} + {right}?"
    request.session[SESSION_QUESTION_KEY] = question
    request.session[SESSION_ANSWER_KEY] = str(left + right)
    request.session.modified = True
    return question


def check_captcha(request, submitted):
    """Compare against the session answer and consume it (single use)."""
    expected = request.session.pop(SESSION_ANSWER_KEY, None)
    request.session.pop(SESSION_QUESTION_KEY, None)
    request.session.modified = True
    if expected is None:
        return False
    return str(submitted).strip() == str(expected)


def current_question(request):
    if request is None:
        return "What is the sum?"
    return request.session.get(SESSION_QUESTION_KEY) or "What is the sum?"


def captcha_field(request):
    return forms.CharField(
        label=current_question(request),
        required=True,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "inputmode": "numeric",
                "pattern": "[0-9]*",
            }
        ),
    )


def refresh_captcha_on_form(form, request):
    """Issue a new question after a failed attempt and put it on the form field."""
    question = issue_captcha(request)
    if "captcha" in getattr(form, "fields", {}):
        form.fields["captcha"] = captcha_field(request)
    cache = getattr(form, "_bound_fields_cache", None)
    if isinstance(cache, dict):
        cache.pop("captcha", None)
    if getattr(form, "data", None) is not None:
        data = form.data.copy()
        data["captcha"] = ""
        form.data = data
    return question
