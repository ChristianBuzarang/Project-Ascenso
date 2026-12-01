import json
import base64
import numpy as np
import cv2

from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.models import User
from django.db.models import Subquery, OuterRef, Exists, Q
from .ai_agent import AscendAgent
from .models import AscensionRecord, FearScenario

# Initialize our agent globally
agent = AscendAgent()

# We keep Levels hardcoded since they belong to the Michael's Consortium framework
FEAR_LEVELS = {
    "1": "Level 1: Apprehension",
    "2": "Level 2: Denial",
    "3": "Level 3: Fright",
    "4": "Level 4: Retreat",
    "5": "Level 5: Terror",
    "6": "Level 6: Numbness",
    "7": "Level 7: Apathy",
}

FEAR_THRESHOLDS = {"1": 95, "2": 110, "3": 120, "4": 135, "5": 150, "6": 165, "7": 180}


@login_required(login_url="login:login")
def immersive_room_view(request):
    # Get the Database ID from the URL (e.g., ?scenario=1)
    scenario_id = request.GET.get("scenario")
    level_key = request.GET.get("level", "5")

    try:
        # Fetch the exact video and name from your Database!
        scenario_obj = FearScenario.objects.get(id=scenario_id)
        scenario_name = scenario_obj.name
        scenario_media = scenario_obj.media_file
    except (FearScenario.DoesNotExist, ValueError):
        scenario_name = "[System Error] Unknown Protocol"
        scenario_media = ""

    context = {
        "scenario_id": scenario_id,  # Pass ID to HTML so it can save it later
        "scenario_name": scenario_name,
        "scenario_media": scenario_media,
        "target_level_name": FEAR_LEVELS.get(level_key, "Level 5: Panic"),
        "target_hr": FEAR_THRESHOLDS.get(level_key, 150),
    }
    return render(request, "simulation/immersive.html", context)


@csrf_exempt
def process_frame_api(request):
    if request.method == "POST":
        data = json.loads(request.body)

        img_data = base64.b64decode(data["image"].split(",")[1])
        np_arr = np.frombuffer(img_data, np.uint8)
        frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        prev_fear = float(data.get("current_fear", 10.0))
        last_center = data.get("last_center", None)
        scenario_name = data.get("scenario_name")
        level_name = data.get("level_name")
        target_hr = float(data.get("target_hr", 150))

        current_fear_cv, new_center = agent.analyze_frame(frame, prev_fear, last_center)
        simulated_hr = 70 + (current_fear_cv * 1.0) + np.random.normal(0, 2)
        predicted_state = agent.perceive(simulated_hr, 100 - current_fear_cv, 80, 2.0)

        response_data = {
            "fear_score": current_fear_cv,
            "heart_rate": simulated_hr,
            "new_center": new_center,
            "intervention_script": None,
            "audio_url": None,
        }

        if simulated_hr >= target_hr:
            script, audio_url = agent.actuate_override(scenario_name, level_name)
            response_data["intervention_script"] = script
            response_data["audio_url"] = audio_url

        return JsonResponse(response_data)


@csrf_exempt
def end_session_api(request):
    """Saves the final session data to the Supabase Database when the user exits"""
    if request.method == "POST":
        data = json.loads(request.body)

        if request.user.is_authenticated:
            try:
                # Find the scenario object so we can link it as a Foreign Key
                scenario_obj = FearScenario.objects.get(id=data.get("scenario_id"))
            except FearScenario.DoesNotExist:
                scenario_obj = None

            AscensionRecord.objects.create(
                user=request.user,
                scenario=scenario_obj,  # Saves the exact scenario from the DB!
                target_level=data.get("target_level", "Unknown"),
                peak_hr=data.get("peak_hr", 70.0),
                end_hr=data.get("end_hr", 70.0),
            )

        return JsonResponse({"status": "success"})
    return JsonResponse({"status": "failed"}, status=400)


def format_sql(raw_sql: str) -> str:
    """Format raw Django ORM query SQL with indentation and highlighted keywords."""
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


@staff_member_required
def admin_orm_queries_view(request):
    category = request.GET.get("category", "").strip()
    min_hr_raw = request.GET.get("min_hr", "").strip()
    target_level = request.GET.get("target_level", "").strip()
    search_query = request.GET.get("q", "").strip()

    # 1. SQL JOIN via Django ORM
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

    # 2. SQL SUBQUERY via Django ORM
    inner_records = AscensionRecord.objects.exclude(user__isnull=True)
    if min_hr is not None:
        inner_records = inner_records.filter(peak_hr__gte=min_hr)
    if category:
        inner_records = inner_records.filter(scenario__category__iexact=category)
    if target_level:
        inner_records = inner_records.filter(target_level__iexact=target_level)

    subquery_user_ids = inner_records.values("user_id").distinct()

    latest_session = AscensionRecord.objects.filter(
        user=OuterRef("pk")
    ).order_by("-timestamp")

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
        "critical_events_count": AscensionRecord.objects.filter(peak_hr__gte=100).count(),
    }
    return render(request, "admin_orm_queries.html", context)
