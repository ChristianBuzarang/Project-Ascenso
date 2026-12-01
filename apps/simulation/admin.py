import csv
from django.http import HttpResponse
from django.utils import timezone
from django.contrib import admin
from django.contrib.auth.models import User
from django.db.models import Subquery, OuterRef, Exists, Q
from django.shortcuts import render
from django.urls import path
from django.utils.html import format_html
from unfold.admin import ModelAdmin
from .models import AscensionRecord, FearScenario, UserDevice


def format_sql(raw_sql: str) -> str:
    """
    Format raw Django ORM query SQL with indentation and highlighted keywords for developer inspection.
    """
    formatted = str(raw_sql).strip()
    keywords = [
        "SELECT",
        "FROM",
        "INNER JOIN",
        "LEFT OUTER JOIN",
        "RIGHT OUTER JOIN",
        "JOIN",
        "WHERE",
        "GROUP BY",
        "HAVING",
        "ORDER BY",
        "LIMIT",
        "OFFSET",
    ]
    for kw in keywords:
        formatted = formatted.replace(f" {kw} ", f"\n{kw} ")
        if formatted.startswith(f"{kw} "):
            formatted = f"{kw}\n    " + formatted[len(kw) + 1 :]
        else:
            formatted = formatted.replace(f"\n{kw} ", f"\n{kw}\n    ")
    formatted = formatted.replace(" IN (SELECT ", " IN (\n    SELECT\n        ")
    formatted = formatted.replace(" ON (", "\n        ON (")
    formatted = formatted.replace(" AND ", "\n      AND ")
    formatted = formatted.replace(" OR ", "\n       OR ")
    return formatted


class BiometricStressRangeFilter(admin.SimpleListFilter):
    title = "Peak Heart Rate Range"
    parameter_name = "peak_hr_range"

    def lookups(self, request, model_admin):
        return [
            ("normal", "Normal / Baseline (< 80 BPM)"),
            ("elevated", "Elevated Arousal (80 - 99 BPM)"),
            ("critical", "High Stress Breach (>= 100 BPM)"),
        ]

    def queryset(self, request, queryset):
        if self.value() == "normal":
            return queryset.filter(peak_hr__lt=80)
        if self.value() == "elevated":
            return queryset.filter(peak_hr__gte=80, peak_hr__lt=100)
        if self.value() == "critical":
            return queryset.filter(peak_hr__gte=100)
        return queryset


class ScenarioEngagementFilter(admin.SimpleListFilter):
    title = "Session Telemetry Status"
    parameter_name = "has_sessions"

    def lookups(self, request, model_admin):
        return [
            ("active", "Active (Appears in Sessions)"),
            ("unused", "Inactive (No Telemetry Recorded)"),
        ]

    def queryset(self, request, queryset):
        sub = AscensionRecord.objects.filter(scenario=OuterRef("pk"))
        if self.value() == "active":
            return queryset.filter(Exists(sub))
        if self.value() == "unused":
            return queryset.filter(~Exists(sub))
        return queryset


@admin.register(AscensionRecord)
class AscensionRecordAdmin(ModelAdmin):
    list_display = (
        "id",
        "display_user",
        "display_scenario",
        "display_category",
        "target_level",
        "display_peak_hr",
        "display_end_hr",
        "timestamp",
    )
    list_filter = (
        "scenario__category",
        BiometricStressRangeFilter,
        "target_level",
        "user__is_staff",
        "timestamp",
    )
    search_fields = (
        "user__username",
        "user__email",
        "scenario__name",
        "scenario__category",
        "target_level",
    )
    list_select_related = ("user", "scenario")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "scenario")

    @admin.display(description="User / Participant", ordering="user__username")
    def display_user(self, obj):
        if not obj.user:
            return format_html('<span style="color: #64748b;">Anonymous</span>')
        role_label = getattr(obj.user, "role", "Patient")
        return format_html(
            '<span style="font-weight: 600; color: #00c6ff;">{}</span> <span style="color: #94a3b8; font-size: 0.8em;">({})</span>',
            obj.user.username,
            role_label,
        )

    @admin.display(description="Fear Scenario", ordering="scenario__name")
    def display_scenario(self, obj):
        if not obj.scenario:
            return format_html('<span style="color: #64748b;">Unknown Scenario</span>')
        return format_html("<span>{}</span>", obj.scenario.name)

    @admin.display(description="Category", ordering="scenario__category")
    def display_category(self, obj):
        if not obj.scenario or not obj.scenario.category:
            return "-"
        return format_html(
            '<span style="background: rgba(0, 198, 255, 0.12); color: #38bdf8; padding: 2px 8px; border-radius: 4px; font-size: 0.85em; border: 1px solid rgba(56, 189, 248, 0.3);">{}</span>',
            obj.scenario.category,
        )

    @admin.display(description="Peak HR", ordering="peak_hr")
    def display_peak_hr(self, obj):
        val = obj.peak_hr
        if val >= 100:
            color = "#ef4444"
            bg = "rgba(239, 68, 68, 0.15)"
            border = "rgba(239, 68, 68, 0.4)"
        elif val >= 85:
            color = "#f59e0b"
            bg = "rgba(245, 158, 11, 0.15)"
            border = "rgba(245, 158, 11, 0.4)"
        else:
            color = "#10b981"
            bg = "rgba(16, 185, 129, 0.15)"
            border = "rgba(16, 185, 129, 0.4)"
        return format_html(
            '<span style="background: {}; color: {}; border: 1px solid {}; padding: 2px 8px; border-radius: 4px; font-weight: 700;">{:.1f} BPM</span>',
            bg,
            color,
            border,
            val,
        )

    @admin.display(description="End HR", ordering="end_hr")
    def display_end_hr(self, obj):
        return f"{obj.end_hr:.1f} BPM"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "orm-queries/",
                self.admin_site.admin_view(self.orm_queries_view),
                name="simulation_ascensionrecord_orm_queries",
            ),
            path(
                "orm-queries/export/join-csv/",
                self.admin_site.admin_view(self.export_join_csv_view),
                name="simulation_ascensionrecord_export_join_csv",
            ),
            path(
                "orm-queries/export/subquery-csv/",
                self.admin_site.admin_view(self.export_subquery_csv_view),
                name="simulation_ascensionrecord_export_subquery_csv",
            ),
        ]
        return custom_urls + urls

    def orm_queries_view(self, request):
        category = request.GET.get("category", "").strip()
        min_hr_raw = request.GET.get("min_hr", "").strip()
        target_level = request.GET.get("target_level", "").strip()
        search_query = request.GET.get("q", "").strip()

        join_qs = AscensionRecord.objects.select_related("user", "scenario")
        if category:
            join_qs = join_qs.filter(scenario__category__iexact=category)
        if target_level:
            join_qs = join_qs.filter(target_level__iexact=target_level)
        if min_hr_raw:
            try:
                min_hr = float(min_hr_raw)
                join_qs = join_qs.filter(peak_hr__gte=min_hr)
            except ValueError:
                min_hr = None
        else:
            min_hr = None

        if search_query:
            join_qs = join_qs.filter(
                Q(user__username__icontains=search_query)
                | Q(user__email__icontains=search_query)
                | Q(scenario__name__icontains=search_query)
            )

        join_qs = join_qs.order_by("-timestamp")
        join_sql = format_sql(str(join_qs.query))

        inner_records = AscensionRecord.objects.exclude(user__isnull=True)
        if min_hr is not None:
            inner_records = inner_records.filter(peak_hr__gte=min_hr)
        if category:
            inner_records = inner_records.filter(scenario__category__iexact=category)
        if target_level:
            inner_records = inner_records.filter(target_level__iexact=target_level)

        subquery_user_ids = inner_records.values("user_id").distinct()

        latest_session = AscensionRecord.objects.filter(user=OuterRef("pk")).order_by(
            "-timestamp"
        )

        subquery_users = (
            User.objects.filter(id__in=Subquery(subquery_user_ids))
            .annotate(
                latest_peak_hr=Subquery(latest_session.values("peak_hr")[:1]),
                latest_scenario=Subquery(latest_session.values("scenario__name")[:1]),
                latest_session_time=Subquery(latest_session.values("timestamp")[:1]),
            )
            .order_by("username")
        )

        if search_query:
            subquery_users = subquery_users.filter(
                Q(username__icontains=search_query) | Q(email__icontains=search_query)
            )

        subquery_sql = format_sql(str(subquery_users.query))

        categories = list(
            FearScenario.objects.values_list("category", flat=True)
            .distinct()
            .order_by("category")
        )
        target_levels = list(
            AscensionRecord.objects.values_list("target_level", flat=True)
            .distinct()
            .order_by("target_level")
        )

        context = {
            **self.admin_site.each_context(request),
            "title": "ASCEND_OS | Biometric Oversight & Clinical Telemetry Hub",
            "join_records": join_qs[:50],
            "join_total_count": join_qs.count(),
            "join_sql": join_sql,
            "subquery_users": subquery_users[:50],
            "subquery_total_count": subquery_users.count(),
            "subquery_sql": subquery_sql,
            "category": category,
            "categories": categories,
            "target_level": target_level,
            "target_levels": target_levels,
            "min_hr": min_hr_raw,
            "search_query": search_query,
            "total_records_count": AscensionRecord.objects.count(),
            "total_scenarios_count": FearScenario.objects.count(),
            "critical_events_count": AscensionRecord.objects.filter(
                peak_hr__gte=100
            ).count(),
        }
        return render(request, "admin_orm_queries.html", context)

    def _build_filtered_querysets(self, request):
        category = request.GET.get("category", "").strip()
        min_hr_raw = request.GET.get("min_hr", "").strip()
        target_level = request.GET.get("target_level", "").strip()
        search_query = request.GET.get("q", "").strip()

        # 1. SQL JOIN via Django ORM
        join_qs = AscensionRecord.objects.select_related("user", "scenario").only(
            "id",
            "target_level",
            "peak_hr",
            "end_hr",
            "timestamp",
            "user__id",
            "user__username",
            "user__email",
            "user__is_staff",
            "scenario__id",
            "scenario__name",
            "scenario__category",
        )
        if category:
            join_qs = join_qs.filter(scenario__category__iexact=category)
        if target_level:
            join_qs = join_qs.filter(target_level__iexact=target_level)
        if min_hr_raw:
            try:
                min_hr = float(min_hr_raw)
                join_qs = join_qs.filter(peak_hr__gte=min_hr)
            except ValueError:
                min_hr = None
        else:
            min_hr = None

        if search_query:
            join_qs = join_qs.filter(
                Q(user__username__icontains=search_query)
                | Q(user__email__icontains=search_query)
                | Q(scenario__name__icontains=search_query)
            )
        join_qs = join_qs.order_by("-timestamp")

        # 2. SQL SUBQUERY via Django ORM
        inner_records = AscensionRecord.objects.exclude(user__isnull=True)
        if min_hr is not None:
            inner_records = inner_records.filter(peak_hr__gte=min_hr)
        if category:
            inner_records = inner_records.filter(scenario__category__iexact=category)
        if target_level:
            inner_records = inner_records.filter(target_level__iexact=target_level)

        subquery_user_ids = inner_records.values("user_id").distinct()

        latest_session = AscensionRecord.objects.filter(user=OuterRef("pk")).order_by(
            "-timestamp"
        )

        subquery_users = (
            User.objects.filter(id__in=Subquery(subquery_user_ids))
            .only("id", "username", "email", "is_staff")
            .annotate(
                latest_peak_hr=Subquery(latest_session.values("peak_hr")[:1]),
                latest_scenario=Subquery(latest_session.values("scenario__name")[:1]),
                latest_session_time=Subquery(latest_session.values("timestamp")[:1]),
            )
            .order_by("username")
        )

        if search_query:
            subquery_users = subquery_users.filter(
                Q(username__icontains=search_query) | Q(email__icontains=search_query)
            )

        return join_qs, subquery_users

    def export_join_csv_view(self, request):
        join_qs, _ = self._build_filtered_querysets(request)
        stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="ascend_join_telemetry_{stamp}.csv"'
        )

        writer = csv.writer(response)
        writer.writerow(
            [
                "Record ID",
                "Username",
                "Email",
                "Fear Scenario",
                "Category",
                "Target Level",
                "Peak HR (BPM)",
                "End HR (BPM)",
                "Timestamp",
            ]
        )

        for rec in join_qs:
            writer.writerow(
                [
                    rec.id,
                    rec.user.username if rec.user else "Anonymous",
                    rec.user.email if rec.user and rec.user.email else "",
                    rec.scenario.name if rec.scenario else "Unknown Scenario",
                    rec.scenario.category if rec.scenario else "",
                    rec.target_level,
                    rec.peak_hr,
                    rec.end_hr,
                    rec.timestamp.isoformat() if rec.timestamp else "",
                ]
            )

        return response

    def export_subquery_csv_view(self, request):
        _, subquery_users = self._build_filtered_querysets(request)
        stamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="ascend_subquery_cohort_{stamp}.csv"'
        )

        writer = csv.writer(response)
        writer.writerow(
            [
                "User ID",
                "Username",
                "Email",
                "Is Staff",
                "Latest Scenario",
                "Latest Peak HR (BPM)",
                "Latest Session Time",
            ]
        )

        for u in subquery_users:
            writer.writerow(
                [
                    u.id,
                    u.username,
                    u.email or "",
                    u.is_staff,
                    u.latest_scenario or "",
                    u.latest_peak_hr if u.latest_peak_hr is not None else "",
                    u.latest_session_time.isoformat() if u.latest_session_time else "",
                ]
            )

        return response


@admin.register(FearScenario)
class FearScenarioAdmin(ModelAdmin):
    list_display = (
        "name",
        "category",
        "is_active",
        "display_session_count",
        "created_by",
    )
    list_filter = ("category", "is_active", ScenarioEngagementFilter)
    search_fields = ("name", "category", "description")

    def get_queryset(self, request):
        from django.db.models import Count

        return (
            super()
            .get_queryset(request)
            .annotate(session_count=Count("ascensionrecord"))
        )

    @admin.display(description="Recorded Sessions", ordering="session_count")
    def display_session_count(self, obj):
        count = getattr(obj, "session_count", 0)
        return format_html(
            '<span style="color: {}; font-weight: 600;">{} sessions</span>',
            "#00c6ff" if count > 0 else "#64748b",
            count,
        )


@admin.register(UserDevice)
class UserDeviceAdmin(ModelAdmin):
    list_display = ("device_name", "user", "mac_address", "is_active")
    list_filter = ("is_active",)
    search_fields = ("device_name", "mac_address", "user__username")
    list_select_related = ("user",)
