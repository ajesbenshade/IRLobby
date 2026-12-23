"""Who appears in the viewer's church Directory.

Adults are users. Household children are nested under a parent and are never rows of
their own. The list is that viewer's home church only. Gathering, profile-card, and
friend birthday rules live elsewhere.
"""

from __future__ import annotations

from datetime import date

from django.db.models import Prefetch, Q
from django.db.models.functions import Lower

from activities.eligibility import age_on, ny_today
from activities.household_rules import minor_account_for_dependent
from activities.models import HouseholdDependent
from utils.search import clean_search_text

from .models import User
from .social import blocked_user_ids


def at_least_18_q(today: date | None = None) -> Q:
    """Users who are 18 or older, plus users with no birth date.

    A missing birth date is treated as an adult, the same rule as ``is_minor``.
    Someone whose 18th birthday is today is included. Feb 29 birthdays stay 17
    through Feb 28 of a non-leap year and turn 18 on March 1, matching ``age_on``.
    """
    today = today or ny_today()
    year = today.year - 18
    return (
        Q(date_of_birth__isnull=True)
        | Q(date_of_birth__year__lt=year)
        | (
            Q(date_of_birth__year=year)
            & (
                Q(date_of_birth__month__lt=today.month)
                | Q(date_of_birth__month=today.month, date_of_birth__day__lte=today.day)
            )
        )
    )


def viewer_is_directory_adult(viewer) -> bool:
    """A known age of 18 or older. No birth date does not unlock children's birthdays."""
    age = age_on(getattr(viewer, "date_of_birth", None), ny_today())
    return age is not None and age >= 18


def viewer_may_see_household_children(viewer) -> bool:
    """An adult with a home church may see opted-in children of that church.

    No church, or no birth date, does not. The queryset already limits rows to
    ``viewer.church_id``, so this never opens another church's children.
    """
    return getattr(viewer, "church_id", None) is not None and viewer_is_directory_adult(viewer)


def child_first_name(name: str) -> str:
    """First word of a household name. Anything after it is left off (no last name)."""
    parts = (name or "").split()
    return parts[0] if parts else ""


def _directory_child_prefetch() -> Prefetch:
    return Prefetch(
        "household_dependents",
        queryset=HouseholdDependent.objects.filter(
            relationship="child",
            date_of_birth__isnull=False,
        ).order_by("id"),
        to_attr="directory_children",
    )


def household_children_for(parent) -> list[dict]:
    """Under-18 children with a full birth date, minus teens who have their own account.

    Month-and-year-only rows and spouses (no birth date) never qualify. The payload
    is id, first name, month, and day. The year is not copied onto the dict.
    """
    today = ny_today()
    children = getattr(parent, "directory_children", None)
    if children is None:
        children = parent.household_dependents.filter(
            relationship="child", date_of_birth__isnull=False
        )
    rows = []
    for child in children:
        dob = child.date_of_birth
        if dob is None:
            continue
        age = age_on(dob, today)
        if age is None or age >= 18:
            continue
        if minor_account_for_dependent(child.name, dob):
            continue
        first = child_first_name(child.name)
        if not first:
            continue
        rows.append(
            {
                "id": child.id,
                "first_name": first,
                "birth_month": dob.month,
                "birth_day": dob.day,
            }
        )
    rows.sort(key=lambda row: (row["first_name"].casefold(), row["id"]))
    return rows


def directory_search_q(query: str | None) -> Q:
    """Every word must match the first or last name, so "maria smith" finds Maria Smith.

    Rows show "Maria S.", so a lone letter beside another word is an initial, not a substring.
    """
    words = [word.strip(".") for word in clean_search_text(query).split()]
    words = [word for word in words if word]
    match = Q()
    for word in words:
        lookup = "istartswith" if len(word) == 1 and len(words) > 1 else "icontains"
        match &= Q(**{f"first_name__{lookup}": word}) | Q(**{f"last_name__{lookup}": word})
    return match


def directory_queryset(viewer, query: str | None = None):
    """Members of the viewer's church with church visibility, 18+ (or no birth date), not blocked.

    A viewer with no ``church_id`` gets an empty queryset. This is never every church.
    """
    church_id = getattr(viewer, "church_id", None)
    if church_id is None:
        return User.objects.none()
    hidden = blocked_user_ids(viewer)
    qs = User.objects.filter(
        is_active=True,
        church_id=church_id,
        profile_visibility="church",
    ).filter(at_least_18_q())
    if hidden:
        qs = qs.exclude(pk__in=hidden)
    qs = qs.filter(directory_search_q(query))
    if viewer_may_see_household_children(viewer):
        qs = qs.prefetch_related(_directory_child_prefetch())
    return qs.order_by(Lower("first_name"), Lower("last_name"), "id")
