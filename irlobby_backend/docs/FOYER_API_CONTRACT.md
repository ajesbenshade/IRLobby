# The Foyer API contract

Mobile client contract for gatherings. Existing auth (`POST /api/users/register/`, `POST /api/users/login/`, `GET/PATCH /api/users/profile/`) is unchanged except for the profile and registration fields below. All authenticated routes use `Authorization: Bearer <access>`.

Dates are ISO-8601. Ages are computed in `America/New_York`. `capacity` is people, not accounts: `null` means unlimited, otherwise 1–500. `platform_fee_percent` is always `0`.

Giving and donations are out of scope for this build. There is no gift amount, Checkout Session, or church Stripe account in the API. Those can return later. RSVP stays free.

## Profile and registration

`POST /api/users/register/` (no auth)

Required on create: `date_of_birth` (`YYYY-MM-DD`) and `voting_member_attested` (`true`). Optional: `sex` (`male` | `female`).

`voting_member_attested` is the checkbox "I am a voting member of my church." CamelCase `votingMemberAttested` is accepted. `true` stores `voting_member_attested_at` as the server time. The client cannot send that timestamp. Missing or `false` is **400**:

```json
{ "voting_member_attested": ["You must confirm you are a voting member of your church."] }
```

A missing birth date, or one that makes the person under 18, is **400** on register. The same string is returned when `PATCH /api/users/profile/` sets `date_of_birth` (aliases `birthDate`, `birth_date`) to an under-18 date:

```json
{ "date_of_birth": ["Accounts are for voting members 18 and older."] }
```

Accounts are 18 and older. A 13–17 birth date cannot create an account. Rows that are already 13–17 are not migrated or deleted; those members can still update other profile fields. Sending their under-18 birth date again is rejected, and the stored date is left as it is. CoS/Aaron decide later whether to move those accounts onto a household or require them to age up.

Optional terms acceptance (see "Terms at sign-up" below): `terms_accepted`, `privacy_accepted` (bools), `terms_version`, `privacy_version` (strings, up to 32 characters).

Creating an account with Google or Apple uses the same two requirements. `POST /api/auth/google/mobile/`, `POST /api/auth/apple/mobile/`, and the web sign-in views (`google_sign_in`, `apple_sign_in`) reject a **new** account that is missing `voting_member_attested: true` or whose `date_of_birth` (aliases `birthDate`, `birth_date`) is missing or under 18. The 400 body uses the same keys and strings as register, and a created account stores `voting_member_attested_at`. Signing in to an account that already exists does not ask again.

`GET/PATCH /api/users/profile/` (auth)

New fields:

| Field | Read | Write |
|---|---|---|
| `date_of_birth` | yes | yes, aliases `birthDate`, `birth_date`. Under 18 is rejected with the string above |
| `sex` | yes | `male` or `female` |
| `voting_member_attested_at` | ISO datetime, or `null` when the account never checked the voting-member box | no |
| `church` | `{ "id", "name", "is_verified", "has_website_calendar" }` or `null` | no |
| `church_id` | id or `null` | yes, aliases `churchId`; `null` clears it |
| `is_church_admin` | bool | no |
| `event_limit_exempt` | bool: true for church admins, staff and the exempt list (see "Beta limits") | no |
| `next_host_available_at` | ISO datetime when the member may create their next gathering, or `null` if they can now or are exempt | no |
| `household_child_count` | int | no |

Member coordinates: `latitude` and `longitude` sent to `PATCH`/`PUT /api/users/profile/`, `PATCH /api/users/onboarding/` or registration are silently ignored (no error, not saved). Every user payload (profile, login, auth status, data export) still has both keys, always `null`. The typed town text is kept as before: `location` on the profile, `city` on onboarding (`city` in the profile response mirrors `location`). Gathering coordinates are unchanged. `python manage.py clear_user_coordinates` clears coordinates already stored. It only prints a count unless you pass `--apply`, and it is run by hand, never by a migration or deploy.

Church admins are `ajesbenshade@gmail.com`, `ajesbenshade@outlook.com`, and `aesbenshade@dock.org`.

## Churches

`GET /api/churches/?q=` (auth) → JSON array, verified churches first, max 20.

```json
{ "id": 1, "name": "Franconia Mennonite Church", "is_verified": true, "has_website_calendar": true }
```

Seeded verified churches: Franconia, Souderton, Blooming Glen, Plains, Zion, Perkasie, Deep Run East, and Finland Mennonite Church.

`POST /api/churches/` (auth)

```json
{ "name": "Typed Chapel" }
```

201 if created (always `is_verified: false`). 200 if that name already exists (case-insensitive). The response is only `id`, `name`, `is_verified`, and `has_website_calendar` (false for new churches).

## Household

`GET /api/users/household/` (auth)

```json
{
  "children": [
    { "id": 1, "name": "Child 1", "date_of_birth": "2017-03-04", "sex": "female", "age": 9 }
  ]
}
```

`POST /api/users/household/` (auth)

```json
{ "name": "Child 1", "date_of_birth": "2017-03-04", "sex": "female" }
```

201 returns the child object. Rules:

- Parent must have a birth date and be 18 or older (`parent` error).
- The child must be under 18. Adding someone who is 18 or older is **400** `{ "date_of_birth": "Only children under 18 can be added to a household." }` (same text on `PATCH` when a birth date would make them 18 or older). Children under 18, including 13–17, can still be added.
- A 13–17 year old who already has an account with the same birth date and the same name (first name, full name, or username) cannot be stored as a dependent (`name` error). New 13–17 accounts are no longer created; this still applies to accounts that already exist.

`DELETE /api/users/household/<id>/` (auth) → 204. Only that parent's child.

## Gatherings

`POST /api/activities/` and `PATCH /api/activities/<id>/` (auth, host)

New request fields (snake_case; camelCase aliases accepted):

| Field | Values |
|---|---|
| `audience_gender` | `everyone` (default), `men`, `women` |
| `age_min`, `age_max` | integers or `null`. Max must be ≥ min. |
| `capacity` | `null` or 1–500 |
| `list_on_church_calendar` | bool, default false |
| `host_kind` | `person` (default) or `church` |
| `host_church_id` | optional; church events default to Franconia Mennonite Church |

**Website calendar gate.** Each church has `has_website_calendar` (bool), which is true only when that church's website shows The Foyer calendar. At launch only Franconia Mennonite Church has it: a migration matches the church named exactly "Franconia Mennonite Church" (case-insensitive). Sending `list_on_church_calendar: true` on create or update is rejected unless the gathering's church has the flag. The gathering's church is `host_church` when set. Church-hosted gatherings without one default to Franconia. Otherwise it is the host's own profile church. The rejection is **400** with a flat body:

```json
{ "code": "church_calendar_unavailable", "detail": "Your church's website doesn't show The Foyer calendar yet." }
```

**"Public calendar event" also needs the flag.** Everywhere the backend treats a gathering as public, the gathering must be listed and approved and its church (resolved as above) must have `has_website_calendar`. That covers the feed, the open address, photo URLs and files without a signed token, `GET /api/activities/<id>/photos/download/` for any signed-in user, the `/api/public/events/<id>.ics` link (404 otherwise), and the Require-approval restriction. A listed and approved gathering whose church lacks the flag follows the normal member rules instead: hidden address, signed photo links, private `.ics` link. One shared helper in `activities/public_calendar.py` drives both the feed and the per-gathering check.

Edits that don't send `list_on_church_calendar: true` are not checked. The public calendar feed (`/api/public/calendar` and the `.ics`) shows only gatherings whose church (same rule) has `has_website_calendar`. `has_website_calendar` is on every church object: `GET/POST /api/churches/` and the `church` object nested in the profile, login and auth-status user payloads.

`host_kind: "church"` is rejected unless the caller is a church admin. Church-hosted events set `calendar_approved: true` immediately. A member event with `list_on_church_calendar: true` stays `calendar_approved: false` until an admin approves it. Clients cannot set `calendar_approved` directly. `platform_fee_percent` sent by the client is ignored and stored as `0`.

Response adds:

```json
{
  "audience_gender": "women",
  "age_min": 18,
  "age_max": null,
  "audience": "Women · 18+",
  "list_on_church_calendar": false,
  "calendar_approved": false,
  "host_kind": "person",
  "host_church_id": null,
  "host_name": "Sarah Host",
  "cover_photo_url": null,
  "going_count": 0,
  "my_rsvp": null,
  "photos": [],
  "platform_fee_percent": "0.00",
  "is_cancelled": false,
  "cancelled_at": null,
  "cancel_reason": "",
  "status": "active",
  "calendar_links": {
    "ics_url": "https://<host>/api/public/event.ics?token=<signed>",
    "webcal_url": "webcal://<host>/api/public/event.ics?token=<signed>",
    "google_url": "https://calendar.google.com/calendar/render?action=TEMPLATE&...",
    "outlook_url": "https://outlook.live.com/calendar/0/deeplink/compose?..."
  }
}
```

`is_cancelled`, `cancelled_at` (ISO datetime or `null`), `cancel_reason` (up to 280 characters, `""` if none) and `status` (`"cancelled"` when cancelled, otherwise `"active"`) are read-only and appear in every activity payload (list, detail, hosted, going). See "Cancel a gathering" below.

`audience` chip text: `Everyone`, `Women · 18+` (min ≥ 18 and no max), `Everyone · Ages 6+` (min under 18 and no max), `Everyone · Ages 6–17` (both bounds).

`host_name` is the person's first and last name, or the church name when `host_kind` is `church`. Clients that send `donation_enabled`, `suggested_donation`, or gift fields are ignored; those names are not accepted or returned.

`my_rsvp` when present:

```json
{ "status": "confirmed", "include_self": true, "dependent_ids": [1], "people_count": 2 }
```

### Discover gatherings (`GET /api/activities/`)

Auth required. These query params are additive. `latitude`, `longitude`, `radius` (default 10 km), `location`, `date_from`, and `date_to` are unchanged. Clients do not need to send `price_min`, `price_max`, `skill_level`, `tags`, or `age_restriction`. Prayer requests stay on `/api/prayers/` and are not mixed into this list.

Omit a param to skip that filter. Unknown `audience`, `ages`, and `type` values are ignored.

**`audience`** — exact match on `audience_gender`.

| Value | Matches |
|---|---|
| `everyone` | `audience_gender=everyone` |
| `men` | `men` |
| `women` | `women` |

**`ages`** — overlap of the gathering's `[age_min, age_max]` window with a bucket. A null `age_min` means no lower bound. A null `age_max` means no upper bound. The ranges match when they share at least one age.

| Value | Bucket |
|---|---|
| `kids_family` | 0–12 |
| `youth` | 13–17 |
| `adults` | 18 and older, no upper bound |
| `all` | no age filter |

Open-age gatherings (`age_min` and `age_max` both null) match `ages=all` and a request that omits `ages` only. They are not included in `kids_family`, `youth`, or `adults`. A window with only one bound is not open-age. Example: `age_min=5` with no max (5+) overlaps kids, youth, and adults. No min with `age_max=8` overlaps kids only.

**`type`** — stable slug. Exact match on the Design label stored in `category`. Sending that label, or the same slug, as `category` is also an exact match. Any other `category` value keeps the older substring search.

| `type` | Stored `category` (host create) |
|---|---|
| `worship_service` | Worship & service |
| `fellowship_meals` | Fellowship & meals |
| `kids_family` | Kids & family |
| `youth` | Youth |
| `small_groups` | Small groups |
| `music` | Music |
| `outreach` | Outreach |
| `other` | Other |

Web host-create and `irlobby_mobile` Create Activity offer only these labels. Rows still stored with older categories (Sports & Fitness, Social, and the rest) do not match a `type` slug until they are recategorized.

Example: `GET /api/activities/?audience=women&ages=adults&type=small_groups&date_from=2026-11-01T00:00:00Z&date_to=2026-11-30T23:59:59Z`

`GET /api/activities/hosted/` — gatherings you host.

`GET /api/activities/going/` — gatherings where your RSVP is `confirmed`.

The old `age_restriction` query filter is no longer applied.

## Who's coming and RSVP

`GET /api/activities/<id>/whos-coming/` (auth)

```json
{
  "me": { "name": "Sarah Host", "sex": "female", "age": 35, "eligible": true, "reason": null },
  "dependents": [
    {
      "id": 1,
      "name": "Child 1",
      "sex": "female",
      "age": 8,
      "eligible": false,
      "reason": "Outside this event's age range"
    }
  ],
  "note": "Only children in your household are listed. Teens with their own account RSVP for themselves."
}
```

Age is the age on the gathering's start date in `America/New_York`. Birth dates are not included. Gender reasons: `This gathering is for men.` / `This gathering is for women.` Missing sex on a gendered gathering: `Add a sex to join this gathering.`

`POST /api/activities/<id>/rsvp/` (auth)

```json
{ "include_self": true, "dependent_ids": [1] }
```

200, creates or replaces the caller's RSVP as `confirmed` (RSVP is free):

```json
{
  "status": "confirmed",
  "include_self": true,
  "dependent_ids": [1],
  "people_count": 2,
  "going_count": 2
}
```

400 if nobody is selected, a child is not in the caller's household, someone is ineligible (`people` array), or the added people would exceed `capacity` (`message`: `Activity is full`). Capacity counts each selected person. `null` capacity never fills.

`DELETE /api/activities/<id>/rsvp/cancel/` (auth) cancels the caller's RSVP.

`POST /api/activities/<id>/join/` remains for the legacy pending request and also counts people.

## Photos

`POST /api/activities/<id>/photos/` (auth, host or church admin on a church event). Multipart file field `image` (also accepts `photo` or `file`). JPEG, PNG, or WebP. Stored as a compressed JPEG. At most 50 per event, and 30 uploads per hour per user (see "Beta limits").

```json
{ "id": 4, "url": "https://<host>/api/activities/12/photos/4/" }
```

`GET /api/activities/<id>/photos/<photo_id>/` — no auth. Response is `image/jpeg` bytes, not JSON and not base64.

`DELETE /api/activities/<id>/photos/<photo_id>/` (auth, host) → 204.

## Giving

Out of scope. There is no `giving-link` endpoint, no gift Checkout Session, and no church Stripe account field. RSVP does not charge anyone. Giving can be added later without changing the RSVP contract.

## Church calendar approval

`POST /api/activities/<id>/calendar/approve/` (auth, church admin only)

The gathering must already have `list_on_church_calendar: true`. 200:

```json
{ "id": 12, "list_on_church_calendar": true, "calendar_approved": true }
```

## Chat

Allowed only for a confirmed going RSVP (yourself or at least one household child), the host, or a church admin when `host_kind` is `church`.

- `GET/POST /api/activities/<id>/chat/` → 403 `{ "error": "Not authorized" }` otherwise.
- `GET/POST /api/messages/conversations/` and `.../messages/` hide activity conversations the caller cannot access.
- WebSocket `ws/chat/<conversation_id>/` closes on connect when the match's gathering is not accessible.
- WebSocket `ws/?token=<access>&activityId=<id>` closes on connect when `activityId` is present and the caller cannot access that gathering. `join_activity` messages use the same rule.

## Public calendar (no auth)

`GET /api/public/calendar`

Only gatherings with `list_on_church_calendar: true` and `calendar_approved: true`, not cancelled, oldest first.

```json
{
  "events": [
    {
      "id": 12,
      "url": "https://irlobby.com/gatherings/12",
      "title": "Harvest Supper",
      "start": "2026-10-06T18:00:00+00:00",
      "end": null,
      "location": "Franconia meetinghouse",
      "host_name": "Sarah Host",
      "audience": "Everyone · Ages 6+",
      "description": "Bring a dish.",
      "cover_photo_url": null,
      "is_full": false
    }
  ]
}
```

Those eleven keys are the only event fields. No birth dates, emails, children, chat, or RSVP lists.

| Field | Meaning |
|---|---|
| `id` | gathering id (same id as `/api/public/events/<id>.ics` and the app) |
| `url` | web link to the gathering, `PUBLIC_WEB_BASE_URL` + `/gatherings/<id>` (default `https://irlobby.com/gatherings/<id>`) |

**Past gatherings are hidden by default.** A gathering is returned when its end (or its start, if it has no end) is no more than one day ago, i.e. `start >= now - 1 day OR end >= now - 1 day`.

Optional `?from=YYYY-MM-DD` replaces that lower bound with midnight `America/New_York` on that date (use it to show older gatherings, or to start later). A blank `from` uses the default. Any other value (not exactly `YYYY-MM-DD`, or not a real date) returns **400** `{"detail": "from must be a date in the form YYYY-MM-DD."}`.

`GET /api/public/calendar.ics` → `text/calendar; charset=utf-8`. `PRODID:-//The Foyer//EN`. Same events only, with the same past-event default and `?from=` (400 on a bad value). Subscribe in Apple Calendar by swapping the scheme: `webcal://<host>/api/public/calendar.ics` (same path, no Authorization header).

Feed properties:

| Property | Value |
|---|---|
| `X-WR-CALNAME` | `Church gatherings – The Foyer` (en dash) |
| `X-WR-TIMEZONE` | `America/New_York` |
| `UID` | `foyer-activity-<id>@franconiamennonite.org` (stable) |
| `DTSTAMP` | UTC time the file was generated |
| `LAST-MODIFIED` | the gathering `updated_at`, UTC |
| `SEQUENCE` | integer unix time of `updated_at` (bumps when the gathering is saved) |
| `Cache-Control` | `public, max-age=300` |

Timed instants are UTC (`...Z`), which match the `America/New_York` wall time stored on the gathering. Deleted gatherings and gatherings that are not both listed and approved are omitted from the next feed (there is no tombstone, so they are not sent as `CANCELLED`).

Photo links in `.ics` files (`calendar.ics`, `events/<id>.ics`, and the signed `event.ics`) are absolute on `PUBLIC_API_BASE_URL` (default `https://api.irlobby.com`), on a `Photo: <url>` line at the end of `DESCRIPTION`, e.g. `Photo: https://api.irlobby.com/api/activities/12/photos/3/`. Uploaded photos are only linked for gatherings on the public calendar (that file needs no token); other gatherings only link an external `https://` image if they have one, otherwise no `Photo:` line. The single-event files (`events/<id>.ics` and `event.ics`) keep working for past gatherings.

**Rate limit:** `GET /api/public/calendar`, `/api/public/calendar.ics`, `/api/public/events/<id>.ics` and `/api/public/event.ics` share the anonymous DRF throttle scope `public_calendar`, default `60/min` per client (env `PUBLIC_CALENDAR_THROTTLE_RATE`). The client is identified like the other anonymous throttles (`X-Forwarded-For` from nginx, else `REMOTE_ADDR`). Over the limit → **429** with `Retry-After`.

**Caching:** unchanged. The `.ics` responses send `Cache-Control: public, max-age=300` (`event.ics`: `private, max-age=300`). The JSON feed sends no `Cache-Control` header.

CORS allows `https://franconiamennonite.org`.

## Calendar links (no device calendar permission)

List and detail responses (`GET /api/activities/`, `GET /api/activities/<id>/`, and the hosted and going lists) include `calendar_links` when the caller is authenticated. The phone opens these URLs; it does not request calendar permission.

```json
{
  "ics_url": "https://<host>/api/public/events/12.ics",
  "webcal_url": "webcal://<host>/api/public/events/12.ics",
  "google_url": "https://calendar.google.com/calendar/render?action=TEMPLATE&text=Harvest%20Supper&dates=20261006T180000Z/20261006T200000Z&details=Host%3A%20Sarah%20Host%0ABring%20a%20dish.&location=Franconia%20meetinghouse",
  "outlook_url": "https://outlook.live.com/calendar/0/deeplink/compose?subject=Harvest%20Supper&body=Host%3A%20Sarah%20Host%0ABring%20a%20dish.&startdt=2026-10-06T18%3A00%3A00Z&enddt=2026-10-06T20%3A00%3A00Z&location=Franconia%20meetinghouse"
}
```

| Field | Meaning |
|---|---|
| `ics_url` | `.ics` file. Safari and the Apple Calendar app open it with no `Authorization` header. |
| `webcal_url` | the same URL with the `webcal://` scheme |
| `google_url` | `https://calendar.google.com/calendar/render?action=TEMPLATE` with `text`, `dates` (`YYYYMMDDTHHMMSSZ/YYYYMMDDTHHMMSSZ`), `details`, and `location` |
| `outlook_url` | `https://outlook.live.com/calendar/0/deeplink/compose` with `subject`, `body`, `startdt`, `enddt` (ISO UTC), and `location`. Work and school accounts can use the same query on `https://outlook.office.com/calendar/0/deeplink/compose`. |

Approved church-calendar gatherings (`list_on_church_calendar` and `calendar_approved`) use a public file:

`GET /api/public/events/<id>.ics`

Any other gathering uses an unguessable token that is only returned inside the authenticated `calendar_links` object:

`GET /api/public/event.ics?token=<signed>`

The token is a stable Django signature of the gathering id (`salt` `foyer-event-ics`). It does not change between requests. A missing token, a bad signature, a forged id, or a deleted gathering is `404` with an empty body. `GET /api/public/events/<id>.ics` is also `404` unless that id is on the approved public calendar, so private ids cannot be walked.

Both files are `text/calendar; charset=utf-8` and use `PRODID:-//The Foyer//EN`. The per-gathering file contains only title (`SUMMARY`), start (`DTSTART`), end (`DTEND` when the end is after the start), location, description, and host name (the description begins with `Host: <name>`). It has no `ATTENDEE`, email, household, minor, or other contact data. `Cache-Control` is `public, max-age=300` for the public file and `private, max-age=300` for the token file.

If `end_time` is null, or not after the start, the `.ics` omits `DTEND`. Google and Outlook links still send a positive range by using the start plus one hour. A start and end that fall on America/New_York midnights a whole number of days apart are still written as UTC instants, not a zero-length event.

## Stripe

The Foyer flow does not use Stripe. Connect onboarding, ticket checkout, and QR validation remain in the codebase from IRLobby and are unused by gatherings. `platform_fee_percent` on an activity is still forced to `0`. Giving can return later; this build does not request `card_payments` or create direct charges.

---

# Social features (additive; builds 88/89 keep working)

Every endpoint below requires auth unless stated. Nothing here removes or renames an existing field.

## Family members (spouse and children)

`GET /api/users/household/` now returns `children` (unchanged) and `members`:

```json
{
  "children": [ { "id": 1, "name": "Kid", "date_of_birth": "2017-03-31", "sex": "female", "age": 9,
                  "relationship": "child", "birth_month": 3, "birth_year": 2017 } ],
  "members": [
    { "id": 1, "name": "Kid", "relationship": "child", "sex": "female", "birth_month": 3, "birth_year": 2017, "age": 9 },
    { "id": 2, "name": "Pat", "relationship": "spouse", "sex": "male", "birth_month": null, "birth_year": null, "age": null }
  ]
}
```

`POST /api/users/household/`
- Child: `{ "name", "sex"?, "birth_month": 1-12, "birth_year": 2017 }`, or the old `{ "date_of_birth": "YYYY-MM-DD" }` (also `birth_date`). `relationship` defaults to `"child"`. Must be under 18.
- Spouse: `{ "name", "relationship": "spouse", "sex"? }`. Any birth data is ignored; a spouse is an adult with age `null`. One spouse per household.
- 201 returns the legacy child object (plus `relationship`, `birth_month`, `birth_year`) and a `members` list. Other relationships → 400 `relationship`.
- When only month/year is stored, `date_of_birth` is `null` (older builds saw the last day of the month). Ages still use the last day of the month so a child never looks older. See "Birthdays (additive)" below for `birth_day` and `birth_precision`.

`DELETE /api/users/household/<id>/` → 204 (unchanged).

`POST /api/activities/<id>/rsvp/` accepts `member_ids` (same list as `dependent_ids`; both are merged). The response and `my_rsvp` return both `dependent_ids` and `member_ids`. A spouse counts as an adult for sex rules and any age range, except events with `age_max` under 18.

`GET /api/activities/<id>/whos-coming/` returns the same people under `dependents` and `members` (each has `relationship`, `birth_month`, `birth_year`, `birth_day`, `birth_precision`; spouse `age` is `null`). `birth_day` and `birth_precision` use the same values as the household endpoint: `birth_day` is `null` and `birth_precision` is `"month"` for a month-only child, `birth_day` is 1-31 and `birth_precision` is `"day"` when a full date is stored, and a spouse has all four birth fields `null`. This list is only the requesting user's own household (parent-only data); another user's call never includes these children. `date_of_birth` is not included here.

## Host-only attendees, and past-event attendees

`GET /api/activities/<id>/attendees/`

Host (or church admin on a church event) or staff, any time:

```json
{ "going_count": 4,
  "households": [ { "name": "Guest Smith",
    "people": [ { "name": "Guest Smith", "relationship": "self",   "age_band": "adult" },
                { "name": "Pat",         "relationship": "spouse", "age_band": "adult" },
                { "name": "Kid",         "relationship": "child",  "age_band": "under 13" } ] } ] }
```

`age_band` is `"under 13"`, `"13-17"` or `"adult"`. No emails, phones, locations, birth dates, usernames or ids.

A non-host with a confirmed going RSVP, once the event has started (ongoing or past): names only.

```json
{ "going_count": 4, "attendees": [ { "user_id": 12, "name": "Adult S." }, { "user_id": null, "name": "Teen S." } ] }
```

One row per other going account (household members are never listed). You are not listed. Blocked users (either direction) are omitted. `user_id` is `null` for under-18 accounts unless you are accepted friends, so a stranger cannot open a minor's profile. Anyone else, or before the event starts → 403.

## Profile visibility, contact toggles, reports

New fields on `GET/PATCH /api/users/profile/` (own profile; also in the login payloads):
`profile_visibility` (`only_me` default | `friends` | `church` | `public`), `phone` (E.164, for example `+12155550123`; 10-digit US numbers are normalized; invalid → 400; empty clears), `show_email` (false), `show_phone` (false), `dm_from_shared_events` (false), plus the mailing-address fields below.

`GET /api/users/<id>/profile/` (the "profile card"; the path is final unless the mobile team prefers another):

```json
{ "id": 7, "first_name": "Owner", "avatar_url": "https://…", "bio": "first 160 chars", "friendship": "none", "visible": true, "email": "…", "phone": "+1…" }
```

- `friendship`: `none` | `friends` | `pending_outgoing` | `pending_incoming` | `self`.
- `email` / `phone` / `mailing_address` appear only if the owner turned `show_email` / `show_phone` / `show_mailing_address` on AND the viewer is inside the owner's level. Levels nest: `public` = any logged-in user; `church` = same church (or accepted friend); `friends` = accepted friends; `only_me` = nobody else. `mailing_address` also needs a saved street, city, state, and ZIP (see below).
- Under-18 accounts are visible only to accepted friends regardless of the setting.
- The `church` level includes accepted friends: an accepted friend sees a church-level profile even when they are not in the owner's church (or have no church). A non-friend from another church gets 404, and a pending request is not enough.
- If the viewer is not allowed the full card but could still send a friend request (shared attended event, same church, or a public adult), they get `{ "id", "first_name", "friendship", "visible": false }` so the Add Friend button can work.
- Otherwise 404. Blocked in either direction → 404. Your own id returns your own `email` and `phone`. Your own id includes `mailing_address` only when you turned `show_mailing_address` on and a full address is saved (the edit form uses `GET /api/users/profile/`, which always returns the raw fields).
- Never includes location, family, birth year or date, username or last name. The only birth data is `birthday: {month, day}` for an adult who chose to share it (see "Birthdays (additive)"). The account City (`location` / `city`) is never used as the mailing city and is still never shown here.

`POST /api/users/<id>/report/` `{ "reason": "inappropriate|spam|harassment|fake_profile|threat|other", "description"? }` → 201 `{ "id", "status" }` (creates an `AbuseReport`). Blocking uses the existing `POST /api/moderation/block/<id>/` and `DELETE /api/moderation/unblock/<id>/`; blocking now also removes any friendship.

Phone numbers are never present in any other response (chat, attendees, who's-coming, calendar, .ics, lists, the Directory).

## Directory

`GET /api/directory/?q=&page=` (auth)

Paginated list of members of the signed-in viewer's home church (`viewer.church_id`). A Franconia Mennonite Church member sees that directory because it is their church. The response is never a list of every church. Page shape matches the other list endpoints (`PageNumberPagination`, page size 20):

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 7,
      "first_name": "Maria",
      "last_initial": "S",
      "avatar_url": "https://…",
      "household_children": [
        { "id": 3, "first_name": "Pippa", "birth_month": 3, "birth_day": 4 }
      ]
    }
  ]
}
```

- **401** when not signed in.
- A signed-in viewer with no `church_id` gets **200** with an empty page (`count: 0`, `results: []`). A member of one church does not see another church's members. Friendship does not widen the list.
- Listed people: active members of the viewer's church whose `profile_visibility` is `church`. `only_me`, `friends`, and `public` are left out. You are included when you qualify.
- Age uses `America/New_York` and the same calendar math as `age_on`. Under-18 accounts are never rows. An account with no birth date is listed (the rest of the app treats that as an adult). Feb 29 birthdays stay 17 through Feb 28 of a non-leap year and turn 18 on March 1.
- People blocked in either direction are left out (`BlockedUser`, the same helper as friends and prayers).
- Sorted A–Z by first name, then last name, then id. Name sorting is case-insensitive.
- `q` is optional. Blank means no search. Otherwise it is a case-insensitive substring match on the adult's first name or last name, so one letter matches a last initial when that letter appears in the last name. With more than one word, every word must match, and a single letter matches the start of a name, so `Maria S.` and `maria smith` both find Maria Smith. Child names are not searched.
- Each adult row is only `id`, `first_name`, `last_initial`, `avatar_url`, and `household_children`. `last_initial` is one capital letter from the last name, or `""` when there is no last name. `avatar_url` is `""` when unset. No email, phone, city, mailing address, bio, sex, or birth date.
- Opening an adult uses the existing `GET /api/users/<id>/profile/` card and its visibility checks. There is no separate directory detail URL, and no profile URL for a child.

`household_children` is always a list. It is empty unless every one of these holds: the parent row is listed (`profile_visibility` `church`), the parent has `show_household_in_directory` on, and the viewer belongs to that same church and has a birth date that makes them 18 or older. A viewer with no birth date can see adult rows and still gets `[]` for children. A block either way removes the parent row, so that parent's children are not shown either.

Each child object is only `id` (the household member id, not a user id), `first_name`, `birth_month`, and `birth_day`. No year, last name, photo, sex, mailing address, email, or phone. `first_name` is the first word of the household member's stored name. Children are under-18 household members with a full `date_of_birth`. A month-and-year-only child, a spouse, and any household row that is 18 or older are left out. A 13–17 year old who already has a user account (the same name and birth-date match the household rules use) is left out of `household_children` and is also not an adult row. Children are never top-level `results` entries. Nested children are sorted by first name, then id.

`show_household_in_directory` (bool, default `false`) is on `GET/PATCH /api/users/profile/` and on the user object in login and auth-status payloads, with the other profile fields. Patching it does not require `profile_visibility` to already be `church`; the Directory still hides the children until it is. Migration `users/0017_user_show_household_in_directory`. No other new columns.

Birthday wishes to a parent are not implemented. 1:1 chat exists, and a message is plain text with no `style` field, so this release does not add a wish endpoint or a birthday-card message type. `POST /api/directory/wishes/` is not a route. When it ships, the intended call is that path with `{ "child_id": <household member id> }` from a signed-in adult in the parent's church who is accepted friends with the parent. The server would reuse the parent's 1:1 and store `style: "birthday_card"` plus the child's first name. Not friends would be 403. Anyone blocked, opted out, or asking about a child who is not listed would be 404.

Gathering RSVP and host views are unchanged: hosts still do not see a child's birthday there. Adult `show_birthday` is unchanged.

### Mailing address (optional)

`GET/PATCH /api/users/profile/` (own profile, and the same user object on login) adds:

- `mailing_street` (string, default `""`)
- `mailing_street2` (string or `null`; apartment / suite; empty or `null` clears to `null`)
- `mailing_city` (string, default `""`). This is **not** the account City. `location` / `city` on the same profile is unchanged by these fields, and saving `location` does not fill `mailing_city`.
- `mailing_state` (2-letter USPS abbreviation, stored uppercase: 50 states, DC, PR, VI, GU, AS, MP, AA, AE, AP). Anything else → 400 `{"mailing_state": ["Use a 2-letter US state abbreviation."]}`.
- `mailing_postal` (5-digit ZIP, or ZIP+4 stored as `12345-6789`). Nine digits and `12345 6789` are normalized to the hyphen form. Anything else → 400 `{"mailing_postal": ["Enter a 5-digit ZIP code, or a ZIP+4."]}`.
- `show_mailing_address` (bool, default `false`).

Rules:

- `show_mailing_address: true` needs street + city + state + ZIP. Apartment is optional. Missing any of those → 400 `{"show_mailing_address": ["Add a street, city, state, and ZIP before showing your mailing address."]}`. State and ZIP are still checked when the flag is off.
- Sending every address field empty stores no address (`""` / `null`). A partial address may be saved only while `show_mailing_address` is false.
- Turning `show_mailing_address` off keeps the saved address and hides it from everyone else. The owner still sees the raw fields on `GET /api/users/profile/`.

`GET /api/users/<id>/profile/` (member profile, the directory **detail**) adds `mailing_address` only when the viewer is inside the owner's `profile_visibility` **and** `show_mailing_address` is true **and** street, city, state, and ZIP are saved. Otherwise the key is absent (including the limited `visible: false` card, a 404, and show-off).

```json
"mailing_address": {
  "street": "123 Main St",
  "street2": "Apt 4",
  "city": "Harleysville",
  "state": "PA",
  "postal": "19438",
  "formatted": "123 Main St\nApt 4\nHarleysville, PA 19438"
}
```

`street2` is `null` when there is no apartment. `formatted` is Street, then Apt on its own line when present, then `City, ST ZIP`.

`GET /api/directory/` list results never include a mailing address. A list row stays avatar, first name, and last initial: no `mailing_address`, `mailing_street`, `mailing_street2`, `mailing_city`, `mailing_state`, `mailing_postal`, or `show_mailing_address`. This change does not add directory list rows. The same omission applies to friend lists, attendee lists, and every other list.

Database: `users.User` mailing fields, migration `users/0018_user_mailing_address` (depends on directory `0017_user_show_household_in_directory`). Voting-member attestation is the next migration, `users/0019_user_voting_member_attested_at`, which depends on `0018`.

## Friends

- `POST /api/friends/requests/` `{ "user_id": 7 }` → 201 `{ "id", "direction": "outgoing", "status": "pending", "user": {"id","first_name","avatar_url"}, "created_at" }`. Re-sending is 200 (idempotent). If they already asked you, it accepts (`status: "accepted"`). 400 self/bad id; 403 if the target is not reachable; 404 unknown or blocked; 409 already friends; 429 rate limit (30/hour, `FRIEND_REQUEST_THROTTLE_RATE`).
- Reachable = you both attended a started event, same church, or the target's visibility is `public` (adults only; a minor needs a shared event or church).
- `GET /api/friends/requests/` → `{ "incoming": [ … ], "outgoing": [ … ] }` (pending only; same item shape). A declined request still shows as pending to the sender.
- `POST /api/friends/requests/<id>/accept/` and `/decline/` (recipient only) → `{ "id", "status" }`; otherwise 404.
- `GET /api/friends/` → `{ "friends": [ { "user_id", "first_name", "avatar_url", "since" } ] }`.
- `DELETE /api/friends/<user_id>/` → 204 unfriends (or withdraws your own pending request); 404 if nothing to remove.

## 1:1 chat

Same `Conversation`/`Message` tables as gathering chat (a conversation whose match has no activity). Messages use the existing endpoints: `GET/POST /api/messages/conversations/<id>/messages/` and websocket `ws/chat/<id>/`.

Who may message: accepted friends. If the recipient has `dm_from_shared_events` on, adults who attended a shared (started) event with them may too. A person who opted in may also reply to someone who already wrote to them. Any under-18 on either side → friends only. Blocks cut both ways. Rules are re-checked on every send (REST and websocket); unfriending or blocking stops sending immediately.

- `GET /api/messages/direct/` → `{ "conversations": [ { "id", "other_user": {"id","first_name","avatar_url"}, "last_message": {"id","message","userId","createdAt"} | null, "muted", "can_send", "created_at" } ] }`.
- `POST /api/messages/direct/` `{ "user_id" }` → 201 new / 200 existing conversation summary (same shape); 403 not allowed; 404 unknown or blocked.
- `POST /api/messages/direct/<id>/mute/` `{ "muted": true|false }` → `{ "id", "muted" }` (muted = no push).
- `POST /api/messages/direct/<id>/leave/` → `{ "id", "left": true }`; hides it for you; starting the chat again restores it.
- `POST /api/messages/direct/<id>/report/` `{ "reason", "description"?, "message_id"? }` → 201 `{ "id", "status" }`.
- `POST /api/messages/direct/<id>/block/` → 201; blocks the other person and removes the friendship.
- Sending (POST messages in a 1:1 chat, starting a chat) is rate-limited to 120/hour (`DIRECT_MESSAGE_THROTTLE_RATE`). Non-members, blocked, or left → empty list on GET / 400 on POST (existing behavior); direct-endpoint actions → 404.
- `/api/messages/conversations/` still lists gathering chats only.
- Message `user` objects (REST and websocket) are `{ "id", "firstName" }`; email is no longer returned.
- Every saved message is delivered to open `ws/chat/<id>/` sockets as `chat.message`, including messages sent over REST (gathering, 1:1, and prayer chats, and the cancellation note). Delivery is best effort: a client should refetch over REST after it reconnects.
- `ws/chat/<id>/` answers `{ "type": "ping" }` with `{ "type": "pong" }`, so a client can detect a dead connection. It closes with code `4403` when the viewer loses access while connected; do not reconnect after that code.
- `GET /api/messages/conversations/` is ordered by latest message and each row has `activityTitle` (the gathering's name).

## Cancel RSVP and clearing a pass

`DELETE /api/activities/<id>/rsvp/cancel/` now also deletes your swipe for that activity, so the card returns to the deck. 400 if the event has started, you are the host, or you have no RSVP. For a host the 400 body is `{ "detail": "Hosts can't cancel an RSVP; use Cancel this gathering instead." }`; hosts use `POST /api/activities/<id>/cancel-event/`.

`DELETE /api/swipes/<activity_id>/swipe/` → 200 `{ "deleted": true|false }` (idempotent). 404 only if the activity does not exist.

## Cancel a gathering

`POST /api/activities/<id>/cancel-event/` (auth) body `{ "reason"?: string }` (up to 280 characters, trimmed; optional).

Who: the host, staff, or a church admin on a church-hosted event (the same rule as every other host action). Response: 200 with the full activity payload (same shape as `GET /api/activities/<id>/`), now with:

```json
{ "id": 12, "is_cancelled": true, "cancelled_at": "2026-10-02T14:00:00Z", "cancel_reason": "Snow storm", "status": "cancelled" }
```

| Status | When |
| --- | --- |
| 200 | Cancelled now, or already cancelled (idempotent: returns the current state and sends nothing again; the first reason and time are kept) |
| 400 | `reason` is not text or is over 280 characters (`{ "reason": … }`); or the event has already started or ended (`{ "detail": "This gathering has already started, so it can't be cancelled." }`) |
| 401 | not signed in |
| 403 | signed in but not the host, staff, or church admin of this event |
| 404 | the activity does not exist or is not visible to the caller (same visibility as the detail endpoint) |

What happens:
- RSVPs are kept (nothing is deleted); `my_rsvp` and the going list still show them.
- Every confirmed attendee and every pending requester (see "Require approval") except the host and whoever cancelled gets one push notification (`title` "<title> was cancelled", body "<title> was cancelled. Reason: <reason>", data `{ "type": "activity_cancelled", "activityId", "screen": "Activity" }`), including accounts that are going only for a spouse or child. Declined requests are not notified. Sent after the database commit, through the Expo push helper (respects the user's `pushNotifications` preference). There is no separate in-app notification inbox.
- If a gathering chat already exists, a message "<title> was cancelled by the host. Reason: …" is added to it (sender = the person who cancelled). The chat stays fully open after cancelling: reads and sends (REST and websocket) keep working, so the host can announce a new date.
- Cancelled gatherings are left out of `GET /api/activities/` (the swipe deck and browse list), `GET /api/public/calendar`, `GET /api/public/calendar.ics` and `GET /api/public/events/<id>.ics` (404). They are still returned by `GET /api/activities/<id>/`, `/hosted/` and `/going/` with `is_cancelled: true`; photos and the signed-token `event.ics` keep working (that file now carries `STATUS:CANCELLED`).
- New RSVPs (`POST /rsvp/`), legacy `POST /join/`, swipes (`POST /api/swipes/<id>/swipe/`, `POST /api/swipes/`) and ticket purchases on a cancelled gathering → 400.
- Clients cannot set `is_cancelled`, `cancelled_at` or `cancel_reason` through `PATCH`.

## Require approval

A host can ask to approve each guest before they are going. Off by default.

**Host setting** (`POST /api/activities/` and `PATCH /api/activities/<id>/`, host only like every other field; guests get 403 on PATCH):
- `requires_approval` (bool, also `requiresApproval`) and `allow_rerequest` (bool, also `allowRerequest`): after a decline, the guest may ask again.
- 400 `{ "requires_approval": … }` on a church-hosted event (`host_kind: "church"`) or one on the public church calendar (`list_on_church_calendar` and `calendar_approved`). A member event that is listed but not yet approved by the church may keep it, but `POST /calendar/approve/` then answers 400 until the host turns it off.
- 400 `{ "requires_approval": "Review your pending requests before turning off Require approval." }` when switching it off while requests are pending. Switching it on affects only new RSVPs; people already going stay going.

**Activity payload** (every activity payload, for anyone who can see the event) adds `requires_approval`, `allow_rerequest` and `my_request_status`: `"none"` | `"pending"` | `"approved"` (a confirmed RSVP) | `"declined"`. Host and staff also get `pending_count` (number of requests waiting, blocked accounts left out); other users do not get that key. `my_rsvp.status` is `"pending"` for a request. The RSVP response also carries `my_request_status` and `my_request_reason`.

`my_request_reason` is the host's decline note, shown only to the requester: it is the stored note (string, up to 280 characters) when `my_request_status` is `"declined"` and the host wrote one, and `null` in every other case (no note, pending, approved, none, or any other viewer, including the host and staff). It is never `""`. The note is stored on the request as `decline_reason` and cleared when the request goes back to pending (re-request) or is approved.

**Guest: ask to join.** `POST /api/activities/<id>/rsvp/` (same body as today: `include_self`, `dependent_ids`, `member_ids`). On a Require-approval event, for anyone but the host:

```json
{ "status": "pending", "my_request_status": "pending", "include_self": true, "dependent_ids": [4], "member_ids": [4], "people_count": 2, "going_count": 3 }
```

- 200, a `pending` `ActivityParticipant` is created or updated. Eligibility (audience, age) is still checked; capacity is not (the host checks when approving). Pending people never count in `going_count`, `participant_count`, `spots_left`, attendees, reminders, or `/going/`, and get no exact address, no gathering chat and no attendee list.
- Asking again while pending is idempotent (200; the party is updated; the host is not notified again).
- Declined: 400 `{ "detail": "The host declined your request." }`, unless `allow_rerequest` is true, in which case it becomes pending again (and the host is notified). A declined guest cannot clear the decline by cancelling or leaving while `allow_rerequest` is false (same 400).
- Already confirmed: unchanged behaviour (party edits, capacity check). The host RSVPing to their own event is unchanged (instantly confirmed).
- Blocked either way with the host: 404 `{ "detail": "Not found." }`, as if the event were hidden.
- Withdraw: `DELETE` (or `POST`) `/api/activities/<id>/rsvp/cancel/` deletes the pending request and your swipe, like cancelling an RSVP.
- `GET /api/activities/going/` stays confirmed-only; add `?include_pending=true` to also list events where your request is pending (`my_rsvp.status` tells them apart).

**Host: list requests.** `GET /api/activities/<id>/requests/?status=pending` (default; also `approved` = confirmed, `declined`). Host, staff, or church admin on a church event; 401 anonymous; 403 anyone else; 404 if the event is missing or hidden; 400 for an unknown status. Works on cancelled and started events.

```json
{
  "pending_count": 2,
  "spots_left": 5,
  "requests": [
    {
      "id": 31,
      "user_id": 8,
      "requested_at": "2026-10-02T14:00:00Z",
      "decided_at": null,
      "status": "pending",
      "decline_reason": null,
      "party": { "size": 3, "include_self": true, "members": [ { "name": "Lily", "relationship": "child", "age_band": "under 13" } ] },
      "card": { "first_name": "Ana", "age_band": "adult", "avatar_url": "https://…", "bio": "…", "church_name": "Plains Mennonite Church" }
    }
  ]
}
```

- `decline_reason` is the host's own note on a declined request (`null` if none or not declined); it is the same text the requester sees as `my_request_reason`.
- `id` is the participant id used in the approve/decline URLs. `spots_left` is `capacity` minus people going (never below 0), `null` without a capacity. `pending_count` is always the number of pending requests whatever the `status` filter. Oldest request first. The host themselves and accounts blocked either way with the host are left out.
- `card` shows first name, avatar and bio regardless of the requester's `profile_visibility`; `church_name` is `null` with no church. Never email, phone, last name or birth date. For an under-18 requester the card is only `first_name` and `age_band` (`avatar_url` and `bio` are `null`, no `church_name`). Family members are `name`, `relationship`, `age_band` only. `age_band` is `"under 13"`, `"13-17"` or `"adult"` on the event date.

**Host: decide.** `POST /api/activities/<id>/requests/<participant_id>/approve/` and `POST …/decline/` (body optional `{ "reason": string }`, up to 280 characters, trimmed; decline only; stored as the request's `decline_reason`, blank if none). Same permissions as the list; 404 for an unknown request, one on another event, or a blocked requester.

```json
{ "request": { /* same item as in the list, with status "approved" or "declined" */ }, "going_count": 4, "spots_left": 2 }
```

| Status | When |
| --- | --- |
| 200 | Decided now, or already in that state (idempotent, nothing sent again). A host may approve a declined request they reconsider. |
| 400 | The event is cancelled, or has started or ended; `reason` too long or not text; decline of a request that is already approved |
| 409 | Approve only: the whole party does not fit in the remaining spots (`{ "detail": "Not enough spots for this party." }`; self, spouse and children all count; no capacity = always fits) |

Approving locks the gathering row (`select_for_update`, the same lock RSVP takes) so two approvals cannot overbook the last spots.

**Push notifications** (after the database commit, through the Expo helper, never repeated for idempotent calls):
- Host: title "New request to join <title>", body "<First name> asked to join <title>.", data `{ "type": "join_request", "activityId", "userId", "screen": "Requests" }`. Sent for a new request, or a re-request after a decline; not when a pending request is repeated.
- Requester: title "Your request to join <title> was approved" / "…was declined"; body "Your request to join <title> was approved." / "…declined. Reason: <reason>" (reason only when the host gave one); data `{ "type": "join_request_approved" | "join_request_declined", "activityId", "screen": "Activity" }`.
- Cancelling the gathering also notifies pending requesters (same text as attendees); declined requesters are not notified.

## Full gatherings

A gathering with a capacity is **full** when confirmed people (the account holder if going, plus every spouse and child going) reach `capacity`. Pending requests never count. No capacity (`null`) is never full. Fullness is computed from the RSVPs each time, never stored, so a freed spot (cancelled RSVP, host removal, a smaller party) reopens the gathering by itself. A cancelled gathering uses the same rule.

- **Payload:** every activity payload has `is_full` (bool). `GET /api/public/calendar` items also have `is_full`; full church events stay on the calendar JSON and `.ics`.
- **Deck:** `GET /api/activities/` leaves out full gatherings for people with no RSVP or request row on them (any status) who are not the host or staff. Anyone with a confirmed, pending or declined row, the host, and staff still see it, and `GET /api/activities/<id>/` works for everyone with the link.
- **Joining a full gathering** (new RSVP, a declined guest asking again with `allow_rerequest`, legacy `POST /join/`, a new request on a Require-approval gathering) → 400 `{ "detail": "This gathering is full.", "message": "Activity is full" }` (`message` is the older clients' text). Swipe-right (`POST /api/swipes/<id>/swipe/`, `POST /api/swipes/`) on a full gathering you have no row on → 400 `{ "error": "This gathering is full.", "detail": "This gathering is full." }` (the swipe-list endpoint puts it under `detail` and `activity`). Swipe-left is allowed. Host, staff and anyone with a row can still swipe.
- **Existing participants keep working:** an already confirmed guest re-sending the same or a smaller party gets 200; growing it past capacity is 400. A pending request can still be edited or withdrawn.
- **Party too big, event not yet full:** 400 `{ "detail": "Not enough spots for this party.", "message": "Activity is full" }` on RSVP (the same wording the host's approve uses). Approving on a full gathering stays 409 `Not enough spots for this party.`
- Require-approval gatherings are full by approved (confirmed) people only.

## Photo downloads

`GET /api/activities/<id>/photos/download/` → `{ "photos": [ { "id", "filename", "url", "expires_at" } ] }`. Allowed: any logged-in user for public-calendar events; otherwise host, staff, or a confirmed going attendee once the event has started; else 403. Each `url` is a signed original (about 1 hour, separate salt) that needs no auth header and responds with `Content-Disposition: attachment` and `Cache-Control: private`. Invalid or expired → 403. Every photo of the event is included (no per-photo opt-out).

## Hidden addresses

For member-hosted events (`host_kind` `person`, not on the public church calendar), `location`, `latitude` and `longitude` are `null` in activity responses unless the viewer is the host, staff, has a going RSVP, or holds a paid ticket. Church-hosted and public-calendar events are unchanged. A public-calendar event here means listed, approved, and its church has `has_website_calendar`. `calendar_links` for a viewer who cannot see the address use an `ics_url` whose file has an empty `LOCATION`, and Google/Outlook links with no location.

# Apple App Store compliance pack

## Terms at sign-up

`POST /api/users/register/` also takes these optional fields (camelCase `termsAccepted`, `privacyAccepted`, `termsVersion`, `privacyVersion` work too):

| Field | Type | Effect |
| --- | --- | --- |
| `terms_accepted` | bool | `true` sets `terms_accepted_at` to now |
| `privacy_accepted` | bool | `true` sets `privacy_accepted_at` to now |
| `terms_version` | string, up to 32 | stored as `terms_version` when terms are accepted |
| `privacy_version` | string, up to 32 | stored as `privacy_version` when privacy is accepted |

Old clients that send none of them keep working: nothing is stamped and the existing onboarding screen still collects acceptance (`PATCH /api/users/onboarding/`). An existing timestamp is never overwritten.

`POST /api/auth/apple/mobile/` and `POST /api/auth/google/mobile/` accept the same four fields in the request body and stamp them on the signed-in account the same way (new or existing; once only). A new Google or Apple account still has to send `date_of_birth` and `voting_member_attested: true` (see Profile and registration). An existing account can sign in without them.

Setting `REQUIRE_TERMS_ON_REGISTER` (environment variable, default `false`): when `true`, register answers 400 without both acceptances:

```json
{ "terms_accepted": "You must accept the Terms of Use to create an account.", "privacy_accepted": "You must accept the Privacy Policy to create an account." }
```

(Only the missing key is present.) It applies to `register` only, not to social sign-in.

## App config (public)

`GET /api/config/` (no auth; a bad token header is ignored) → 200:

```json
{
  "terms_url": "https://irlobby.com/terms",
  "privacy_url": "https://irlobby.com/privacy",
  "support_email": "support@irlobby.com",
  "church_admin": { "name": "Pastor Rob", "email": "rob@example.org", "phone": "+12155550100" }
}
```

`terms_url`, `privacy_url` and `support_email` are strings (or `null` if configured blank). `church_admin` is `null` when no contact is configured; otherwise each of `name`, `email`, `phone` is a string or `null`. Environment: `FOYER_TERMS_URL`, `FOYER_PRIVACY_URL`, `FOYER_SUPPORT_EMAIL` (default `support@irlobby.com`), `FOYER_CHURCH_ADMIN_CONTACT_NAME`, `FOYER_CHURCH_ADMIN_CONTACT_EMAIL`, `FOYER_CHURCH_ADMIN_PHONE` (all default empty).

The server also serves `GET /terms` and `/terms/` as HTML, exactly like `/privacy`, from `deploy/oracle/legal/terms.html` (and nginx serves the same file at `https://irlobby.com/terms`). The file in the repo is a marked placeholder until the approved terms replace it.

## Report content

Every report is stored as an `AbuseReport` with `target_type` (`user` | `chat_message` | `direct_message` | `event_photo` | `activity` | `join_request`, default `user`), `target_id` (id of what was reported, or `null` for old reports) and `target_snapshot` (a copy of the content, whitespace collapsed, up to 200 characters, so it can still be reviewed if the content is deleted). `reported_user` is the person responsible (the host for a photo or gathering) and may be `null` on very old data. New reports also email `FOYER_SUPPORT_EMAIL` (best effort; a mail failure never fails the request, and a duplicate sends nothing). Reports show in the Django admin under Moderation > Abuse reports, filterable by status and target type.

All endpoints need auth (401 otherwise). Body for all: `{ "reason"?: string, "description"?: string }`. `reason` is one of `inappropriate`, `spam`, `harassment`, `fake_profile`, `threat`, `other` (default `other`; anything else → 400 `{ "reason": "Unknown reason." }`). `description` is HTML-stripped, up to 500 characters (longer → 400 `{ "description": … }`).

| Endpoint | Who may report | Reported user | `target_id` | Snapshot |
| --- | --- | --- | --- | --- |
| `POST /api/activities/<id>/chat/<message_id>/report/` | host, staff, or going attendee (same access as the gathering chat) | the message's sender | message id | message text |
| `POST /api/activities/<id>/photos/<photo_id>/report/` | anyone who can see the gathering | uploader (`EventPhoto.uploaded_by`), else the host | photo id | the photo's stored file path |
| `POST /api/activities/<id>/report/` | anyone who can see the gathering | the host | activity id | "title: description" |
| `POST /api/activities/<id>/requests/<request_id>/report/` | host, staff or church admin only (like the requests list) | the requester | the request (participant) id | "first name: bio" |

Responses: **201** `{ "id", "status": "pending", "target_type", "target_id" }` for a new report. **200** with the same shape and the existing `id` if this reporter already reported this exact target (nothing new is created or emailed). **400** for reporting yourself (`{ "detail": "You cannot report yourself." }`), an unknown reason, or a long description. **401** anonymous. **403** a chat message report from someone outside the chat, or a request report from anyone but the host/staff. **404** the gathering is hidden from you (same visibility as the detail endpoint), the message/photo/request is not part of that gathering, or the person involved is blocked either way with you (a blocked person's messages are hidden from you, and a blocked requester is hidden from the host).

Existing endpoints now fill the same fields and return `target_type` and `target_id` too: `POST /api/users/<id>/report/` and `POST /api/moderation/report/` record `target_type: "user"`; `POST /api/messages/direct/<conversation_id>/report/` records `direct_message` (with the message id and text snapshot) when `message_id` is sent, otherwise `user`. Those three do not de-duplicate and keep their previous responses plus the two new keys.

New field on photos: `EventPhoto.uploaded_by` (set when the host uploads; not shown in any payload).

## Blocks inside gatherings

People blocked either way (you blocked them, or they blocked you) are hidden from you inside gatherings. No response shape changes; the items are simply left out:

- `GET /api/activities/<id>/chat/` leaves out messages whose sender is blocked either way with the viewer. Other members still see those messages.
- `GET /api/messages/conversations/<id>/messages/` (and the `messages` array nested in `GET /api/messages/conversations/`) leave out the same messages.
- Websockets: both the gathering socket (`/ws/?activityId=`) and the conversation socket (`/ws/chat/<id>/`) no longer deliver `chat_message`, typing, read receipts or presence events whose `userId` is blocked either way with the receiving user. This is checked on every event, so a block made while a socket is open takes effect immediately. (There is no websocket history replay; history comes from the REST calls above.)
- `GET /api/activities/<id>/attendees/` (host view) leaves out the households of users blocked either way with the host. `going_count` is still the true total. The attendee-facing list of other people going already left out blocked users.
- Chat message reports on a blocked sender's message return 404 (see Report content).

## Account deletion

`DELETE /api/users/profile/delete/` (auth required; 401 otherwise) deletes the signed-in account. No body. Returns **204** (empty on the wire) on success. A `500` `{ "error": "Failed to delete profile", ... }` means nothing more could be done; the call is safe to retry. It is a hard delete: there is no grace period and the tokens stop working at once.

Order of work: (1) upcoming gatherings the user hosts are cancelled and attendees told, (2) the user's uploaded photos, invites and gathering chats are handled, (3) the account row is deleted (database cascades), (4) the Sign in with Apple token is revoked at Apple.

**Removed**
- The account and everything on it: name, username, email, phone, bio, birth date, sex, avatar, church, location, preferences (including notification and privacy settings), terms/privacy acceptance record, password and login identities (email, Apple, Google), device push tokens, and refresh tokens.
- Friends, friend requests (sent and received) and blocks (both ways).
- Family members (household dependents).
- Every RSVP, join request, swipe and ticket.
- 1:1 chats, including the other person's messages in them.
- The user's own messages in gathering chats.
- Reviews written by or about the user.
- Every photo the user uploaded to any gathering, as database rows and as files on disk (the host's delete-photo call and any deletion of a photo now remove the file too).
- Every gathering the user hosted, with its RSVPs, chats and photos. Upcoming ones (not cancelled, not started) are cancelled first: each confirmed attendee and pending requester gets the "<title> was cancelled" push with reason "The host deleted their account." and a chat note is posted in the gathering chat. The gathering is then deleted, so it no longer appears anywhere (it does not remain as a cancelled entry). Past and already-cancelled gatherings are deleted without notifications. A failed push never blocks deletion.
- Contact details in invites that other people sent to the user's email address (case-insensitive) or phone number, and in invites the user accepted: `contact_name` and `contact_value` are blanked, `invitee` is cleared. The row itself stays for the inviter. Invites the user sent are deleted.
- Sign in with Apple: the stored refresh token is revoked at `https://appleid.apple.com/auth/revoke` (best effort).

**Kept**
- Gathering chats other people are still in, without the user's messages. A gathering chat is tied to two "anchor" attendees; if the user was one, the chat is moved to the first and last remaining confirmed attendees (or merged into the chat that pair already has). If fewer than two confirmed attendees remain, nobody could open it, so it is deleted.
- Abuse reports the user filed, and reports about the user (for 12 months of moderation; the retention sweep is operational, not an API). `reporter` / `reported_user` are cleared; kept: report id, reason, description, status, created date, admin notes, `target_type`, `target_id`, and the short `target_snapshot` text. No name or email is stored on a report.
- Server logs and backups age out on their normal schedule.

Not touched: payments. Foyer takes none; any leftover Stripe Connect account id on the user row is deleted with the row but no Stripe account is closed.

### Sign in with Apple token (optional)

`POST /api/auth/apple/mobile/` accepts one more optional field, `authorization_code` (or `authorizationCode`): the one-time code from the native Sign in with Apple result. When the server has Apple signing configured it trades the code at `https://appleid.apple.com/auth/token` and stores Apple's refresh token on the Apple login record, only so it can be revoked on deletion. The response is unchanged and never contains it. Anything that goes wrong (no code, Apple down, bad code, not configured) is ignored and sign-in still succeeds. Env (all must be set for this to run): `APPLE_TEAM_ID`, `APPLE_SIGNIN_KEY_ID`, `APPLE_SIGNIN_PRIVATE_KEY` (the `.p8` contents; `\n` allowed for newlines), and the client id is the first entry of `APPLE_OAUTH_AUDIENCES`. With any of them missing, deletion skips the Apple call.

Database changes: `SocialAuthIdentity.apple_refresh_token` (secret text, default ""); `AbuseReport.reporter` is now nullable with `on_delete=SET_NULL`.

# Birthdays (additive)

Rules (Aaron's decisions): only adults can share their own birthday. A child's birthday is **never** shared with anyone but the parent, and is used only for age checks. There is no per-child "show on profile" field.

## Household members: birth fields (owning parent only)

`GET /api/users/household/` (`children` and `members`), and the 201 body of `POST /api/users/household/`, now carry these on every child:

```json
{
  "id": 1, "name": "Kid", "relationship": "child", "sex": "female", "age": 9,
  "birth_month": 3, "birth_year": 2017, "birth_day": null, "birth_precision": "month"
}
```

- `birth_precision`: `"month"` (only month and year stored) or `"day"` (a real full date is stored).
- `birth_day`: day of month, `null` when the precision is `"month"`.
- `date_of_birth` (`YYYY-MM-DD`): present with a real value **only when a full date is stored**. It is never a made-up last day of the month. In the legacy `children` list and the POST body the key is always there, `null` when month-only; in `members` the key is left out when month-only.
- A spouse has `birth_month`, `birth_year`, `birth_day` and `birth_precision` all `null`, and no `date_of_birth`.
- `age` is computed as before. Month-only children are aged from the last day of their birth month, so a child never looks older than they are.
- Only the owning parent receives any of this. Hosts (`/activities/<id>/attendees/`, `/activities/<id>/requests/`), other attendees, profile cards, friend lists and `/api/friends/birthdays/` expose a child's **age band only** ("under 13", "13-17", "adult"), never a birth month, day, year or date. A test asserts this.

`POST /api/users/household/` accepts an optional `birth_day` (1-31) with `birth_month` + `birth_year`, or the existing full `date_of_birth` / `birth_date`. Rules: a real calendar date, not in the future (including a month/year later than this month), and the child must be under 18 (`"Only children under 18 can be added to a household."`). `relationship` stays optional and defaults to `"child"`. Errors are keyed `birth_day`, `birth_month` or `date_of_birth`.

## `PATCH /api/users/household/<id>/`

Owner only: anyone else (or an unknown id) gets 404 `{"detail": "Family member not found."}`. Body, all optional:

- `birth_day`: 1-31 sets the day using the stored month and year (so `date_of_birth` becomes a real date and `birth_precision` becomes `"day"`). `null` clears it back to month-only.
- `date_of_birth` (or `birth_date`): replaces the whole birth date.
- `name`, `sex`: unchanged unless sent.

The same checks run again: real date, not in the future, under 18, and a 13-17 child that matches an existing teen account still gets the `name` error. A spouse has no birth data: `birth_day` / `date_of_birth` → 400. 200 returns the same body as the POST (the child object plus `members`).

## `show_birthday` (adults only)

`GET/PATCH /api/users/profile/` has a new field `show_birthday` (bool, default `false`), readable and writable on your own profile.

- `show_birthday: true` is rejected with 400 `{"show_birthday": ["Birthdays can only be shared by accounts 18 and older."]}` when the account is under 18, or `["Add your birth date before sharing your birthday."]` when no birth date is on file. A profile birth date under 18 is rejected (see Profile and registration), so an adult account cannot be turned into a minor through this field. Legacy under-18 accounts are left unchanged.
- Other people can see only your **month and day, never the year**, and only when all of these hold: `show_birthday` is on; you are 18 or older; the viewer is inside your `profile_visibility` level (`only_me` = nobody, `friends` = accepted friends, `church` = same church or friends, `public` = any logged-in user, same rules as email/phone); and nobody blocked the other.
- Household children in the church Directory use a separate opt-in, `show_household_in_directory` (see "Directory"). `show_birthday` does not list them, and the Directory opt-in does not change this birthday card.
- `GET /api/users/<id>/profile/` adds `"birthday": {"month": 8, "day": 17}` to the full card when those hold, otherwise the key is absent. Feb 29 birthdays show as 2/29.

## `GET /api/friends/birthdays/` (auth)

Your accepted friends whose birthday is today or in the next 7 days, sorted by `days_until` then name:

```json
{ "birthdays": [ { "user_id": 12, "name": "Anna", "month": 10, "day": 5, "days_until": 3 } ] }
```

- Same rules as above for each friend: `show_birthday` on, 18+, your level allowed by their `profile_visibility` (friends with `only_me` are left out), not blocked either way, active account. Your own birthday is not listed. No year, ever.
- `name` is the first name (`"Guest"` if empty). `month`/`day` are the upcoming celebration date, so a Feb 29 birthday shows `2`/`28` in a non-leap year and `2`/`29` in a leap year. The window wraps the year end (Dec 28 sees Jan 3). "Today" is the New York date.
- Empty list: `{"birthdays": []}`. Unauthenticated → 401.

## Daily birthday push

**Off by default (not yet approved).** The push is gated by the env var / Django setting `BIRTHDAY_PUSH_ENABLED` (default `False`). While it is off, the beat entry `friend-birthday-notifications` is not registered and `users.tasks.send_birthday_notifications` is a no-op (returns `{"celebrants": 0, "sent": 0, "disabled": true}`, sends nothing). Set `BIRTHDAY_PUSH_ENABLED=true` and restart `celery_beat` and `celery_worker` to turn it on. The endpoint `GET /api/friends/birthdays/` is not affected by this flag.

When enabled, Celery beat task `users.tasks.send_birthday_notifications` runs daily at 13:00 UTC (9am Eastern in summer, 8am in winter). For each adult with `show_birthday` on whose birthday is today (Feb 29 → Feb 28 in non-leap years) it sends one push to each friend allowed to see it (same rules as the endpoint, so blocked users and `only_me` get nothing), using the existing Expo push setup. A recipient who turned off push notifications (`preferences.notifications.pushNotifications = false`) gets nothing. Payload: `{"type": "friend_birthday", "userId": <id>, "screen": "Profile"}`; the text never contains a year. Requires the existing Celery beat process to be running.

Database change: `users.User.show_birthday` (bool, default false), migration `users/0016_user_show_birthday`. No change to `HouseholdDependent`.

# Beta limits (additive)

## One new gathering per week for members

`POST /api/activities/` (the only gathering-create endpoint) is limited for members to
`FOYER_EVENT_CREATE_LIMIT` (default **1**) new gatherings per rolling
`FOYER_EVENT_CREATE_WINDOW_DAYS` (default **7**) days.

- Counts every gathering the user created in the window, **including cancelled and deleted
  ones**. Each create writes an `EventCreationLog` row (user, activity id, created time) that is
  kept when the gathering is cancelled or deleted; it goes only with the account. Gatherings created in the 30 days
  before the deploy were backfilled from `Activity.created_at`.
- Exempt: church admins (`FOYER_CHURCH_ADMIN_EMAILS`), `is_staff`, `is_superuser`, and
  `FOYER_EVENT_LIMIT_EXEMPT_EMAILS` (default `["app-review@irlobby.com"]`). The exempt list does
  **not** grant church-admin powers.
- Editing (`PATCH`/`PUT /api/activities/<id>/`), cancelling and RSVPs are not limited.
- The check runs before validation, so a limited member gets 429 even for an invalid body.

Blocked create → **429** with a `Retry-After` header (seconds, same value as `retry_after`):

```json
{
  "code": "event_limit_reached",
  "limit": 1,
  "period": "week",
  "retry_after": 482113,
  "next_allowed_at": "2026-10-25T14:22:05.123456+00:00",
  "detail": "You can create 1 event a week. You can create your next one on Sunday, October 25 at 10:22 AM."
}
```

`period` is `"week"` for a 7-day window, otherwise `"<n> days"`. `next_allowed_at` is when the
oldest counted gathering leaves the window. The same time is on the profile as
`next_host_available_at`, so the app can show it before the member fills in the form.

## Photo upload throttle

`POST /api/activities/<id>/photos/`: at most **30 uploads per hour per user**
(`EVENT_PHOTO_UPLOAD_THROTTLE_RATE`, default `30/hour`). Requests rejected as not-the-host (403)
or over the 50-photo cap (400) do not count. Over the limit → **429** with `Retry-After`:

```json
{ "code": "throttled", "detail": "You're uploading photos too quickly. Try again in 1795 seconds.", "retry_after": 1795 }
```

This is the only photo upload endpoint. Profile pictures and the profile photo album are URL
fields on the profile, not uploads, so they are not throttled here.

## 50-photo cap per event (unchanged status, new fields)

Still **400** with the same `detail`; `code` and `limit` were added:

```json
{ "detail": "An event can have at most 50 photos.", "code": "event_photo_limit_reached", "limit": 50 }
```

There is no lifetime per-user photo cap.

## Error shape

Every limit error has `code` and `detail`. Every 429 also has `retry_after` (integer seconds,
at least 1) and a matching `Retry-After` header.

## Photos are removed with their gathering

Deleting a gathering (`DELETE /api/activities/<id>/`, or account deletion, which deletes
every gathering the user hosted) deletes its photo rows, and a `post_delete` signal removes
each image file from storage once the transaction commits. A file that is already missing is
skipped. Photos are stored as a single compressed JPEG; there are no thumbnail or cover files,
and `Activity.images` holds URL references, not stored files. Cancelling a gathering keeps its
photos.

`python manage.py find_orphan_photos` lists files under `media/event_photos/` with no
`EventPhoto` row. It is a dry run unless `--delete` is passed.

# Connections (additive)

Profile → Connections. One call returns both sections. There was no gathering-connections
route before this. `GET /api/matches/` is unchanged and is still the legacy match list
(notifications and reviews). It is not this sheet. Nothing here opens a new way to message,
and Pass / I'm praying / Stop praying keep their current paths and bodies. Stop praying
removes a praying row only because that pray-er link is no longer active.

`GET /api/users/connections/` (auth). 401 when anonymous. 200:

```json
{
  "gathering": [
    {
      "user_id": 12,
      "first_name": "Maria",
      "last_initial": "G",
      "display_name": "Maria G.",
      "avatar_url": "https://…",
      "context_title": "Saturday potluck",
      "context_kind": "gathering",
      "context_id": 44,
      "context_date": "2026-10-17"
    }
  ],
  "praying": [
    {
      "user_id": 9,
      "first_name": "Sarah",
      "last_initial": "L",
      "display_name": "Sarah L.",
      "avatar_url": "https://…",
      "context_title": "Dad's surgery",
      "context_kind": "prayer",
      "context_id": 3
    }
  ]
}
```

No pagination. Empty sections are `[]` (both keys are always present). No email, phone,
username, last name, bio, or household member.

**Gathering with.** Another account who shares a confirmed RSVP with you. Confirmed means
`status` is `confirmed` and someone in that RSVP is actually going (`include_self`, or at
least one household member). Pending and declined do not count. You are not listed. The
host is listed only when they have their own confirmed RSVP. The gathering is not
cancelled, and it has not finished more than 14 days ago. Finished means `end_time`, or
`time` when there is no end, so an upcoming gathering and one still in progress both
count. `context_id` is the gathering id. `context_date` is the start date in
America/New_York (`YYYY-MM-DD`). `context_title` is the gathering title.

A household member who has no account is never a row (including every child under 18).
The account holder is the row when the rules below allow it.

The other person is included only when you may open their full profile, the same rule as
`visible: true` on `GET /api/users/<id>/profile/` (`can_view_profile`). `only_me` is
nobody else. `friends` is accepted friends. `church` is the same church or accepted
friends. `public` is any logged-in adult. An under-18 account is included only for an
accepted friend, whatever their setting says. A limited profile card (`visible: false`)
is not enough for a gathering row, because this row opens the member profile. Inactive
accounts are left out.

**Praying for.** One row per prayer request you are actively praying for (an I'm-praying
row with status `praying`). The person is the prayer's author. Your own requests are not
listed. Pass does not add a row. Stop praying (`POST /api/prayers/<id>/stop/`) keeps the
participant row and sets it to `stopped`, and this list then omits it. `context_id` is
the prayer id. `context_title` is the prayer title (the client adds the "Praying for:"
prefix). There is no `context_date`. Other people who are also praying are not rows.

`user_id` is the author's id when you may open their full profile (same rule as gathering).
When you may not, `user_id` is `null` and `avatar_url` is `""`, and the row still opens
the prayer: you are praying, so the prayer detail stays available, including after you
leave the circle. `first_name`, `last_initial`, and `display_name` still come from the
author, the same name the prayer detail already shows. `display_name` is the first name
plus last initial (`Maria G.`), or the first name, or `Guest`.

**Blocks.** Anyone blocked either way (you blocked them, or they blocked you) is omitted
from both lists.

Newest prayer first (`created_at`, then id). Gathering rows are upcoming and in-progress
first (soonest start, then name), then gatherings that already finished (most recently
finished, then name).

# Voting ballots

Voting is its own tab (Discover · Gatherings · Prayer · Voting · Profile). This API is the
ballot list, create, cast, and close. There is no mobile chrome here and no public link:
every route requires auth, and nothing in the payload is a share URL or token.

A ballot is never anonymous. The author is the signed-in account. Blocks do not hide
ballots. Deleting a circle does not delete ballots that pointed at it.

Audience matches prayer circles. `whole_church` false means the chosen circles. `whole_church`
true means voting members of that church (circles on the same ballot are still returned).
Circle admin is a circle membership with `is_admin`. The person who created the circle
starts as that admin (Circles policy A). There is no separate ballot-admin role. A church
admin has those powers for every circle in their own church, and is the only account that
can set `whole_church`.

Who may use it:

- Seeing, creating, and casting require a voting member. Household children are not
  accounts and cannot be attached to a cast. One account, one cast.
- Until `voting_member_attested_at` exists on User (PR #75), a voting member is an account
  whose age is 18 or older in America/New_York. A missing birth date is not a voting
  member. The 403 detail in that case is `Voting is for adults 18 and older.`
- When `voting_member_attested_at` is on the model, that column replaces the age check.
  A non-null timestamp is a voting member (age is not checked again). A null timestamp is
  not, and the 403 detail is `Voting is for voting members.` The code is always
  `not_voting_member`.
- A circle member who is a voting member sees ballots for circles they are in, and may
  cast one vote while the ballot is open. They cannot change it.
- A circle admin may create for circles they admin, close those ballots early, and see
  results for them (including before close).
- A church admin may create whole-church ballots, create for any circle in their church,
  close any ballot in their church, and see results. Being a church admin does not cast a
  vote on a circle ballot unless they are also in that circle (or the ballot is whole-church
  and their `church_id` matches).
- Not in the circle, in another church, or not a voting member: the list is empty and
  detail, vote, and close are 404. They never see the ballot. This follows the caller's
  current `church_id`: a circle membership, admin role, or authorship left over from a
  previous church does not count.

A ballot is open when `closed_at` is null and `closes_at` is still in the future. Otherwise
it is closed. `closed_at` is set only when someone closes it early. Reaching `closes_at`
closes it with `closed_at` left null.

Results: `vote_count` on each choice and `total_votes` are integers when `results_visible`
is true, and `null` when it is false. `null` is not zero. Voters see counts while the
ballot is open only when `results_mode` is `live`. `after_close` (the default) shows voters
the counts once the ballot is closed. Circle admins of a targeted circle, and a church
admin of that church, always see counts. The API never lists who voted. `my_choice_id` is
only the caller's own choice.

No pagination.

## `GET /api/votes/ballots/` (auth)

200:

```json
{
  "open": [],
  "closed": []
}
```

Both keys are always present. Newest first inside each section (`created_at`, then id).
A non-voting member, or an account with nothing they can see, gets two empty arrays (200,
not 403).

## `POST /api/votes/ballots/` (auth, voting member)

```json
{
  "title": "Approve the 2027 budget",
  "description": "Optional.",
  "choices": ["Yes", "No"],
  "whole_church": false,
  "circle_ids": [3],
  "closes_at": "2026-11-20T21:00:00Z",
  "results_mode": "after_close"
}
```

201 returns one ballot (shape below). Creating is limited to 10 per hour per account
(`ballot_create`). Listing is not counted. 429 uses the usual limit error shape.

| Field | Rule |
|---|---|
| `title` | Required. Tags stripped. 1–140 characters. |
| `description` | Optional. Tags stripped. Up to 2000 characters. Omitted stores `""`. |
| `choices` | Optional. Omitted or `null` stores `Yes` then `No`. Otherwise 2–6 labels, each 1–80 characters after tags and extra spaces are removed. Duplicates ignoring case are rejected. Order is kept. |
| `whole_church` | Optional, default false. Church admin only. |
| `circle_ids` | Circles you admin. A church admin may pick any circle in their church. Duplicates are ignored. When this is omitted or empty and `whole_church` is false, the server uses the first circle you admin (name, then id). It never defaults to whole church. |
| `closes_at` | Required. ISO-8601. Must be in the future. |
| `results_mode` | `after_close` (default) or `live`. |

Not a voting member: **403**

```json
{ "detail": "Voting is for adults 18 and older.", "code": "not_voting_member" }
```

Create validation errors are lists, same as the rest of this API. No church:

```json
{ "church": ["Join a church before creating a ballot."] }
```

A circle admin who sets `whole_church`: **400** `whole_church` — `Only a church admin can open a ballot to the whole church.`
A member who names a circle they do not admin: **400** `circle_ids` — `Choose circles you admin.`
A member who sends no circle: **400** `circle_ids` — `Only a circle admin can create a ballot.`
A church admin who sends neither a circle nor whole church: **400** `circle_ids` — `Choose at least one circle, or turn on whole church.`

## `GET /api/votes/ballots/<id>/` (auth)

200 is one ballot. 404 when it is missing or the caller cannot see it (same body as other
404s: `{ "detail": "Not found." }`).

```json
{
  "id": 1,
  "title": "Approve the 2027 budget",
  "description": "",
  "whole_church": false,
  "circles": [{ "id": 3, "name": "Young Adults" }],
  "church_id": 1,
  "author": { "id": 2, "first_name": "Sarah", "last_initial": "L", "display_name": "Sarah L." },
  "closes_at": "2026-11-20T21:00:00Z",
  "closed_at": null,
  "is_open": true,
  "results_mode": "after_close",
  "results_visible": false,
  "has_voted": false,
  "my_choice_id": null,
  "can_vote": true,
  "can_close": false,
  "visibility_summary": "Young Adults",
  "choices": [
    { "id": 10, "label": "Yes", "position": 0, "vote_count": null },
    { "id": 11, "label": "No", "position": 1, "vote_count": null }
  ],
  "total_votes": null,
  "created_at": "2026-10-29T14:00:00Z"
}
```

`author` is `null` if that account was deleted. Circles are sorted by name.
`visibility_summary` is `Whole church` when `whole_church` is true, otherwise the circle
names joined with commas. `can_vote` is true only when the ballot is open, the caller is
in the audience, and they have not voted. `can_close` is true only when they may manage it
and it is still open. There is no update and no delete.

## `POST /api/votes/ballots/<id>/vote/` (auth)

```json
{ "choice_id": 10 }
```

201 returns the ballot. The cast is the signed-in account. Extra keys (including any
household member id) are ignored. A second cast is **400**:

```json
{ "detail": "You already voted on this ballot.", "code": "already_voted" }
```

Closed (early or because `closes_at` passed): **400** `{ "detail": "This ballot is closed.", "code": "ballot_closed" }`.

Choice from another ballot, or an unknown id: **400** `{ "choice_id": "Choose one of this ballot's choices." }`.

Visible but not in the audience (a church admin outside the circle): **403**

```json
{ "detail": "You are not in the group that votes on this ballot.", "code": "not_eligible" }
```

Not visible: **404**.

## `POST /api/votes/ballots/<id>/close/` (auth)

Empty body. Circle admin of any targeted circle, or a church admin of that church. 200
returns the ballot. Closing early sets `closed_at`. Calling it again is 200 and does not
change `closed_at`. A ballot that has already reached `closes_at` stays closed with
`closed_at` null. A voting member who can see it but cannot manage it: **403**

```json
{ "detail": "Only a circle admin can close this ballot.", "code": "not_ballot_admin" }
```

Not visible: **404**.
