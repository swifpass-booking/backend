from django.urls import path

from . import views

urlpatterns = [
    path("auth/register", views.register, name="auth-register"),
    path("auth/login", views.login, name="auth-login"),
    path("auth/forgot-password", views.forgot_password, name="auth-forgot-password"),
    path("auth/reset-password", views.reset_password, name="auth-reset-password"),
    path("auth/logout", views.logout, name="auth-logout"),
    path("auth/me", views.me, name="auth-me"),
    path("auth/agent-token", views.agent_token, name="auth-agent-token"),
    path("preferences", views.preferences, name="preferences"),
]
