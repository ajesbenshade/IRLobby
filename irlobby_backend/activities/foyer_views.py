"""Gathering endpoints for The Foyer: RSVP, household, churches, photos, calendar."""

from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from users.social import full_name, is_blocked_either_way, short_name
from utils.search import clean_search_text

from .access import is_activity_host, is_church_admin, user_has_going_rsvp
from .approval import (
    DECLINED_ERROR,
    REQUEST_STATUS_LABELS,
    declined_reason,
    is_open_listing,
    notify_host_of_request,
)
from .capacity import FULL_ERROR, NOT_ENOUGH_SPOTS_MESSAGE, is_full
from .eligibility import (
    age_band,
    age_on,
    confirmed_people_count,
    eligibility_for_person,
    event_local_date,
    ny_today,
)
from .household_rules import (
    FUTURE_BIRTH_ERROR,
    INVALID_BIRTH_ERROR,
    MINOR_ACCOUNT_DEPENDENT_ERROR,
    dependent_create_errors,
    full_birth_date,
    member_age,
    member_birth_date,
    member_birth_fields,
    minor_account_for_dependent,
    month_year_in_future,
    parse_birth_day,
    parse_birth_month_year,
    spouse_create_errors,
)
from .limits import throttled_response
from .models import Activity, ActivityParticipant, Church, EventPhoto, HouseholdDependent
from .photos import (
    PHOTO_DOWNLOAD_MAX_AGE_SECONDS,
    PhotoProcessingError,
    absolute_photo_download_url,
    absolute_photo_url,
    compress_uploaded_image,
    photo_download_token_valid,
    photo_token_valid,
)
from .public_calendar import (
    InvalidFromDate,
    activity_id_from_ics_token,
    church_has_website_calendar_q,
    default_feed_since,
    event_ics,
    ics_token_hides_location,
    is_public_calendar_event,
    parse_from_param,
    public_calendar_ics,
    public_calendar_queryset,
    public_event_payload,
)
from .serializers import ActivitySerializer
from .throttles import EventPhotoUploadThrottle, PublicCalendarThrottle

logger = logging.getLogger(__name__)

MAX_EVENT_PHOTOS = 50
MAX_CANCEL_REASON_LENGTH = 280
CANCELLED_RSVP_ERROR = {"detail": "This gathering was cancelled by the host."}


def _display_name(user) -> str:
    full = f"{user.first_name} {user.last_name}".strip()
    return full or user.username


def _person_payload(*, name, sex, dob, on_date, activity, extra=None, spouse=False):
    eligible, reason = eligibility_for_person(
        activity=activity, sex=sex, dob=dob, on_date=on_date, assume_adult=spouse
    )
    payload = {
        "name": name,
        "sex": sex or "",
        "age": None if spouse else age_on(dob, on_date),
        "eligible": eligible,
        "reason": reason,
    }
    if extra:
        payload.update(extra)
    return payload


def church_payload(church) -> dict:
    return {
        "id": church.id,
        "name": church.name,
        "is_verified": church.is_verified,
        "has_website_calendar": church.has_website_calendar,
    }


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def church_list_create(request):
    if request.method == "GET":
        query = clean_search_text(request.query_params.get("q"))
        churches = Church.objects.all()
        if query:
            churches = churches.filter(name__icontains=query)
        churches = churches.order_by("-is_verified", "name")[:20]
        return Response([church_payload(church) for church in churches])

    name = (request.data.get("name") or "").strip()
    if not name:
        return Response({"name": "Enter a church name."}, status=status.HTTP_400_BAD_REQUEST)
    if len(name) > 255:
        return Response({"name": "Church name is too long."}, status=status.HTTP_400_BAD_REQUEST)
    existing = Church.objects.filter(name__iexact=name).first()
    if existing:
        return Response(church_payload(existing), status=status.HTTP_200_OK)
    church = Church.objects.create(name=name, is_verified=False, created_by=request.user)
    return Response(church_payload(church), status=status.HTTP_201_CREATED)


def dependent_payload(dependent, *, today=None) -> dict:
    """Legacy child shape (kept for builds 88/89), plus relationship and birth data.

    Only the owning parent ever receives this. ``date_of_birth`` is a real stored date or
    null (never the last day of the month); ``age`` still uses the last day of a
    month-only birth so a child never looks older than they are.
    """
    today = today or ny_today()
    age_dob = member_birth_date(dependent)
    fields = member_birth_fields(dependent)
    return {
        "id": dependent.id,
        "name": dependent.name,
        "date_of_birth": fields.pop("date_of_birth", None),
        "sex": dependent.sex or "",
        "age": age_on(age_dob, today),
        "relationship": dependent.relationship,
        **fields,
    }


def member_payload(member, *, today=None) -> dict:
    """Family member shape for the owning parent. ``date_of_birth`` appears only when a
    real full date is stored. No age for a spouse."""
    today = today or ny_today()
    return {
        "id": member.id,
        "name": member.name,
        "relationship": member.relationship,
        "sex": member.sex or "",
        **member_birth_fields(member),
        "age": member_age(member, today),
    }


def _household_members(user):
    return list(user.household_dependents.all())


def _household_created(user, member):
    body = dependent_payload(member)
    body["members"] = [member_payload(m) for m in _household_members(user)]
    return Response(body, status=status.HTTP_201_CREATED)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def household_list_create(request):
    if request.method == "GET":
        members = _household_members(request.user)
        children = [dependent_payload(m) for m in members if m.relationship == "child"]
        return Response({"children": children, "members": [member_payload(m) for m in members]})

    name = (request.data.get("name") or "").strip()
    relationship = (request.data.get("relationship") or "child").strip().lower()
    if relationship not in {"child", "spouse"}:
        return Response(
            {"relationship": "Relationship must be spouse or child."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    sex = (request.data.get("sex") or "").strip().lower()
    if sex in {"m", "male"}:
        sex = "male"
    elif sex in {"f", "female"}:
        sex = "female"
    elif sex:
        return Response({"sex": "Sex must be male or female."}, status=status.HTTP_400_BAD_REQUEST)
    if not name:
        who = "spouse" if relationship == "spouse" else "child"
        return Response({"name": f"Enter the {who}'s name."}, status=status.HTTP_400_BAD_REQUEST)
    if len(name) > 120:
        return Response({"name": "Name is too long."}, status=status.HTTP_400_BAD_REQUEST)

    if relationship == "spouse":
        # A spouse is an adult with no stored birth data; any that is sent is ignored.
        errors = spouse_create_errors(parent=request.user)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        member = HouseholdDependent.objects.create(
            parent=request.user, name=name, sex=sex, relationship="spouse"
        )
        return _household_created(request.user, member)

    from django.utils.dateparse import parse_date

    dob = request.data.get("date_of_birth") or request.data.get("birth_date")
    try:
        parsed = parse_date(dob) if isinstance(dob, str) else dob
    except ValueError:
        return Response({"date_of_birth": INVALID_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST)
    if parsed is not None and not hasattr(parsed, "year"):
        parsed = None
    if parsed is not None:
        if parsed > ny_today():
            return Response(
                {"date_of_birth": FUTURE_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST
            )
        month, year, check_dob = parsed.month, parsed.year, parsed
    else:
        month, year, error = parse_birth_month_year(
            request.data.get("birth_month"), request.data.get("birth_year")
        )
        if error or month is None:
            return Response(
                {"birth_month": error or "Enter a birth month and year."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        day, error = parse_birth_day(request.data.get("birth_day"))
        if error:
            return Response({"birth_day": error}, status=status.HTTP_400_BAD_REQUEST)
        if month_year_in_future(month, year):
            return Response({"birth_month": FUTURE_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST)
        if day is not None:
            parsed, error = full_birth_date(year, month, day)
            if error:
                return Response({"birth_day": error}, status=status.HTTP_400_BAD_REQUEST)
            check_dob = parsed
        else:
            check_dob = member_birth_date(
                HouseholdDependent(birth_month=month, birth_year=year, relationship="child")
            )
    errors = dependent_create_errors(
        parent=request.user, name=name, date_of_birth=check_dob, month_year_only=parsed is None
    )
    if errors:
        return Response(errors, status=status.HTTP_400_BAD_REQUEST)
    child = HouseholdDependent.objects.create(
        parent=request.user,
        name=name,
        date_of_birth=parsed,
        birth_month=month,
        birth_year=year,
        sex=sex,
        relationship="child",
    )
    return _household_created(request.user, child)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def household_detail(request, pk):
    if request.method == "PATCH":
        return _household_patch(request, pk)
    return _household_remove(request, pk)


def _household_patch(request, pk):
    """PATCH /api/users/household/<id>/ — owner only. Set or clear a child's birth day.

    Accepts optional ``name``, ``sex``, ``birth_day`` (null clears it, back to
    month-only) or a full ``date_of_birth``. The result must be a real date, not in the
    future, and under 18. Anyone but the owning parent gets 404.
    """
    from django.utils.dateparse import parse_date

    member = HouseholdDependent.objects.filter(parent=request.user, pk=pk).first()
    if member is None:
        return Response({"detail": "Family member not found."}, status=status.HTTP_404_NOT_FOUND)
    data = request.data
    changes = {}

    if "name" in data:
        name = (data.get("name") or "").strip() if isinstance(data.get("name"), str) else ""
        if not name:
            return Response({"name": "Enter a name."}, status=status.HTTP_400_BAD_REQUEST)
        if len(name) > 120:
            return Response({"name": "Name is too long."}, status=status.HTTP_400_BAD_REQUEST)
        changes["name"] = name
    if "sex" in data:
        sex = str(data.get("sex") or "").strip().lower()
        if sex in {"m", "male"}:
            sex = "male"
        elif sex in {"f", "female"}:
            sex = "female"
        elif sex:
            return Response(
                {"sex": "Sex must be male or female."}, status=status.HTTP_400_BAD_REQUEST
            )
        changes["sex"] = sex

    birth_keys = {"birth_day", "date_of_birth", "birth_date"} & set(data.keys())
    if birth_keys:
        if member.relationship == "spouse":
            return Response(
                {"birth_day": "A spouse has no birth data."}, status=status.HTTP_400_BAD_REQUEST
            )
        full = data.get("date_of_birth") or data.get("birth_date")
        if full:
            try:
                new_dob = parse_date(full) if isinstance(full, str) else None
            except ValueError:
                return Response(
                    {"date_of_birth": INVALID_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST
                )
            if new_dob is None:
                return Response(
                    {"date_of_birth": INVALID_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST
                )
            if new_dob > ny_today():
                return Response(
                    {"date_of_birth": FUTURE_BIRTH_ERROR}, status=status.HTTP_400_BAD_REQUEST
                )
        elif "birth_day" in data:
            day, error = parse_birth_day(data.get("birth_day"))
            if error:
                return Response({"birth_day": error}, status=status.HTTP_400_BAD_REQUEST)
            if day is None:
                new_dob = None  # clear the day, keep month and year
            else:
                base = member_birth_date(member)
                if base is None:
                    return Response(
                        {"birth_day": "Add a birth month and year first."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                year = member.birth_year or base.year
                month = member.birth_month or base.month
                new_dob, error = full_birth_date(year, month, day)
                if error:
                    return Response({"birth_day": error}, status=status.HTTP_400_BAD_REQUEST)
        else:
            new_dob = None
        if new_dob is not None:
            if (age_on(new_dob, ny_today()) or 0) >= 18:
                return Response(
                    {"date_of_birth": "Only children under 18 can be added to a household."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if minor_account_for_dependent(changes.get("name", member.name), new_dob):
                return Response(
                    {"name": MINOR_ACCOUNT_DEPENDENT_ERROR}, status=status.HTTP_400_BAD_REQUEST
                )
            changes.update(
                date_of_birth=new_dob, birth_month=new_dob.month, birth_year=new_dob.year
            )
        else:
            # Back to month-only. Keep month and year (older rows only had the full date).
            if member.date_of_birth is not None:
                changes["birth_month"] = member.date_of_birth.month
                changes["birth_year"] = member.date_of_birth.year
            changes["date_of_birth"] = None

    if changes:
        for field, value in changes.items():
            setattr(member, field, value)
        member.save(update_fields=list(changes))
    body = dependent_payload(member)
    body["members"] = [member_payload(m) for m in _household_members(request.user)]
    return Response(body)


def _household_remove(request, pk):
    deleted, _ = HouseholdDependent.objects.filter(parent=request.user, pk=pk).delete()
    if not deleted:
        return Response({"detail": "Family member not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def whos_coming(request, pk):
    activity = get_object_or_404(Activity, pk=pk)
    on_date = event_local_date(activity)
    user = request.user
    me = _person_payload(
        name=_display_name(user),
        sex=user.sex,
        dob=user.date_of_birth,
        on_date=on_date,
        activity=activity,
    )
    dependents = []
    for member in _household_members(user):
        shape = member_payload(member)
        dependents.append(
            _person_payload(
                name=member.name,
                sex=member.sex,
                dob=member_birth_date(member),
                on_date=on_date,
                activity=activity,
                spouse=member.relationship == "spouse",
                extra={
                    "id": member.id,
                    "relationship": member.relationship,
                    "birth_month": shape["birth_month"],
                    "birth_year": shape["birth_year"],
                    "birth_day": shape["birth_day"],
                    "birth_precision": shape["birth_precision"],
                },
            )
        )
    return Response(
        {
            "me": me,
            "dependents": dependents,
            "members": dependents,
            "note": (
                "Only your spouse and children are listed. "
                "Teens with their own account RSVP for themselves."
            ),
        }
    )


def _going_participants(activity):
    return list(
        ActivityParticipant.objects.filter(activity=activity, status="confirmed")
        .select_related("user")
        .prefetch_related("dependents")
        .order_by("joined_at", "id")
    )


def _host_attendee_households(activity, viewer=None) -> list:
    """Host view: one entry per going household. Names, relationship and age band only.

    Households of people blocked either way with the viewer are left out.
    """
    from users.social import blocked_user_ids

    on_date = event_local_date(activity)
    excluded = blocked_user_ids(viewer) if viewer is not None else set()
    households = []
    for participant in _going_participants(activity):
        user = participant.user
        if user.id in excluded:
            continue
        people = []
        if participant.include_self:
            people.append(
                {
                    "name": full_name(user),
                    "relationship": "self",
                    "age_band": age_band(age_on(user.date_of_birth, on_date)),
                }
            )
        for member in participant.dependents.all():
            people.append(
                {
                    "name": member.name,
                    "relationship": member.relationship,
                    "age_band": age_band(member_age(member, on_date)),
                }
            )
        if people:
            households.append({"name": full_name(user), "people": people})
    return households


def _past_attendee_names(activity, viewer) -> list:
    """Attendee view: one entry per other going account; household members are never listed.

    A minor's user_id is only given to accepted friends, so a stranger cannot open a minor's
    profile from here. Blocked users (either way) are left out.
    """
    from users.social import blocked_user_ids, friend_ids, is_minor

    excluded = blocked_user_ids(viewer) | {viewer.id}
    friends = friend_ids(viewer)
    attendees = []
    for participant in _going_participants(activity):
        user = participant.user
        if user.id in excluded:
            continue
        linkable = user.id in friends or not is_minor(user)
        attendees.append({"user_id": user.id if linkable else None, "name": short_name(user)})
    return attendees


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def activity_attendees(request, pk):
    """Host/staff get family detail; going attendees of a started event get names only."""
    activity = get_object_or_404(Activity, pk=pk)
    user = request.user
    going = confirmed_people_count(activity)
    if user.is_staff or is_activity_host(user, activity):
        return Response(
            {"going_count": going, "households": _host_attendee_households(activity, user)}
        )
    if activity.time <= timezone.now() and user_has_going_rsvp(user, activity):
        return Response({"going_count": going, "attendees": _past_attendee_names(activity, user)})
    return Response(
        {"detail": "Only the host can see who is coming."}, status=status.HTTP_403_FORBIDDEN
    )


def _rsvp_body(participant, activity):
    dependent_ids = list(participant.dependents.values_list("id", flat=True))
    people = (1 if participant.include_self else 0) + len(dependent_ids)
    return {
        "status": participant.status,
        "include_self": participant.include_self,
        "dependent_ids": dependent_ids,
        "member_ids": dependent_ids,
        "people_count": people,
        "going_count": confirmed_people_count(activity),
        "my_request_status": REQUEST_STATUS_LABELS.get(participant.status, "pending"),
        "my_request_reason": declined_reason(participant),
    }


def _request_to_join(request, activity, existing, include_self, dependents):
    """RSVP to a Require-approval gathering: store or update a pending request.

    No capacity check here (the host checks when approving) and pending people are never
    counted as going. Called inside the RSVP transaction with the activity row locked.
    """
    user = request.user
    if is_blocked_either_way(user.id, activity.host_id):
        # Same answer as a hidden gathering.
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    new_request = existing is None
    if existing is not None and existing.status == "declined":
        if not activity.allow_rerequest:
            return Response(DECLINED_ERROR, status=status.HTTP_400_BAD_REQUEST)
        new_request = True
    if new_request and is_full(activity):
        # Full means approved people fill the capacity. A request already pending can
        # still be edited or withdrawn.
        return Response(FULL_ERROR, status=status.HTTP_400_BAD_REQUEST)
    if existing is None:
        participant = ActivityParticipant.objects.create(
            activity=activity, user=user, status="pending", include_self=include_self
        )
    else:
        participant = existing
        participant.status = "pending"
        participant.include_self = include_self
        participant.decided_at = None
        participant.decline_reason = ""
        fields = ["status", "include_self", "decided_at", "decline_reason"]
        if new_request:
            participant.joined_at = timezone.now()
            fields.append("joined_at")
        participant.save(update_fields=fields)
    participant.dependents.set(dependents)
    if new_request:
        transaction.on_commit(lambda: notify_host_of_request(activity.id, user.id))
    participant = ActivityParticipant.objects.prefetch_related("dependents").get(pk=participant.pk)
    return Response(_rsvp_body(participant, activity), status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def rsvp_activity(request, pk):
    include_self = request.data.get("include_self", request.data.get("includeSelf", True))
    if isinstance(include_self, str):
        include_self = include_self.strip().lower() not in {"0", "false", "no"}
    else:
        include_self = bool(include_self)

    # `member_ids` is the new name for `dependent_ids`; if both are sent they are merged.
    ids_error = {"dependent_ids": "Send a list of family member ids."}
    dependent_ids = []
    for key in ("dependent_ids", "dependentIds", "member_ids", "memberIds"):
        raw_ids = request.data.get(key)
        if raw_ids is None:
            continue
        if not isinstance(raw_ids, list):
            return Response(ids_error, status=status.HTTP_400_BAD_REQUEST)
        try:
            dependent_ids.extend(int(value) for value in raw_ids)
        except (TypeError, ValueError):
            return Response(ids_error, status=status.HTTP_400_BAD_REQUEST)

    dependents = list(HouseholdDependent.objects.filter(parent=request.user, id__in=dependent_ids))
    if len(dependents) != len(set(dependent_ids)):
        return Response(
            {"dependent_ids": "One or more family members are not in your household."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not include_self and not dependents:
        return Response(
            {"detail": "Choose yourself or a family member."}, status=status.HTTP_400_BAD_REQUEST
        )

    with transaction.atomic():
        activity = get_object_or_404(Activity.objects.select_for_update(), pk=pk)
        if activity.is_cancelled:
            return Response(CANCELLED_RSVP_ERROR, status=status.HTTP_400_BAD_REQUEST)
        on_date = event_local_date(activity)
        problems = []
        if include_self:
            eligible, reason = eligibility_for_person(
                activity=activity,
                sex=request.user.sex,
                dob=request.user.date_of_birth,
                on_date=on_date,
            )
            if not eligible:
                problems.append({"who": "self", "eligible": False, "reason": reason})
        for child in dependents:
            eligible, reason = eligibility_for_person(
                activity=activity,
                sex=child.sex,
                dob=member_birth_date(child),
                on_date=on_date,
                assume_adult=child.relationship == "spouse",
            )
            if not eligible:
                problems.append(
                    {
                        "who": "dependent",
                        "id": child.id,
                        "name": child.name,
                        "eligible": False,
                        "reason": reason,
                    }
                )
        if problems:
            return Response(
                {
                    "detail": "Some people are not eligible for this gathering.",
                    "people": problems,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        existing = ActivityParticipant.objects.filter(activity=activity, user=request.user).first()
        if (
            activity.requires_approval
            and not is_open_listing(activity)
            and not is_activity_host(request.user, activity)
            and (existing is None or existing.status != "confirmed")
        ):
            return _request_to_join(request, activity, existing, include_self, dependents)

        if (existing is None or existing.status != "confirmed") and is_full(activity):
            return Response(FULL_ERROR, status=status.HTTP_400_BAD_REQUEST)
        people = (1 if include_self else 0) + len(dependents)
        already = confirmed_people_count(activity, exclude_user_id=request.user.id)
        if activity.capacity is not None and already + people > activity.capacity:
            # Not full yet, but this party is bigger than what is left.
            return Response(
                {"detail": NOT_ENOUGH_SPOTS_MESSAGE, "message": FULL_ERROR["message"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        participant, _created = ActivityParticipant.objects.get_or_create(
            activity=activity,
            user=request.user,
            defaults={"status": "confirmed", "include_self": include_self},
        )
        participant.status = "confirmed"
        participant.include_self = include_self
        participant.save(update_fields=["status", "include_self"])
        participant.dependents.set(dependents)

    participant = ActivityParticipant.objects.prefetch_related("dependents").get(
        activity_id=pk, user=request.user
    )
    return Response(_rsvp_body(participant, participant.activity), status=status.HTTP_200_OK)


@api_view(["DELETE", "POST"])
@permission_classes([IsAuthenticated])
def cancel_rsvp(request, pk):
    """Cancel an RSVP, or withdraw a pending request to join."""
    from swipes.models import Swipe

    activity = get_object_or_404(Activity, pk=pk)
    if is_activity_host(request.user, activity):
        return Response(
            {"detail": "Hosts can't cancel an RSVP; use Cancel this gathering instead."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if activity.time <= timezone.now():
        return Response(
            {"detail": "This gathering has already started."}, status=status.HTTP_400_BAD_REQUEST
        )
    with transaction.atomic():
        declined = ActivityParticipant.objects.filter(
            activity=activity, user=request.user, status="declined"
        ).exists()
        if declined and activity.requires_approval and not activity.allow_rerequest:
            # Deleting the row would let the guest ask again, which the host ruled out.
            return Response(DECLINED_ERROR, status=status.HTTP_400_BAD_REQUEST)
        deleted, _ = ActivityParticipant.objects.filter(
            activity=activity, user=request.user
        ).delete()
        if not deleted:
            return Response(
                {"detail": "You do not have an RSVP."}, status=status.HTTP_400_BAD_REQUEST
            )
        # The card goes back into the deck.
        Swipe.objects.filter(user=request.user, activity=activity).delete()
    return Response({"detail": "RSVP cancelled.", "going_count": confirmed_people_count(activity)})


def _notify_cancelled_attendees(activity_id, actor_id, reason):
    """Push one notification to each confirmed attendee and pending requester (not the host,
    whoever cancelled, or anyone the host declined).

    Runs after the cancel transaction commits. Delivery failures never propagate: the
    push helper logs them and a bad token for one person must not stop the rest.
    """
    from users.models import User
    from users.push_notifications import send_activity_cancelled_notification

    activity = Activity.objects.get(pk=activity_id)
    recipient_ids = (
        ActivityParticipant.objects.filter(activity=activity, status__in=["confirmed", "pending"])
        .exclude(user_id__in=[activity.host_id, actor_id])
        .values_list("user_id", flat=True)
        .distinct()
    )
    for recipient in User.objects.filter(id__in=list(recipient_ids)).order_by("id"):
        try:
            send_activity_cancelled_notification(activity, recipient, reason)
        except Exception:  # pragma: no cover - defensive; send_push_to_user already logs
            logger.exception(
                "Cancel notification failed activity_id=%s user_id=%s", activity.id, recipient.id
            )


def _post_cancel_chat_message(activity, sender, reason):
    """System-style note in every existing gathering chat for this activity."""
    from chat.models import Conversation, Message
    from chat.realtime import broadcast_message

    text = f"{activity.title} was cancelled by the host."
    if reason:
        text = f"{text} Reason: {reason}"
    for conversation in Conversation.objects.filter(match__activity=activity):
        broadcast_message(
            Message.objects.create(conversation=conversation, sender=sender, text=text)
        )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def cancel_event(request, pk):
    """Host (or church admin on a church event, or staff) cancels a gathering.

    RSVPs are kept. Idempotent: a second call returns the current state and notifies no one.
    """
    user = request.user
    visible = Activity.objects.filter(Q(is_approved=True) | Q(host=user))
    if user.is_staff:
        visible = Activity.objects.all()
    # 404 for a missing or hidden gathering, before any permission answer.
    get_object_or_404(visible.distinct(), pk=pk)

    raw_reason = request.data.get("reason", "")
    if raw_reason is None:
        raw_reason = ""
    if not isinstance(raw_reason, str):
        return Response({"reason": "Reason must be text."}, status=status.HTTP_400_BAD_REQUEST)
    reason = raw_reason.strip()
    if len(reason) > MAX_CANCEL_REASON_LENGTH:
        return Response(
            {"reason": f"Reason must be {MAX_CANCEL_REASON_LENGTH} characters or fewer."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    with transaction.atomic():
        activity = Activity.objects.select_for_update().get(pk=pk)
        if not (user.is_staff or is_activity_host(user, activity)):
            return Response(
                {"detail": "Only the host can cancel this gathering."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not activity.is_cancelled:
            now = timezone.now()
            if activity.time <= now or (activity.end_time and activity.end_time <= now):
                return Response(
                    {"detail": "This gathering has already started, so it can't be cancelled."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            activity.is_cancelled = True
            activity.cancelled_at = now
            activity.cancel_reason = reason
            activity.save(update_fields=["is_cancelled", "cancelled_at", "cancel_reason"])
            _post_cancel_chat_message(activity, user, reason)
            transaction.on_commit(lambda: _notify_cancelled_attendees(activity.id, user.id, reason))

    activity = (
        Activity.objects.select_related("host", "host__church", "host_church")
        .prefetch_related("participants__dependents", "photos")
        .get(pk=pk)
    )
    return Response(
        ActivitySerializer(activity, context={"request": request}).data,
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def approve_church_calendar(request, pk):
    if not is_church_admin(request.user):
        return Response(
            {"detail": "Only church admins can approve calendar listings."},
            status=status.HTTP_403_FORBIDDEN,
        )
    activity = get_object_or_404(Activity, pk=pk)
    if not activity.list_on_church_calendar:
        return Response(
            {"detail": "This gathering is not listed on the church calendar."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if activity.requires_approval:
        return Response(
            {"detail": "Turn off Require approval before listing this gathering publicly."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    activity.calendar_approved = True
    activity.save(update_fields=["calendar_approved"])
    return Response(
        {
            "id": activity.id,
            "list_on_church_calendar": activity.list_on_church_calendar,
            "calendar_approved": activity.calendar_approved,
        }
    )


class GoingActivitiesView(generics.ListAPIView):
    serializer_class = ActivitySerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        # Pending requests to join are only listed on request (?include_pending=true).
        statuses = ["confirmed"]
        if self.request.query_params.get("include_pending", "").lower() in {"1", "true", "yes"}:
            statuses.append("pending")
        return (
            Activity.objects.filter(
                participants__user=self.request.user,
                participants__status__in=statuses,
            )
            .select_related("host", "host__church", "host_church")
            .prefetch_related("participants__dependents", "photos")
            .distinct()
            .order_by("time", "id")
        )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def upload_event_photo(request, pk):
    activity = get_object_or_404(Activity, pk=pk)
    if not is_activity_host(request.user, activity):
        return Response(
            {"detail": "Only the host can add photos."}, status=status.HTTP_403_FORBIDDEN
        )
    if activity.photos.count() >= MAX_EVENT_PHOTOS:
        return Response(
            {
                "detail": f"An event can have at most {MAX_EVENT_PHOTOS} photos.",
                "code": "event_photo_limit_reached",
                "limit": MAX_EVENT_PHOTOS,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    throttle = EventPhotoUploadThrottle()
    if not throttle.allow_request(request, None):
        return throttled_response(throttle.wait())
    upload = request.FILES.get("image") or request.FILES.get("photo") or request.FILES.get("file")
    if upload is None:
        return Response(
            {"detail": "Send the photo as a file upload. Photos are served as URLs."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        compressed = compress_uploaded_image(upload)
    except PhotoProcessingError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    photo = EventPhoto(activity=activity, uploaded_by=request.user)
    photo.image.save(f"activity-{activity.id}.jpg", compressed, save=True)
    return Response(
        {"id": photo.id, "url": absolute_photo_url(photo, request)},
        status=status.HTTP_201_CREATED,
    )


def _delete_event_photo(request, pk, photo_id):
    activity = get_object_or_404(Activity, pk=pk)
    if not is_activity_host(request.user, activity):
        return Response(
            {"detail": "Only the host can remove photos."}, status=status.HTTP_403_FORBIDDEN
        )
    photo = get_object_or_404(EventPhoto, pk=photo_id, activity=activity)
    photo.image.delete(save=False)
    photo.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def delete_event_photo(request, pk, photo_id):
    return _delete_event_photo(request, pk, photo_id)


@api_view(["GET", "DELETE"])
@permission_classes([AllowAny])
def event_photo_file(request, pk, photo_id):
    if request.method == "DELETE":
        if not request.user or not request.user.is_authenticated:
            return Response(
                {"detail": "Authentication credentials were not provided."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return _delete_event_photo(request, pk, photo_id)
    photo = get_object_or_404(
        EventPhoto.objects.select_related(
            "activity", "activity__host__church", "activity__host_church"
        ),
        pk=photo_id,
        activity_id=pk,
    )
    if not photo.image:
        return Response({"detail": "Photo not found."}, status=status.HTTP_404_NOT_FOUND)
    activity = photo.activity
    if not is_public_calendar_event(activity):
        user = request.user
        allowed = False
        if user and user.is_authenticated:
            allowed = bool(activity.is_approved or activity.host_id == user.id or user.is_staff)
        if not allowed:
            token = request.query_params.get("t", "")
            allowed = bool(token) and photo_token_valid(token, activity.id, photo.id)
        if not allowed:
            return Response(
                {"detail": "Authentication credentials were not provided."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
    response = FileResponse(photo.image.open("rb"), content_type="image/jpeg")
    response["Cache-Control"] = (
        "public, max-age=300" if is_public_calendar_event(activity) else "private, max-age=300"
    )
    return response


def _can_download_photos(user, activity) -> bool:
    """Public-calendar events: any logged-in user. Others: host, staff, or a going attendee,
    and only once the gathering has started."""
    if is_public_calendar_event(activity):
        return True
    if user.is_staff or is_activity_host(user, activity):
        return True
    return activity.time <= timezone.now() and user_has_going_rsvp(user, activity)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def photo_downloads(request, pk):
    activity = get_object_or_404(Activity, pk=pk)
    if not _can_download_photos(request.user, activity):
        return Response(
            {"detail": "Photos can be downloaded by people who attended, after it starts."},
            status=status.HTTP_403_FORBIDDEN,
        )
    expires_at = timezone.now() + timedelta(seconds=PHOTO_DOWNLOAD_MAX_AGE_SECONDS)
    photos = [
        {
            "id": photo.id,
            "filename": f"foyer-{activity.id}-{photo.id}.jpg",
            "url": absolute_photo_download_url(photo, request),
            "expires_at": expires_at.isoformat(),
        }
        for photo in activity.photos.all()
        if photo.image
    ]
    return Response({"photos": photos})


@api_view(["GET"])
@permission_classes([AllowAny])
def event_photo_download_file(request, pk, photo_id):
    """Signed (about one hour) original file, sent as an attachment."""
    photo = get_object_or_404(EventPhoto, pk=photo_id, activity_id=pk)
    token = request.query_params.get("t", "")
    if not photo.image or not token or not photo_download_token_valid(token, int(pk), photo.id):
        return Response(
            {"detail": "This download link is invalid or has expired."},
            status=status.HTTP_403_FORBIDDEN,
        )
    response = FileResponse(
        photo.image.open("rb"),
        content_type="image/jpeg",
        as_attachment=True,
        filename=f"foyer-{pk}-{photo.id}.jpg",
    )
    response["Cache-Control"] = "private, max-age=300"
    return response


FROM_PARAM_ERROR = "from must be a date in the form YYYY-MM-DD."


def _feed_since(request):
    """Lower bound for the public feed: ?from=YYYY-MM-DD, else now minus one day."""
    since = parse_from_param(request.query_params.get("from"))
    return since if since is not None else default_feed_since()


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PublicCalendarThrottle])
def public_calendar(request):
    try:
        since = _feed_since(request)
    except InvalidFromDate:
        return Response({"detail": FROM_PARAM_ERROR}, status=status.HTTP_400_BAD_REQUEST)
    events = [
        public_event_payload(activity, request) for activity in public_calendar_queryset(since)
    ]
    return Response({"events": events})


def _is_open_address(activity) -> bool:
    return activity.host_kind == "church" or is_public_calendar_event(activity)


def _calendar_ics_response(body: str, filename: str, *, private: bool) -> HttpResponse:
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    response["Cache-Control"] = "private, max-age=300" if private else "public, max-age=300"
    return response


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PublicCalendarThrottle])
def public_calendar_ics_view(request):
    try:
        since = _feed_since(request)
    except InvalidFromDate:
        return Response({"detail": FROM_PARAM_ERROR}, status=status.HTTP_400_BAD_REQUEST)
    body = public_calendar_ics(public_calendar_queryset(since))
    return _calendar_ics_response(body, "calendar.ics", private=False)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PublicCalendarThrottle])
def public_event_ics_view(request, pk):
    activity = (
        Activity.objects.filter(
            pk=pk, list_on_church_calendar=True, calendar_approved=True, is_cancelled=False
        )
        .filter(church_has_website_calendar_q())
        .select_related("host", "host__church", "host_church")
        .first()
    )
    if activity is None:
        return HttpResponse(status=404)
    return _calendar_ics_response(event_ics(activity), "event.ics", private=False)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([PublicCalendarThrottle])
def private_event_ics_view(request):
    token = request.query_params.get("token") or ""
    activity_id = activity_id_from_ics_token(token)
    if activity_id is None:
        return HttpResponse(status=404)
    activity = (
        Activity.objects.filter(pk=activity_id)
        .select_related("host", "host__church", "host_church")
        .first()
    )
    if activity is None:
        return HttpResponse(status=404)
    hide = ics_token_hides_location(token) and not _is_open_address(activity)
    return _calendar_ics_response(
        event_ics(activity, hide_location=hide), "event.ics", private=True
    )
