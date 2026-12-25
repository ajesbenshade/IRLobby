# The Foyer (`ajesbenshade/IRLobby`) — Quick Guide for Claude

## What this repo is
**The Foyer** (legacy repo/bundle name `IRLobby` / `com.irlobby.app`): a church community & gatherings app sharing one Django API (`https://api.irlobby.com`).
- **Web (`apps/web`, `irlobby.com`)**: Members-only section for Franconia Mennonite Church (keeps Voting and church governance).
- **Native (`apps/mobile`, iOS & Android)**: Multi-church networking app across churches.
- **Shared (`packages/shared`)**: Shared copy and types used by both clients (split web vs. native copy here instead of forking the repo).
- **Backend (`irlobby_backend`)**: Django / DRF / PostGIS / Redis / Celery on Hetzner (`5.75.156.23`). API contract: `irlobby_backend/docs/FOYER_API_CONTRACT.md`.
- Ignore legacy `irlobby_mobile/` — the active Expo app is `apps/mobile`.

## Commands (run locally — GitHub Actions is blocked on a spending limit)
- Mobile (`apps/mobile`, Expo SDK 54 / RN 0.81 / TS):
  - `npm --prefix apps/mobile run typecheck`
  - `npm --prefix apps/mobile test`
  - EAS builds (project `9a2fdb59-af3e-4f3f-b6f1-e86d58bdf4fe`): `npm --prefix apps/mobile run build:ios` or `build:android`
- Web (`apps/web`, Vite / React 18 / TS):
  - `npm --prefix apps/web run build`
  - `npm --prefix apps/web run lint`
  - `npm --prefix apps/web test`
- Backend (`irlobby_backend`):
  - `pytest --no-cov`

## Rules & guardrails
- **Accounts are 18+.** Children under 18 are added under a parent's My family.
- **`FOYER_MODE` is on:** no live paywalls, no Stripe platform fees, no ticket wallet/scanner flows.
- **Directory is church-scoped** (`GET /api/directory/` returns the viewer's church only, never global).
- **Do not** submit to App Store/Play production, spend money, touch DNS, or force-recreate nginx without explicit sign-off.
- **Leave old open PRs alone** (`#8`, `#9`, `#25`, `#26`, `#47`, `#55` are stale/held).

## Current app priorities
1. Fix the profile-pic upload bug and flaky Google sign-in.
2. Next native build after Android Internal testing (v1.0.0 build 25 is built): hide the Voting tab on native, swap the signup checkbox from voting-member attestation to congregation membership, hide calendar subscribe where a church has no feed, then deep links / App Links and Friends.

## Product, UX & Copy Rules (The Foyer)

### Two Surfaces, One Shared API
- **Web (`irlobby.com/app`):** Members-only church portal (keeps Voting tab and Franconia governance/Directory). *Held for Aaron:* restoring Franconia branding/copy on web and adding an admin-approve web membership gate.
- **Native (`com.irlobby.app`):** Multi-church networking across churches with church-scoped private data (never a global member dump). Current `main` ships as-is for the first Android beta; the **next** native build hides the Voting tab/routes, replaces voting-member attestation with `I belong to this congregation.`, and hides calendar subscribe for churches without a feed.

### Navigation Shell
- Current `main`: **Discover · Gatherings · Prayer** (web) / **Prayers** (native) · **Voting · Profile** (Directory lives under Profile).
- Next native build: **Discover · Gatherings · Prayers · Profile**.

### Hard UX & Privacy Rules
- **18+ accounts only:** DOB gate on signup/OAuth; under-18 children are added under a parent's My Family, never top-level accounts or Directory rows.
- **Directory:** Scoped to `viewer.church_id` only; friendship never widens it. List rows omit email, phone, mailing address, bio, and birth year. Opted-in children show first name + birth month/day only to 18+ members of the same church.
- **Circles:** Church-scoped only (no cross-church circles), admin-approved join requests, 3-admin cap.
- **Voting:** Never default audience to whole church; `after_close` results by default; one vote (no changes); keep `null` counts hidden (do not render as `0`) until results are visible.
- **Copy & States:** Use final, real copy (no placeholder text, no dating/Tinder wording) and cover all states (loading, empty, error, disabled).
- **Monetization:** Do not ship live paywalls, IAP purchase flows, or Stripe checkout without explicit sign-off.

## Release, Store & Domains

### Identifiers & Accounts
- Bundle / package ID: `com.irlobby.app`
- Apple: Team `8VQAKSWRBS`, App Store Connect app `6759202702` (still named "The Foyer – Franconia" in ASC; rename held for App Review)
- Google Play: Personal developer account `5973109598547228513` (`ajesbenshade@gmail.com`)
- Domains: `irlobby.com` on Namecheap; A records for apex, `www`, and `api` point to `5.75.156.23`

### Current Store & Cert State
- **iOS TestFlight:** Public Friends link `https://testflight.apple.com/join/FYwRjQVx` (build 94). App Store submission is held.
- **Android Beta:** Internal testing first — first `.aab` (`1.0.0`, `versionCode 25`) requires a manual upload in Play Console once account checks unlock Create app; later uploads can use EAS Submit. App Links (`/.well-known/assetlinks.json`) and Play app-signing SHA-1 for OAuth/FCM follow that first upload.
- **TLS Certs:** Apex/`www` on Namecheap PositiveSSL (ID `36634648`, expires Apr 21, 2027); `api.irlobby.com` on Let's Encrypt (expires Mar 23, 2027).
- **Legal Mismatch (Held):** Live `/terms` and `/privacy` still say 13+ while app accounts are 18+; 18+ legal updates and ASC age-rating changes are held for Aaron's sign-off.

### Guardrails
- Do **not** submit to App Store Review or Google Play production, change DNS / cut over to `nasa`, publish legal updates, or spend money without explicit approval from Aaron and Chief of Staff.
