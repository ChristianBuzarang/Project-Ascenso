from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.db.models import Subquery, OuterRef, Exists
from django.utils.html import format_html
from unfold.admin import ModelAdmin
from .models import Profile, Patient, Professional, ProfessionalAssignment


class SessionActivityFilter(admin.SimpleListFilter):
    """
    Dynamic SUBQUERY using Exists(~Exists) to filter users with or without telemetry records.
    """
    title = "Session Telemetry (SUBQUERY Exists)"
    parameter_name = "has_sessions"

    def lookups(self, request, model_admin):
        return [
            ("active", "Active (Has Completed Sessions)"),
            ("inactive", "Inactive (Zero Sessions Recorded)"),
        ]

    def queryset(self, request, queryset):
        from apps.simulation.models import AscensionRecord

        sub = AscensionRecord.objects.filter(user=OuterRef("pk"))
        if self.value() == "active":
            return queryset.filter(Exists(sub))
        if self.value() == "inactive":
            return queryset.filter(~Exists(sub))
        return queryset


class BiometricArousalThresholdFilter(admin.SimpleListFilter):
    """
    Dynamic SUBQUERY using Exists to filter users who triggered high heart rate breaches.
    """
    title = "Arousal Threshold (SUBQUERY Exists)"
    parameter_name = "arousal_breach"

    def lookups(self, request, model_admin):
        return [
            ("critical", "High Stress Breach (Peak HR >= 100)"),
            ("elevated", "Elevated Arousal (Peak HR >= 85)"),
        ]

    def queryset(self, request, queryset):
        from apps.simulation.models import AscensionRecord

        if self.value() == "critical":
            sub = AscensionRecord.objects.filter(user=OuterRef("pk"), peak_hr__gte=100)
            return queryset.filter(Exists(sub))
        if self.value() == "elevated":
            sub = AscensionRecord.objects.filter(user=OuterRef("pk"), peak_hr__gte=85)
            return queryset.filter(Exists(sub))
        return queryset


# Re-register User in admin to surface the 'role' field and correlated subqueries
if admin.site.is_registered(User):
    admin.site.unregister(User)


@admin.register(User)
class UserWithRoleAdmin(ModelAdmin, BaseUserAdmin):
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "role",
        "display_latest_peak_hr",
        "display_latest_scenario",
        "is_staff",
    )
    list_filter = (
        "role",
        SessionActivityFilter,
        BiometricArousalThresholdFilter,
        "is_staff",
        "is_superuser",
        "is_active",
    )
    search_fields = ("username", "first_name", "last_name", "email")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("System Role", {"fields": ("role",)}),
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        from apps.simulation.models import AscensionRecord

        latest_session = AscensionRecord.objects.filter(
            user=OuterRef("pk")
        ).order_by("-timestamp")
        return qs.annotate(
            latest_peak_hr=Subquery(latest_session.values("peak_hr")[:1]),
            latest_scenario=Subquery(latest_session.values("scenario__name")[:1]),
            latest_session_time=Subquery(latest_session.values("timestamp")[:1]),
        )

    @admin.display(description="Latest Peak HR (Subquery)", ordering="latest_peak_hr")
    def display_latest_peak_hr(self, obj):
        val = getattr(obj, "latest_peak_hr", None)
        if val is None:
            return format_html('<span style="color: #64748b;">No data</span>')
        if val >= 100:
            color = "#ef4444"
        elif val >= 85:
            color = "#f59e0b"
        else:
            color = "#10b981"
        return format_html('<span style="color: {}; font-weight: 700;">{:.1f} BPM</span>', color, val)

    @admin.display(description="Latest Scenario (Subquery)", ordering="latest_scenario")
    def display_latest_scenario(self, obj):
        val = getattr(obj, "latest_scenario", None)
        return val if val else format_html('<span style="color: #64748b;">-</span>')


@admin.register(Profile)
class ProfileAdmin(ModelAdmin):
    list_display = ("user", "get_role", "data_privacy_consent")
    list_filter = ("user__role", "data_privacy_consent")
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
    )
    list_select_related = ("user",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")

    @admin.display(description="Role (User Table)")
    def get_role(self, obj):
        return obj.user.role


@admin.register(Patient)
class PatientAdmin(ModelAdmin):
    list_display = ("id", "user", "get_email", "get_role", "display_latest_peak_hr")
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
    )
    list_select_related = ("user",)

    def get_queryset(self, request):
        from apps.simulation.models import AscensionRecord

        latest_session = AscensionRecord.objects.filter(
            user=OuterRef("user_id")
        ).order_by("-timestamp")
        return (
            super()
            .get_queryset(request)
            .select_related("user")
            .annotate(
                latest_peak_hr=Subquery(latest_session.values("peak_hr")[:1]),
            )
        )

    @admin.display(description="Email")
    def get_email(self, obj):
        return obj.user.email

    @admin.display(description="Role")
    def get_role(self, obj):
        return obj.user.role

    @admin.display(description="Latest Peak HR (Subquery)", ordering="latest_peak_hr")
    def display_latest_peak_hr(self, obj):
        val = getattr(obj, "latest_peak_hr", None)
        if val is None:
            return format_html('<span style="color: #64748b;">No data</span>')
        color = "#ef4444" if val >= 100 else "#f59e0b" if val >= 85 else "#10b981"
        return format_html('<span style="color: {}; font-weight: 700;">{:.1f} BPM</span>', color, val)


@admin.register(Professional)
class ProfessionalAdmin(ModelAdmin):
    list_display = ("id", "user", "specialty", "license_number")
    list_filter = ("specialty",)
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
        "license_number",
        "specialty",
    )
    list_select_related = ("user",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")


@admin.register(ProfessionalAssignment)
class ProfessionalAssignmentAdmin(ModelAdmin):
    list_display = (
        "id",
        "display_professional",
        "display_specialty",
        "display_patient",
        "status_badge",
        "assigned_date",
    )
    list_filter = ("status", "professional__specialty", "assigned_date")
    search_fields = (
        "professional__user__username",
        "professional__user__first_name",
        "professional__user__last_name",
        "professional__specialty",
        "patient__user__username",
        "patient__user__first_name",
        "patient__user__last_name",
        "patient__user__email",
        "status",
    )
    list_select_related = ("professional__user", "patient__user")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("professional__user", "patient__user")
        )

    @admin.display(description="Professional", ordering="professional__user__username")
    def display_professional(self, obj):
        user = obj.professional.user
        full_name = f"{user.first_name} {user.last_name}".strip()
        label = full_name if full_name else user.username
        return format_html('<span style="font-weight: 600; color: #00c6ff;">{}</span>', label)

    @admin.display(description="Specialty", ordering="professional__specialty")
    def display_specialty(self, obj):
        return obj.professional.specialty or "-"

    @admin.display(description="Patient (Participant)", ordering="patient__user__username")
    def display_patient(self, obj):
        user = obj.patient.user
        full_name = f"{user.first_name} {user.last_name}".strip()
        label = full_name if full_name else user.username
        email_str = f" ({user.email})" if user.email else ""
        return format_html('<span>{} <span style="color: #94a3b8; font-size: 0.85em;">{}</span></span>', label, email_str)

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        status_colors = {
            "Active": ("#10b981", "rgba(16, 185, 129, 0.15)", "rgba(16, 185, 129, 0.4)"),
            "Pending": ("#f59e0b", "rgba(245, 158, 11, 0.15)", "rgba(245, 158, 11, 0.4)"),
            "Completed": ("#64748b", "rgba(100, 116, 139, 0.15)", "rgba(100, 116, 139, 0.4)"),
            "Terminated": ("#ef4444", "rgba(239, 68, 68, 0.15)", "rgba(239, 68, 68, 0.4)"),
        }
        color, bg, border = status_colors.get(
            obj.status,
            ("#00c6ff", "rgba(0, 198, 255, 0.15)", "rgba(0, 198, 255, 0.4)"),
        )
        return format_html(
            '<span style="background: {}; color: {}; border: 1px solid {}; padding: 2px 8px; border-radius: 4px; font-weight: 600; font-size: 0.85em;">{}</span>',
            bg,
            color,
            border,
            obj.status,
        )
