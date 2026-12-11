# tenant-onboarding-portal

> **Copyright (c) 2026 ReLU Technologies Private Limited - Confidential**

A public form where a prospective enterprise tenant submits its organisation and contact details, and a review page where ReLU
ops decide. Approval records the decision, tells ops and the applicant, and (v2, when `ENGINE_API_URL` is set) creates the tenant in the real engine.

**Status: built (FastAPI backend + React frontend), tests green, not deployed.** SMTP, Keycloak, the CAPTCHA provider and the real engine are untested against real services. **Start with [HANDOVER.md](HANDOVER.md).** The design, the open questions and the review notes are in [tenant_onboarding_portal.md](tenant_onboarding_portal.md).

## What is in this folder

| File | What it is |
|---|---|
| `tenant_onboarding_portal.md` | The plan (owner: Vaishnavi) with review notes from Lakshmi in section 12 |
| `HANDOVER.md` | What is built, what is verified and what is not, who must decide what, how to run and deploy |
| `.env.example` | Every setting, with placeholders only (`deploy/.env.deploy.example` is the production subset) |
| `backend/`, `frontend/` | The API and the pages. `backend/tests/` has the tests; `backend/scripts/smtp_check.py` sends one real test mail |
| `deploy/` | Dockerfiles, the compose file and `build.sh` that make the folder `rcloud app deploy` takes |
| `keycloak/` | The Keycloak client definitions for the operator sign-in (not applied to any realm) |
| `data/` | The JSON store when `DATABASE_URL` is empty (git-ignored; in production a volume, see Deploying) |


## Layout and running locally

```
backend/    FastAPI API (app/, tests/, requirements.txt). Run from backend/ using the shared ../.env values.
frontend/   React + Vite + Tailwind SPA using the vendored relucloud-theme (frontend/vendor/relucloud-theme)
```

Backend (about 630 tests; see Testing):

```bash
cd backend && pip install -r requirements.txt
# credentials are required: put them in an env file kept OUTSIDE the repository and load it first
set -a; . ~/pgdev/portal.env; set +a
DATA_DIR=../data uvicorn app.main:_factory --factory --reload   # http://localhost:8000
python3 -m pytest -q
```

Frontend (Node 18+; `npm run build` passes, the dev server serves every page; not yet looked at in a browser by the author):

```bash
cd frontend && npm install && npm run dev    # http://localhost:5173, proxies /api to :8000
```

With no SMTP settings the backend logs the ops email (including the review links) instead of sending it. Admin pages sit behind a simple built-in login at `/admin/login`. **There are no default credentials** (task B9): the app refuses to start unless `ADMIN_PASSWORD`, `SESSION_SECRET` and `ACTION_TOKEN_SECRET` are set (see below).

## Database and rcloud-engine (local development)

A local Postgres 17 runs on `127.0.0.1:5433` (installed in `~/pgdev`, no root needed; `~/pgdev/start.sh` / `stop.sh`) with two
databases, connectable from DBeaver: `tenant_onboarding` (this portal) and `agent_launchpad` (rcloud-engine). Credentials are in
`~/pgdev/README.txt`.

- **Portal -> Postgres:** set `DATABASE_URL`, apply `backend/db/schema.sql` to a new database, and copy existing requests with
  `python backend/db/import_json.py`. A database created before task B1 is upgraded with `python backend/db/migrate_b1_request_ref.py`
  (safe to run twice). With `DATABASE_URL` empty the portal keeps using `data/tenants.json`.
- **Identifiers (task B1):** a request has a **request reference** (`REQ-0001`, set on submit, never sent to the engine) and a **tenant id**
  (a slug like `acme`) that ops type on the review page. The portal never generates a tenant id. It follows the engine's rule
  (2-30 characters, lowercase letters, digits and `-`, starting with a letter, no trailing or double `-`), refuses the engine's reserved
  ids and the SDK's reserved labels (`vault`, `mail`, `api`, `login`, ...), must be unique among requests, and is locked once approved.
  Requests that existed before keep their old `relu-ten-...` id as their tenant id.
- **Database quota (task B2):** the profile has a database quota in whole GB (the engine's `db_gb`). It defaults to 10, the engine's own default;
  no platform doc ties a size to a plan. It must be a whole number from 1 to 1000 (the 1000 is the portal's own limit against a mistyped extra
  zero; the engine only requires 1 or more, and ops can raise a quota later with its `PATCH /tenants/{id}/quota`). Requests approved before
  quotas existed show "not set" and send no `db_gb`, so the engine applies its default.
- **Optional official domain and the trust line (task B3):** the applicant's official domain may be left blank; the work email may be a free-mail
  address. When a domain is given it must be a real bare domain (letters, digits and `-`, ending in a TLD), stored lower-case. The review page and
  the email-link page show a **trust line** for ops: *Company email* (the email is on the official domain or a subdomain), *Domain mismatch* (it is
  on another one; warns, never blocks), *Free-mail address*, or *No domain given*. The last three mean ops should check the company another way
  before approving (for example by phone). The free-mail list (`backend/app/trust.py`) is short on purpose: a provider missing from it shows as
  *No domain given*, never as *Company email*. The applicant is never told how their request was rated.
- **Reject note and the "shareable" flag (task B4):** ops can write a note on any decision; it is kept for ops. On a **rejection** they can also tick
  *Share this note with the applicant*. Unticked is the default, so a note stays private unless someone chooses otherwise. The flag is stored only
  on a rejection that has a note (an approval or an empty note always stores `false`), is locked with the decision, and must be a real boolean.
  Notes are trimmed, a blank note counts as none, and control characters are refused so a note cannot inject anything into an email.
  `backend/app/applicant_view.py` is the one place that decides what an applicant may see: it returns the note only for a rejection whose note
  was marked shareable. **Nothing in the portal emails an applicant yet (task B5)**; B5 must build its messages from that function and from no
  other field of the request, which is how a private note is kept out.
- **Keycloak sign-in (task C):** with `KEYCLOAK_URL`, `KEYCLOAK_REALM` and `KEYCLOAK_CLIENT_ID` set, admins sign in through Keycloak (authorization code
  flow with PKCE; the browser holds only a short-lived access token in `sessionStorage`) and the built-in login is **off**: `/api/admin/login` does not
  exist and a built-in session token is refused. The API checks every token itself: **signature** (RS256 only, against the realm's published keys,
  fetched from the configured address and never from the token), **issuer** (exactly the configured realm, so another realm's token is refused),
  **audience** (must contain the portal, so a token issued for another application is refused), **expiry**, the **client** it was issued to, and a
  **role** from `ADMIN_ROLES` (`platform-admins` or `platform-ops`, from groups, realm roles or this client's own roles): valid token without the role
  is 403, no token or a bad one is 401. Each decision records the operator's own name in `decided_by` and `set_by`. **Production refuses to start
  without Keycloak** (the shared-password login is for development only). The client the portal needs does not exist yet: `keycloak/README.md`
  has the definitions and the admin's steps (task C1). **Nothing has been run against the real realm.**
- **No default credentials (task B9):** earlier the portal fell back to `admin` / `admin123` and to two built-in signing secrets whenever the
  settings were empty (and not in production). Anyone who has read this repository knew them: the admin password, and, worse, the **session secret**
  (with it a person can write their own admin session and never needs the password) and the **action-token secret** (with it they can forge an
  approve or reject link). All three defaults are gone and the app **refuses to start in every environment** unless `ADMIN_PASSWORD` (12+
  characters), `SESSION_SECRET` and `ACTION_TOKEN_SECRET` (32+ characters each) are set to strong, different values. Known defaults and common
  passwords, placeholders like `change-me` or `example`, values with too few different characters, a short block repeated, a password containing
  the username, and reusing one value for two purposes are all refused. Every problem is listed at once and **no message ever prints a value**.
  Generate each with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. Keep them in an env file outside the repository (mode 600).
  **Existing deployments need these three set before they will start.** Tests use `backend/tests/creds.py`, which is test-only.
- **Ops email after an approval, and the log (task B7):** when a request is approved, ops (`OPS_EMAIL`) get one email with everything needed to create
  the tenant by hand: the **tenant id**, the request reference, the company, official domain and data residency, the first admin's name, email,
  role and phone (and whether the applicant has confirmed that address), the plan, sign-in method and database quota, and who approved it. It lists
  the steps (create the tenant, create the first admin and set the quota, then tell the applicant) and says plainly what the portal did and did
  **not** do: with no engine connected it says *nothing has been created*; with the local development engine it says the tenant was created *there*
  and that this is not the production platform. It never includes ops' private decision note, a password, a secret, or a link that acts on
  anything. One email per approval (a repeated click or an engine re-send sends none), and **a failure to send never undoes the approval**: it is
  logged with the reference only. **The log line changed:** the provisioning hook used to log the whole request, including the applicant's name,
  email, phone and ops' private note. It now logs only the reference, tenant id, plan, sign-in method, quota and whether the email was confirmed,
  as the plan requires (12.7: *logs carry the request reference only*). `backend/app/approved_details.py` builds both from the same request.
  **Not done:** naming *who* creates tenants by hand and *who* is alerted when the hook fails (tasks A3 and A4 are decisions for you); until they
  are answered the email goes to whoever reads `OPS_EMAIL`.
- **Confirm-email link (task B6):** message 1 carries a link to `/onboard/confirm`. Opening it only **reads** (a GET changes nothing), because mail
  scanners and link previewers open links; the address is verified only when the person presses the button on that page, which sends a **POST**.
  Confirming proves they can read that inbox and nothing more: it approves nothing, and ops are never blocked by it (the review panel shows
  *Email confirmed: yes/not yet*; the applicant is never told). Pressing again is harmless and keeps the first time. The link is signed with a key
  derived from the action secret for this one purpose, so an approve/reject link can't be used as a confirm link or the reverse; it carries only a
  fingerprint of the address (so it never verifies a different address) and expires after `CONFIRM_TOKEN_TTL_HOURS` (default 72). The link is
  rate limited and the answers are `no-store`. **Not built:** deleting requests that are never confirmed after a short period (plan Q7; the
  retention periods are for the owner to set, task A9).
- **Applicant emails (task B5):** three messages go to the applicant's work email (plan 12.6): *received* (on submit, with the request reference),
  *approved* (the reference and the tenant id; no password, no link) and *rejected* (ops' note only if shareable). They are built in
  `backend/app/applicant_mail.py` **only** from `applicant_view()`. A message is sent after the request or decision is stored, exactly once (a
  repeated click or replayed link gets a 409 and sends nothing), and **a mail failure never undoes a request or a decision**: it is logged with the
  reference only. `APPLICANT_MAIL=false` switches applicant mail off. Mail goes over **verified TLS** (the certificate must be valid for
  `SMTP_HOST`; STARTTLS that is not offered is an error, never a silent fallback to clear text; `SMTP_TLS=none` exists for local test servers and is
  refused in production). One-line fields (company name, contact name, role) refuse line breaks and control characters, so nothing an applicant
  types can inject a header. **Not built here:** message 3 "tenant is ready" (v2), and the ops
  notification of an approval (done in task B7, below). Not verified: a real send to an outside address and deliverability (SPF, DKIM) from a real mailbox (E5, F5).
- **Approval -> engine:** when an admin approves a request the portal calls the local engine's `POST /internal/local-tenants`
  (`ENGINE_URL`, `ENGINE_SERVICE_SECRET`). The engine creates the tenant, a login for the contact's email, and the grants in
  `ENGINE_PERMISSIONS`, and returns a one-time password. The portal shows that password to the admin once and never stores it.
  The tenant signs in at the engine's `/local-login` page and must choose a new password. A failed hand-off never undoes the
  approval; the admin page can send it again or issue a new password.
- **Engine side** (`rcloud-engine`, branch `local-login-dev`): off by default (`LOCAL_LOGIN_ENABLED`). It is a laptop-only
  stand-in for Keycloak, and its tokens are accepted by no other engine route.

## Creating the tenant in the real engine (task D)

Set `ENGINE_API_URL` (see `.env.example`) and pressing **Approve** does the rest:

1. The portal calls the engine's `POST /tenants` with exactly `{id, name, admin_email, db_gb}` (nothing else about the applicant; `db_gb` is the database
   size the operator chose). It uses **the operator's own sign-in** (the Keycloak token the portal already checks, forwarded for that one call, held in
   memory only, never stored or logged). There is no engine token setting.
2. The engine answers only when the tenant is fully made (it can take minutes), so the Approve request **waits** (page: "Creating the tenant, this can take a
   few minutes"; `ENGINE_CREATE_TIMEOUT_SECONDS`, and `proxy_read_timeout` in `deploy/nginx.conf`, 2100 s by default). There is no polling. When the engine
   answers "created" with every job in its list `done`, the request becomes **READY** (once, never back) and the applicant gets one plain "your account is
   ready" email. The portal does not know the job names: it reads the list the engine returns. A `failed` job is named to the operator.
3. If it fails, the request **stays APPROVED** and the operator sees the reason (scrubbed). Pressing Approve again is safe: the engine resumes a half-made
   tenant (`POST /api/admin/requests/{ref}/provision`). Closing the tab ends the wait but the engine still finishes; Approve again then picks it up.
4. A sign-in lasts about 5 minutes. If it ran out before the engine was called, the engine answers 401, nothing is created, and the page says
   "Please sign in again and press Approve." The page renews the sign-in quietly just before a request when Keycloak gave this tab a refresh token (not verified
   against a real Keycloak yet); if not, the operator signs in again.
5. **The portal never keeps the engine's one-time admin password.** The `admin` block in the engine's answer is ignored (not saved, shown, logged or mailed);
   the engine mails it to the new admin. If something fails after the admin was made, the operator is told the admin's password must be reset.
   Anything credential-shaped in other engine text is removed (`engine_client.scrub`).
6. When an operator opens an approved request the page reads `GET /tenants/{id}` (`/api/admin/requests/{ref}/engine-progress`) with that operator's sign-in and
   shows the engine's own view of the jobs. That is the only read; nothing polls. If the engine says every job is done for a request still APPROVED (a create
   whose answer was lost), it becomes READY, once.

`.env.example` and `deploy/.env.deploy.example` point `ENGINE_API_URL` at the real engine, `https://rcl.p.relucloud.in` (https only). Set it empty to turn the call off.

## Deploying (task F)

The portal deploys as ONE rcloud app, the same shape as the hub's `web-p`: a **gateway** (nginx: the built frontend, and `/api/` passed on) and the **API**, in
`deploy/docker-compose.yml`. Only the gateway is exposed.

```bash
deploy/build.sh /abs/path/out            # tracked files only; no .env, tests, data, keycloak definitions
cp <your env file> /abs/path/out/.env && chmod 600 /abs/path/out/.env       # names in deploy/.env.deploy.example
rcloud --tenant <tenant> app deploy --zip /abs/path/out --name onboarding
```

- **Secrets (F4):** `ACTION_TOKEN_SECRET`, `SESSION_SECRET`, `SMTP_PASSWORD`, and `DATABASE_URL` if used. No Keycloak client
  secret: the portal's client is public (PKCE). Each service gets only the names it reads. The API refuses to start in production without Keycloak settings
  and strong secrets. The engine guide says a sealed `.env` upload for `app deploy` is not wired for apps in every version: check the engine you deploy to.
- **Where the data lives (F3):** with no `DATABASE_URL`, the JSON store is in the named volume `portal-data` at `/data`. Tested: recreating both
  containers with a rebuild kept the stored request. NOT checked: whether the engine's own redeploy keeps that volume (rcloud-engine#65; I could not read
  that issue). Until you know, set `DATABASE_URL` to a Postgres that is not part of the app, or test a real redeploy with a throwaway request first.
- **Rate limiting and the caller's address:** the gateway trusts `192.168.10.1` and `172.19.0.0/16` (copied from the hub's gateway) and writes ONE
  `X-Forwarded-For`. In a container test, trusting a range that contained the caller let a forged header dodge the limit; with the range not trusted
  the limit held. Check the ranges against the network the engine really gives this app, and re-test with forged headers after the first deploy.
- **Sender (F5, not code):** the sender mailbox, SPF and DKIM for `MAIL_FROM` are DNS and mail-server work. Then run `scripts/smtp_check.py` (task E5).
- **Not done:** the real `rcloud app deploy` (no tenant or engine access from here), the Keycloak client (C1), `APP_BASE_URL` for the real host.

## Before going public (task G)

- **CAPTCHA (G1):** Turnstile (default) or hCaptcha. The form shows the challenge on the review step; the portal checks the answer with the provider before it
  stores or mails anything. Production **refuses to start** without `CAPTCHA_SITE_KEY` and `CAPTCHA_SECRET` (or an explicit `CAPTCHA_REQUIRED=false`). If the provider
  cannot be reached, submissions are refused, not let through. The secret is never sent to the browser or logged; the token is never stored. Not verified here:
  the real provider (tests use a mock); create a site in your Turnstile or hCaptcha account for the real host and run one real submission.
- **Embedding (G2):** `EMBED_ORIGINS` lists the other sites that may post the form from a browser (exact https origins, no wildcard). On the public routes only,
  a browser request from any other site is refused (403) and a listed site gets a preflight answer naming only itself. Admin routes are never opened to them.
  **Still to test on the real deployment:** the engine's default route (its shared `secure-headers` middleware is said to break CORS preflights): from a page on a listed
  origin, post the form and check the preflight reaches the portal. The web component (one script tag) is not built.
- **Limits (G3):** the body cap is 16 KB (the gateway refuses over 32 KB before the API sees it); 5 requests a minute per caller address (`RATE_LIMIT_PER_MINUTE`);
  and, new, 3 requests an hour per applicant email address (`PER_ADDRESS_PER_HOUR`) so the form cannot be used to send mail to someone else's address. The limiters are
  in memory, per API process: with more than one replica each has its own count. Behind the gateway the caller address is the one the gateway writes (see Deploying).

## Where it lives and why

This folder is a separate, public app inside `agents-serving`. It is built to be lifted out into its own repo (or into
`rcloud-web`) later, so it must not import anything from the rest of `agents-serving`, and it keeps its own `Dockerfile`,
lockfile, tests and README. See tenant_onboarding_portal.md 12.5.

## Not decided yet

See HANDOVER.md, "Decisions that are not mine to make". In short: the store (A2: encrypted JSON or Managed DB), who is alerted and who creates tenants by hand (A3, A4), the Keycloak realm and
who creates the client (A5, Q14), retention periods and a legal check (A9),
and the public host name and its route (a production change that needs the platform owner's approval).

## Testing (task E)

- `cd backend && pytest` runs everything; set `TEST_DATABASE_URL` (a superuser URL) to include the real-Postgres tests, and install `aiosmtpd` for the TLS tests.
- `tests/test_token_security.py`: expiry, tampering (alg none, other algorithms, missing claims), replay and concurrent double decisions on the emailed links.
- `python scripts/smtp_check.py you@outside.example` sends one real test message with your SMTP_* settings (task E5, run by a person with real credentials).
