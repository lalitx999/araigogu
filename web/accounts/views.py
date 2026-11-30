from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.encoding import force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode
from django.views.decorators.http import require_POST

from config.ratelimit import client_ip, is_ajax, is_limited, rate_limited, record, too_many

from .archetypes import ARCHETYPE_DATA
from .forms import LoginForm, ProfileForm, RegisterForm
from .models import ConsentLog
from .verification import send_verification, token_generator


class SignInView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        if is_limited("login_fail", client_ip(request)):
            return too_many(request)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        record("login_fail", client_ip(self.request))
        return super().form_invalid(form)

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.request.POST.get("remember"):
            self.request.session.set_expiry(0)  # "remember me" unticked -> session ends with the browser
        return response


def sign_out(request):
    """Plain link in the original design, so GET is accepted as well as POST."""
    logout(request)
    return redirect("accounts:login")


@rate_limited("register", by="ip")
def register(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        ConsentLog.objects.create(user=user, ip_address=client_ip(request))
        login(request, user)
        send_verification(request, user)
        return redirect("home")
    return render(request, "accounts/register.html", {"form": form})


@login_required
def edit_profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("community:profile", user_id=request.user.pk)
    visible = {k: v for k, v in ARCHETYPE_DATA.items() if k != "A" or request.user.is_staff}
    return render(request, "accounts/edit_profile.html", {
        "form": form,
        "profile": request.user,
        "archetypes": [{"key": k, **v, "icon": f"img/archetypes/{k}.jpg"} for k, v in visible.items()],
        "archetypes_map": visible,
    })


def verify_email(request, uidb64, token):
    """Link from the sign-up e-mail. Works whether or not the user is signed in on this browser."""
    try:
        user = get_user_model().objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except (ValueError, TypeError, OverflowError, get_user_model().DoesNotExist):
        user = None
    if user is not None and user.email_verified:
        messages.info(request, "อีเมลนี้ยืนยันไว้แล้วครับ")
    elif user is not None and token_generator.check_token(user, token):
        user.email_verified = True
        user.save(update_fields=["email_verified"])
        messages.success(request, "ยืนยันอีเมลเรียบร้อย คุยกับพี่ริวได้เต็มโควตาสมาชิกแล้วครับ")
    else:
        messages.error(request, "ลิงก์ยืนยันไม่ถูกต้องหรือหมดอายุแล้ว เข้าสู่ระบบแล้วกดส่งลิงก์ใหม่ได้ครับ")
    return redirect("home" if request.user.is_authenticated else "accounts:login")


@login_required
@require_POST
@rate_limited("verify_resend", by="user")
def resend_verification(request):
    if request.user.email_verified:
        sent, message = False, "อีเมลนี้ยืนยันไว้แล้วครับ"
    else:
        sent = send_verification(request, request.user)
        message = (f"ส่งลิงก์ยืนยันไปที่ {request.user.email} แล้ว (ดูในกล่องจดหมายขยะด้วยนะครับ)" if sent
                   else "ส่งอีเมลไม่สำเร็จ ลองใหม่อีกครั้งในอีกสักครู่นะครับ")
    if is_ajax(request):
        return JsonResponse({"sent": sent, "message": message}, status=200 if sent or request.user.email_verified else 502)
    (messages.success if sent else messages.info)(request, message)
    back = request.POST.get("next", "")
    return redirect(back if url_has_allowed_host_and_scheme(back, {request.get_host()}) else "home")
