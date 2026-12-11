# Plan: Enterprise Tenant Onboarding Portal (v1)

Status: DRAFT for approval. Owner: Vaishnavi. v1 and the v2 engine call are built on branch `sujai-v1` (see HANDOVER.md for what is built, what is
verified and what is not).

**How to read this document.** Section 12 overrides sections 1 to 11 wherever they differ. Sections 1 to 11 were brought into line with it (task H1), so
they no longer contradict it, but they keep the original reasoning. The stack that was built is FastAPI (backend) and React with Vite (frontend), not the
Next.js layout drawn in section 4; the layering rules in section 4 hold unchanged.

## 1. Goal

A web portal where a prospective enterprise tenant submits only its organization and
contact details (Step 1). The ReLU ops team gets an email with Review links, and
decides the workload/deployment profile (Step 2) and security/access profile (Step 3)
themselves while reviewing. Approval fires a provisioning hook that is a logging stub
in v1 and becomes the Terraform/IaC trigger in v2.

Who fills what:
- **Tenant:** Step 1, Organization and Contact. Nothing else.
- **ReLU ops:** Step 2 (deployment type, isolation tier, hardware target) and Step 3 (SSO provider, encryption, compute/GPU, notes), set at review time.

Out of scope for v1: actually provisioning anything (realm, Vault quota, Terraform),
a managed database, tenant-facing login, payments/contracts.

## 2. Decisions taken so far

| Topic | Decision | Source |
|---|---|---|
| Email | SMTP with verified TLS (`SMTP_TLS`); with no SMTP configured a message is only logged (recipient masked). No Ethereal. Sender: see 12.6 | You; changed in build |
| v1 storage | A `TenantRepository` interface with two stores: the JSON file, and Postgres (`DATABASE_URL`). Encrypting the contact fields at rest is not built (A2, 12.7) | You; Postgres added in build |
| Admin auth | Keycloak SSO; only `platform-admins` / `platform-ops` may use `/admin/*` | You |
| Location | Settled in 12.2 (Q1): the root of the `rcloud-admin` repository (moved from `agents-serving/`), standalone, deployed as an engine app (12.5) | Agreed |
| Approval links | Signed JWT, 7-day expiry, single use; a link opens a page and a confirm button (a POST) decides (5.3, Q4, Q16) | Brief; Q4 and Q16 agreed in 12.2 |

## 3. Where it lives (Q1: settled in 12.2; kept for the reasoning)

The options below were weighed before the answer. The answer is in 12.2 (Q1) and 12.5: a standalone app in the root of the `rcloud-admin` repository (moved from `agents-serving/`). It was built with FastAPI and React/Vite (the hub's stack and theme), not Next.js; the text below that says Next.js is the original assumption.

The `relusys-com/hub` repo is React + Vite with a FastAPI back end, and its README
says it is being moved into `rcloud-web` and retired. The brief asks for Next.js.
These conflict, so there are three options:

- **A. Standalone Next.js app** in its own folder or repo (e.g. `services/tenant-onboarding-portal`). Matches the brief exactly; independent deploy. Recommended if this is a public-facing sales/onboarding surface.
- **B. Inside hub, as React/Vite pages + FastAPI routes.** Reuses hub theme, Keycloak login and nginx, but deviates from the brief's stack and lands in a repo being retired.
- **C. Inside `rcloud-web` conventions** (whatever its stack is). Avoids the retirement problem; I have not inspected `rcloud-web` yet.

The rest of this plan is written for Option A (Next.js). The layering in section 4 is
stack-independent, so B or C would keep the same domain, repository and token logic
and change only the framework glue.

## 4. Architecture and folder structure (Option A, as first drawn)

This is the layout as first planned, in Next.js. As built: `backend/app/` (FastAPI: `domain.py`, `service.py`, `repository.py`, `tokens.py`, `mailer.py`, `provisioner.py`, `engine_client.py`, `auth.py`, ...), `frontend/src/` (React/Vite pages and components), `deploy/` (Dockerfiles, compose, `build.sh`). The rules below still hold.

```
tenant-onboarding-portal/
  src/
    app/                          # Next.js App Router (UI + thin API routes only)
      (public)/onboard/page.tsx   # multi-step wizard
      (public)/onboard/submitted/page.tsx
      admin/requests/page.tsx     # dashboard (auth protected)
      admin/decision/page.tsx     # confirmation page for email links
      api/tenants/onboard/route.ts
      api/tenants/decision/route.ts
      api/admin/...               # list, manual decision, login/logout
    components/                   # wizard steps, status badge, JSON viewer (shadcn/ui)
    domain/                       # no framework imports
      tenant.ts                   # types, status enum, state transitions
      schema.ts                   # Zod schemas, shared by form and API
    server/
      repositories/
        TenantRepository.ts       # interface (the v2 swap point)
        JsonFileTenantRepository.ts
        index.ts                  # chooses implementation from env
      services/
        TenantService.ts          # submit, decide, list; owns the rules
        TokenService.ts           # sign / verify action tokens
        NotificationService.ts    # email
      events/
        provisioningHook.ts       # triggerProvisioningHook(tenant) / onTenantApproved
      email/
        transport.ts              # SMTP or Ethereal
        templates/opsNotification.ts
      auth/adminAuth.ts
    config/env.ts                 # validated env (Zod)
  data/                           # JSON store, git-ignored
  tests/
  .env.example
  README.md
```

Rules that make the v2 migration cheap:
- Route handlers only parse, call a service, and return. No business logic.
- Services depend on the `TenantRepository` interface, never on the file store.
- The API contract is the Zod schema in `domain/schema.ts`; the form uses the same one.
- `provisioningHook` is the only place that will later call Terraform/IaC.

## 5. Data model and workflow

### 5.1 Tenant record

```
request_ref     "REQ-0001" (the portal's handle; see 12.3)
tenant_id        null until ops choose it at review, then a slug such as "acme" (see 12.3); the first id was "relu-ten-<short-uuid>" and is gone
status           PENDING_REVIEW | APPROVED | REJECTED, and READY (v2 only, from APPROVED, once; see 12.6)
created_at, updated_at
decided_at, decided_by ("email-link" | admin identity), decision_note?
-- submitted by the tenant (Step 1) --
organization     company_name, official_domain (optional, 12.7), data_residency (India only for now: stored as IN_AP_SOUTH_1; 12.7)
contact          name, work_email, role, phone

-- set by ReLU ops at review (Steps 2 and 3); null until ops fills it --
provisioning_profile?
  AS BUILT (12.4): plan, sso_provider, db_quota_gb (whole GB, 1 to 1000, default 10 = the engine's), set_by, set_at.
  The Step 2 and 3 fields below (deployment type, isolation tier, hardware target, encryption, compute estimate) were DROPPED: nothing on the platform
  acts on them (12.4). They are kept here only as the original proposal.
  workload       deployment_type (CUSTOM_AI_MODELS | EMBEDDED_FIRMWARE | BOTH),
                 isolation_tier (DEDICATED_VPC | ISOLATED_K8S_NAMESPACE | ONPREM_AIRGAPPED),
                 hardware_target? (free text)
  security       sso_provider (OKTA | ENTRA_ID | GOOGLE_WORKSPACE | STANDARD_IAM),
                 encryption (PLATFORM_KMS | BYOK),
                 compute_gpu_estimate, notes?
  set_by, set_at (Keycloak identity of the operator)
-- also kept, not in the first draft: email_verified_at (the applicant pressed the confirm button), decision_note_shareable (12.6), provisioning (v2: the engine's
   per-step state, attempts and ready_at; never a password) --
```

Two Zod schemas: `TenantSubmissionSchema` (public API, Step 1 only) and
`ProvisioningProfileSchema` (admin API only). A tenant request containing profile
fields is rejected, so the tenant cannot choose its own isolation tier or encryption.
Approval requires a complete profile; rejection does not.

### 5.2 TenantRepository interface

`create(tenant)`, `get_by_ref(request_ref)`, `list(filter?)`,
`transition_status(request_ref, from, to, updates)` (atomic compare-and-set, so two clicks cannot
both win), plus `markTokenUsed(jti)` / `isTokenUsed(jti)`. The file store serialises
writes with a lock and writes atomically (temp file + rename). A Postgres/DynamoDB
repo later implements the same methods; the compare-and-set maps to a conditional
update.

### 5.3 Signed action links

- JWT (HS256, secret from env), claims: `tenant_id`, `action` (APPROVE|REJECT), `jti`, `exp`.
- A third kind of link, the confirm-email link, is signed with a key derived from the same secret for that one purpose, so it cannot stand in for a decision link (12.6).
- Two tokens per submission. Whichever is used first decides; the second is refused
  because the tenant is no longer `PENDING_REVIEW`, and the used `jti` is recorded.
- Link opens `/admin/decision?token=...`. Because approval needs the Step 2/3 profile,
  an Approve link cannot be a one-click action. Proposed: the page shows the tenant's
  Step 1 details, the operator signs in with Keycloak, completes the profile form,
  and confirms with a button (POST). Reject needs only the confirm button and an
  optional reason. This also settles Q4 (a GET never changes state, so mail scanners
  are harmless). The token proves the link is genuine and unused; Keycloak proves who
  the operator is.

### 5.4 Endpoints

- `POST /api/tenants/onboard`: validate Step 1 only, check the CAPTCHA, create `REQ-nnnn` as `PENDING_REVIEW` (no tenant id yet), sign two tokens, email ops, and send the applicant message 1.
- `GET /api/tenants/decision?token=`: verify the token and return the tenant summary for the decision page (read-only, no state change).
- `POST /api/tenants/decision`: token + Keycloak session + (for approve) the provisioning profile; transition atomically, call `triggerProvisioningHook` on approval.
- Admin (auth required): list requests, view JSON, edit the provisioning profile while pending, manual approve/reject using the same service path.
- Abuse protection on the public POST: rate limit per caller address and per applicant email address, a body cap, a honeypot field, and a CAPTCHA (task G; production refuses to start without one). The embed allow-list (12.5) is `EMBED_ORIGINS`.

### 5.5 Provisioning hook

`triggerProvisioningHook(tenant)` logs one structured JSON line
(`event: "tenant.approved"`: the request reference, tenant id, plan, SSO provider, quota and a timestamp, and NO contact details or notes). In v2 the
approval also calls the engine's `POST /tenants` (12.8; the `Provisioner`), which is not part of the approval itself: a failure leaves the request APPROVED
and alerts ops. It must be idempotent and must not fail the approval itself
(failure is logged and retried, not rolled back).

## 6. Frontend

- Tenant: a single Organization and Contact form (plain React, validated again on the server), a review screen with the CAPTCHA, and a success screen with the request reference (the tenant id is chosen by ops later, 12.3). No wizard steps for workload or security.
- Admin: requests table with status filter; detail drawer with the raw JSON; a multi-step "Provisioning profile" form (Workload and deployment, then Security and access) that ops completes before approving; Approve/Reject with confirmation.
- Tailwind with `@relucloud/theme`, vendored into `frontend/vendor/` (Q13).

## 7. Email

HTML plus plain-text alternative. Summarises the tenant's Step 1 details, with
Approve and Reject buttons that open the review page (table-based, inline CSS for
mail clients). Recipient from `OPS_EMAIL`
(`onboarding@relutechnologies.com`). Without SMTP settings the transport creates an
Ethereal account and logs the preview URL. AS BUILT: no Ethereal; with no SMTP the message is logged (recipient masked) and not sent.

## 8. Config (`.env.example`)

The full, current list with comments is `.env.example`; `deploy/.env.deploy.example` is the production subset. By group:
`APP_ENV`, `APP_BASE_URL`; `ACTION_TOKEN_SECRET`, `ACTION_TOKEN_TTL_HOURS`, `CONFIRM_TOKEN_TTL_HOURS`; `OPS_EMAIL`, `MAIL_FROM`, `MAIL_REPLY_TO`, `APPLICANT_MAIL`,
`SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS`, `SMTP_USER`, `SMTP_PASSWORD` (`SMTP_PASS` is also read); `KEYCLOAK_URL`, `KEYCLOAK_REALM`, `KEYCLOAK_CLIENT_ID`,
`KEYCLOAK_AUDIENCE`, `ADMIN_ROLES` (default `platform-admins,platform-ops`); `SESSION_SECRET`, `SESSION_TTL_HOURS`, and `ADMIN_USERNAME`/`ADMIN_PASSWORD` (development
only); `DATA_DIR`, `DATABASE_URL`; `ENGINE_API_URL`, `ENGINE_CREATE_TIMEOUT_SECONDS` (v2); `CAPTCHA_PROVIDER`, `CAPTCHA_SITE_KEY`, `CAPTCHA_SECRET`,
`CAPTCHA_REQUIRED`, `EMBED_ORIGINS`, `RATE_LIMIT_PER_MINUTE`, `PER_ADDRESS_PER_HOUR`.

There is no `KEYCLOAK_CLIENT_SECRET`: the portal's client is public (PKCE). Settings are validated at startup, and the app **refuses to start** with a missing, weak,
placeholder or repeated secret, without Keycloak in production, without a CAPTCHA in production, or with a malformed origin, URL or limit. It never prints a value.

### Admin auth with Keycloak (decided)

- OIDC login (authorization code flow with PKCE) for `/admin/*` and `/api/admin/*`; the portal is a new Keycloak client, created as in `services/how-to-create-a-keycloak-client.md`.
- Access requires the `platform-admins` or `platform-ops` role in the token; anyone else gets 403.
- Manual approve/reject from the dashboard records the Keycloak identity in `decided_by`.
- The public form does not use SSO. The email-link decision is NOT a no-sign-in action: Q6 is settled in 12.2, so deciding needs the link AND the Keycloak sign-in.
- Which Keycloak realm hosts the operator accounts is Q14 (probably `relucloud`; still to be confirmed, and the portal's client still to be created: `keycloak/README.md`).

## 9. Delivery steps

These were the original steps; all are built (the order of the task list was different). Substitute FastAPI/pydantic for Zod and SMTP-with-logging for Ethereal.

1. Scaffold project, env validation, domain types and schemas.
2. `TenantRepository` + JSON implementation (and Postgres), with a shared repository contract test.
3. `TokenService` and `TenantService` with unit tests (expiry, tampering, replay, double decision: `tests/test_token_security.py`).
4. Email transport and templates (ops, and the three applicant messages).
5. API routes.
6. Wizard UI and confirmation pages.
7. Admin auth and dashboard.
8. README with local setup, `.env.example`, and an end-to-end manual test script.

Acceptance: submit a form, see the message in the log (or the real mailbox), open the review link, sign in, set the profile and tenant id, confirm Approve, see APPROVED on
the confirmation page and dashboard, see the hook's JSON in the logs; the second link
and a repeat click are refused; an expired or tampered token is refused.

## 10. Risks

- Email scanners pre-fetching links can approve or reject by accident (Q4).
- JSON file store is single-instance only; it cannot run on multiple replicas. Acceptable for v1, flagged for v2.
- A public form is a spam and data-collection target (rate limit, honeypot, no secrets in logs).
- Contact PII (name, email, phone) is stored in plain JSON on disk or in a plain Postgres column; retention, access and encryption still need the owner's decision (Q7, A2, 12.7). Not built.

## 11. Open questions

Open, to be settled during approval:

- **Q1. Location (settled in 12.2).** You suggested the `relusys-com/hub` repo. Hub is Vite + FastAPI, and its README says it is moving into `rcloud-web` and being retired, while the brief specifies Next.js. Options: standalone Next.js (A), inside hub (B), inside `rcloud-web` (C). Settled: a standalone app in `agents-serving`, built on FastAPI and React (12.2, 12.5).
- **Q14. Keycloak realm for operators (still open: `relucloud` is likely).** Which realm holds `platform-admins` / `platform-ops` users, and who creates the portal's client?

- **Q16 (settled in 12.2: a page with sign-in and a confirm button). Approve link behaviour.** The plan makes Approve open a review page where ops completes the profile (needs Keycloak login), rather than approving in one click. Is that acceptable, or must the email link approve with no sign-in (then the profile would be filled afterwards, before provisioning)?
- **Q17 (settled in 12.2: locked once approved). Profile after approval.** Can ops edit the profile after approval but before provisioning runs, or is it locked once approved?

Resolved: **Q3 (admin auth)** - Keycloak SSO, see section 8. **Q15** - the ReLU team decides the Step 2/3 values themselves and how they gather them; the portal just provides the ops-side profile form (no extra tenant field). **Q4** is resolved: a link opens a page and a confirm button (a POST) decides (12.2). Every question marked "settled" below is answered in the table in 12.2; the others stay open there.

Other open questions for the approvers:

- **Q2. Public or internal form?** (Settled in 12.2: public, with a CAPTCHA, rate limits and an embed allow-list.)
   Is the onboarding form open to the internet or only reachable via a link we send? This sets rate limiting, CAPTCHA and domain checks.
- **Q4. Should clicking the email link decide immediately? (Settled: no, 12.2.)** Brief says GET decides. Safer: the link opens a page with a confirm button (POST), which defeats mail scanners. Costs one extra click.
- **Q5. Token lifetime.** (Settled in 12.2: 7 days, single use.)
   Proposed 7 days. What should it be?
- **Q6. Reviewer identity.** (Settled in 12.2: the link AND the Keycloak sign-in.)
   Email links are bearer links: anyone holding the email can decide. Is that acceptable, or should deciding require sign-in as well?
- **Q7. Data handling.** (Rule agreed in 12.2; periods and the legal check still open, 12.7.)
   Retention period for rejected requests, and whether contact PII needs encryption at rest in v1.
- **Q8. Applicant feedback (settled in 12.2: yes, messages 1, 2 and 3).** Should the applicant get an email on submission, approval or rejection? Not in the brief.
- **Q9. Reject reason (settled in 12.2: an optional note, shared only if marked).** Capture a note on rejection?
- **Q10. Relation to tenant provisioning.** (Settled in 12.2 and 12.8.)
   `ISSUE_DRAFT_tenant_provisioning.md` (engine-owned `rcloud tenant create`) is the likely v2 target of `onTenantApproved()`. Should the payload map to its inputs (`tenant_id`, admin email, DB quota)? The collision it noted (plain tenant ids as realm names, versus `relu-ten-<uuid>`) is resolved by 12.3: ops choose a slug.
- **Q11. Deployment target.** (Partly settled in 12.2; the owner and the mail link are open.)
   Where and how is this hosted (container on the existing hosts, which domain, which SMTP relay)?
- **Q12. Data residency values (settled in 12.2 and 12.7: India only for now).** The old list was India ap-south-1 / US / EU.
- **Q13. Branding (settled in 12.2: `relucloud-theme`).**

## 12. Review notes from Lakshmi (proposals for the owner to accept or change)

Nothing above this section was edited. These are proposals, not decisions, except where marked "decided in discussion". "Not verified"
marks what I could not check. v1 means intake and approval only; v2 means approval creates the tenant on the platform.

### 12.1 Summary and flow

v1 is a public form, an email to ops, a review page behind Keycloak, and an approve or reject that is recorded. It creates nothing on
the platform, so it does not depend on the provisioning work. Form data is kept in the portal's own storage, not in Keycloak: the
applicant has no account. Keycloak is used only to sign in the ops reviewers (Q14).

```
 any hosted site (web.p, docs, ...)           portal app (standalone, its own host)
 ----------------------------------           ------------------------------------------------
 link or one script tag  ---------------->    public form --> stores the request --> emails ops
 applicant <--- message 1: received + confirm-email link (a confirm button, then a POST verifies)
                                                                    |
 ops (ReLU staff) <------ email with review link -------------------+
   | sign in (Keycloak, Q14)
   +----------------------------------->      review page: ops set the tenant id and profile
                                              Approve or Reject (a POST; signed single-use link)
                                                      |
        both: applicant <--- message 2: approved + request reference + tenant id (no password)
        v1:   log line + email ops the approved details --> a person creates the tenant by hand
        v2:   hook --> engine POST /tenants --> manager (a-serv1) --> playbook --> tenant exists
              applicant <--- message 3: sign-in address, realm, username, set-password link (see 12.6)
```

### 12.2 Answers to the open questions

Q3 and Q15 are already resolved in this plan. "Agreed" means agreed in discussion (Lakshmi), for the plan's owner to confirm.

| Q | Proposed answer | Status |
|---|---|---|
| Q1 Location | the root of the `rcloud-admin` repository (moved from `agents-serving/`), a separate app that can be lifted into its own repo or into `rcloud-web` later (12.5). Not inside the hub. | Agreed |
| Q2 Public or internal | Public, as its own app on its own host, and embeddable in any hosted site (12.5). Needs rate limit, body cap and honeypot (5.4), and a CAPTCHA, before it goes live. The official domain is optional (12.7). | Agreed; the spam protection and the embed allow-list come later but must be done before it goes public |
| Q4 Click decides at once | No. The link opens a page and a confirm button (a POST) decides. The same holds for the confirm-email link (12.6). | Agreed |
| Q5 Link lifetime | 7 days, single use. | Agreed |
| Q6 Reviewer identity | Require the Keycloak sign-in as well as the link, so a forwarded email cannot decide. | Agreed |
| Q7 Data handling | Contact details are encrypted at rest in v1 (or the store is the Managed DB, which also settles where the data lives); only ops reviewers can read requests; logs carry the request reference only; unverified requests are deleted after a short period. The retention periods are for the owner to set (12.7). | Agreed as a rule; the periods and a legal check are open |
| Q8 Applicant email | Yes. The applicant gets a confirmation on submit, a message on the decision, and in v2 a message when the tenant is ready. None carries a password (12.6). | Agreed |
| Q9 Reject reason | Capture an optional note on the reject page, stored with the decision. It is sent to the applicant only if ops mark it shareable. | Agreed |
| Q10 Link to provisioning | The v2 payload is tenant id, name, admin email and database quota (the engine's `POST /tenants`). The id clash is resolved by 12.3. | See 12.8 |
| Q11 Deployment | As an engine app, the way the hub's `web-p` is deployed. Its default host is created automatically, with no Traefik edit (12.5). Email is sent through the platform's Managed Email service (Stalwart on `mgmt-mail1`) from a mailbox on the `relucloud` tenant's mail domain (12.6). Open: the owner, whether the `relucloud` tenant is tied to `mgmt-mail1` (12.6), and a real send to an outside address. | Partly agreed; the mail link and the owner are open |
| Q12 Residency values | The `data_residency` dropdown stays on the form and the applicant selects from it, but the list holds only India for now (replacing `IN_AP_SOUTH_1`, `US`, `EU`). More locations can be added later (12.7). | Agreed |
| Q13 Branding | Use `relucloud-theme`, vendored in as the hub does, so the build needs no git or network access for it. | Agreed |
| Q14 Operator realm | `relucloud` is likely (the hub signs in there). It affects only the ops sign-in: the form, storage and emails do not use Keycloak and do not wait for it. Needed before delivery step 7. | Agreed as proposed. The realm itself is still to be confirmed in Keycloak, and the portal's client created, by whoever administers it. Blocks the ops sign-in only. |
| Q16 Approve link | A review page that needs sign-in and the profile, then a confirm button. Not a one-click approve. | Agreed |
| Q17 Edit after approval | Lock the profile once approved. The tenant id is fixed at approval. A correction means reject and resubmit, or a later "amend" step (not in this plan). | Agreed |

### 12.3 Identifiers (changes 5.1)

The plan's `relu-ten-<uuid>` cannot be the tenant id: the engine rejects it. Use three ids (AWS, Azure and Google Cloud also keep an
immutable machine id, a short chosen name and a display name):

| Id | Example | Set by | Used for |
|---|---|---|---|
| Request reference | `REQ-0001` | the portal, on submit | the record, email subjects, the review URL. Never sent to the engine. |
| Tenant id (slug) | `acme` | ops, at review | Keycloak realm, `tenant-<id>` group, `<id>.t.relucloud.in`, and `tenant_id` sent to `POST /tenants` in v2 |
| Display name | `Acme Corp` | the tenant, on the form | the engine's `name`, and emails |

The tenant id rule is the engine's (`app/tenant_identity.py` on rcloud-engine PR #140; not on `master` yet):
- `^[a-z][a-z0-9-]{1,29}$`, so 2 to 30 characters; it must not end with `-` or contain `--`.
- Not `master`, `relucloud`, `relusys`, `admin` or `platform`. The engine never normalises: the id typed is the id created.
- The portal should also reject the SDK's `RESERVED_LABELS` (`relucloud_sdk.urls`: `vault`, `mail`, `api`, `login`, ...), which the engine
  does not check for tenants, and ids that already exist as a realm (`/auth/realms/<slug>` answers 404 when free) or a pending request.
- Ops confirm it on the review page; it cannot change after approval. The four live ids (`qa-test`, `relusys`, `kptcl`, `relucloud`) match the pattern.

### 12.4 Gaps to close in v1

- **Hand-off after Approve:** v1 creates nothing, so a person still creates the tenant by hand. Name who, and email ops the approved details
  and the chosen tenant id.
- **Profile (Steps 2 and 3):** add a database quota with a default, because `POST /tenants` needs one. Isolation tier, hardware target, SSO
  provider and encryption are not acted on by anything on this platform today: record them as notes for the person creating the tenant, or drop them.
- **Storage:** the JSON file must live on storage that survives a redeploy. Not verified: rcloud-engine#65 is titled "A redeploy loses the app's data".
- **Failure visibility:** if the hook fails after approval, someone must be told, or an approved tenant is never created.
- **This plan:** Q4 appears as both resolved and open, and the decisions table does not match section 11. Make them agree.

### 12.5 Where it lives, how it is deployed, how it is embedded (decided in discussion)

- **Code:** the root of the `rcloud-admin` repository (moved from `agents-serving/`). No imports from the rest of `agents-serving`; its own `Dockerfile`,
  `.env.example`, lockfile, tests and README, so it can move to its own repo later with only the path changing.
- **Why not the hub:** a visitor who is not signed in sees only a sign-in overlay in the hub (read in `hub/src`), so a public form there
  would need changes to the hub's sign-in and gateway. `rcloud-web` is a Python static-site generator with no Node and no back end, and is not deployed.
- **Deployment:** as an engine app, like `web-p`. The engine registers each app in Consul with Traefik tags, so its default host
  (`<app>.app.<tenant>.t.relucloud.in`) needs no hand-written Traefik route. Of 100 Traefik routers, 74 come from Consul and 21 are hand-written files.
  A shorter public name may need a custom name or a route: not verified how `web.p` got its second host.
- **Embedding:** the form is standalone, and also offered as a web component with one script tag, as `rcloud-chat` does with `<relu-chat>`,
  so any hosted site can show it. That needs an allow-list of embedding origins (CORS) and the rate limit, body cap and honeypot above. These can be
  built later but must be done before it goes public. Not verified: whether the engine's default route lets cross-site posts through (chat's README says
  the shared `secure-headers` middleware breaks CORS preflights, so test this).
- **Related, separate change:** the hub is to move into `rcloud-web` as a plain folder (`rcloud-web` PR #3, adding hub as a submodule, was merged). The portal does not depend on it.

### 12.6 Messages to the applicant, and statuses (Q8, Q9)

None of these messages carries a password. The portal never holds one: in the provisioning playbook the first admin's password is generated on
the manager side and stored in Vault, and a public-facing app should not hold a Vault credential.

| # | When | Content | v1 | v2 |
|---|---|---|---|---|
| 1 | On submit | "Request received", the request reference, and a link to confirm the email address | yes | yes |
| 2 | On approval | "Approved", the reference and the tenant id; the account is being set up. No secret. | yes | yes |
| 3 | When the tenant is ready | AS BUILT: a plain notice with the reference and the tenant id, and that a separate message will say how to sign in. No password, username or link (12.8). The first version of this row had the sign-in address, realm, username and a set-password link; the engine does not give the portal those | no | yes |
| - | On rejection | One message in place of 2 and 3. It includes ops' note only if marked shareable. | yes | yes |

- **v1:** after approval a person creates the tenant by hand and contacts the applicant outside the portal. Name who does this: the
  applicant otherwise waits with no date, and ops have to remember to follow up.
- **v2:** message 3 is sent when the engine reports every step of `POST /tenants` done (`GET /tenants/{id}` returns per-step state; not merged yet).
  "Ready" means the realm exists, the first admin can sign in, the quota is set and a set-password link can be sent. Until then the request stays approved.
- **Statuses:** `PENDING_REVIEW`, `APPROVED`, `REJECTED` as in 5.1, plus `READY` in v2 only, reachable only from `APPROVED` and only once.
- **Confirm-email link:** it opens a page with a confirm button and a POST verifies the address. A plain GET must not verify, because mail
  scanners (Microsoft 365 can pre-scan links; not tested here) would verify an address nobody read. Message 3 goes only to a verified address (built: a request whose confirm link was never pressed still becomes READY, but gets no message 3).
- **Set-password link (v2; NOT used, see 12.8):** this was the first idea. Keycloak would send it, so the new realm needs outgoing mail (an SMTP server, a from address, credentials or TLS).
  The provisioning playbook does not appear to set this up (a search for SMTP, mail and the execute-actions email found nothing; not verified for the
  live realms). Its comment also says the hub's direct-login flow refuses accounts with a pending required action, so test the link on a throwaway tenant.
  Which link type to use stays open until it has been tried.
- **Sender (Q11):** email goes through the platform's Managed Email service (`relucloud-web/public/docs/solutions/managed-email.md`): Stalwart
  Mail Server on `mgmt-mail1`. The sender is a mailbox on the `relucloud` tenant's mail domain. By that doc's convention the domain is
  `<tenant>.t.relucloud.in` and mailboxes are per function, so the sender would be `noreply@relucloud.t.relucloud.in`. The portal gets
  `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM` as environment variables at deploy time, with the credentials in Vault.
  Section 8 names two of these differently (`SMTP_PASS`, `MAIL_FROM`): the app should read the names the deploy supplies, or map them once at start-up.
- **Open question (Q11): the `relucloud` tenant is not tied to `mgmt-mail1`.** It is not established that the `relucloud` tenant has a mail
  domain or a mailbox on Stalwart. Someone has to confirm it, and if there is none, provision the mail domain and a `noreply` mailbox for it
  (a mailbox for the portal could also sit on another tenant's domain). Until then the sender address above is the doc's convention, not a
  confirmed address.
- **Deliverability:** the doc describes outbound mail as sent direct to the recipient's mail server, with SPF, DKIM and DMARC records created
  per tenant domain when it is provisioned. Mail from the portal to Microsoft 365 or Outlook inboxes may land in spam unless those records are
  published, so test a real send to an outside address before relying on it. Not verified: the doc is a design, and the free tier it describes is
  limited to 1,000 outbound emails a month.

### 12.7 Applicant details, trust and data handling (Q2, Q7, Q12)

Not every applicant has a company email, so the form must not require one.
- `official_domain` is optional. The work email may be a free-mail address.
- The confirm-email link is always required: it proves the applicant controls that inbox, nothing more.
- The review page shows a trust line: **Company email** (the email's domain matches `official_domain`), **Free-mail address**, or **No domain given**.
  A mismatch warns ops and does not block the request.
- For the last two, ops do a manual check before approving (for example calling the phone number on the form, or checking the company's website
  or registration). The plan should say so, and record that ops did it.
- The tenant's first admin may use any verified address. Keycloak does not require a company domain.
- **Data residency (Q12):** `data_residency` stays a dropdown that the applicant selects, and the list holds only India for now. Keep the field
  in the schema so adding a location later is a change to the list, not to the data model. The old values (`IN_AP_SOUTH_1`, `US`, `EU`) look like AWS
  region names and the platform seen here is on-premises, so use a plain label such as India, and pick the stored code once. Nothing downstream reads
  it today (the engine's `POST /tenants` has no residency field), so it is a statement to the applicant, not a setting. Show it to ops in the review
  notes. Not verified: where the machines physically are; "India" is taken from the owner's decision. Add any other location only together with
  a way to honour it.

Data handling (Q7). The form collects names, work emails, phone numbers, company details, and ops' notes and decisions.
- **Encryption at rest:** encrypt the contact fields (name, email, phone) in v1 with a key kept outside the data folder, or use the Managed DB
  as the store, which would also solve the redeploy problem in 12.4. Not verified: how either would be wired in.
- **Who can read it:** only ops with `platform-admins` or `platform-ops`, through the review page. Logs carry the request reference only, never contact details.
- **Retention (owner to set the periods, none is decided):**
  - unverified requests (the confirm-email link never used): delete after a short period;
  - rejected requests: delete after a fixed period;
  - approved requests: keep while the tenant exists, then apply a fixed period after the tenant is deleted.
- **Open:** whether an applicant can ask for their request to be deleted, and a legal check before launch. India's data protection law (the DPDP
  Act, 2023) is believed to apply to collecting personal data here, which may require a stated purpose, consent and a deletion route. This is
  from general knowledge, not verified: someone who knows must confirm it before the form goes public.
- The first real submission starts the clock, so this must be settled before launch, not after.

### 12.8 v2: the engine call (refreshed; checked against rcloud-engine `origin/master` at `2334dc8`, 2026-12-09)

**What has merged.** rcloud-engine #140 (the `/tenants` routes, `app/tenant_identity.py`, `app/tenant_provisioning.py`, `app/tenant_routes.py`) is on `master`.
Later changes on `master` also matter: #193 (the first admin's one-time password is returned ONCE, in the create response), #194 (a welcome mail to the new admin
from the platform's `noreply` mailbox, which carries the username and the sign-in address and never the password or a link), and #197 (the tenant's storage quota is set
through `managed-db`). #143 and rcloud-engine#149 do not appear in `master`'s history by those numbers: the task list says #143 is merged, so check it by its title, not its number.
The earlier ordering (`observability-migration`, agents-serving #45 to #47, the Vault fix in #46) was NOT re-checked in this refresh and is still the thing to confirm
before a production use: whether the manager server and operator tool are on the engine you point at.

**What the portal does (built, task D).** When an operator presses Approve it calls `POST /tenants` with `{id, name, admin_email, db_gb}` using that operator's own sign-in,
waits for the engine's answer (the engine answers only when the tenant is fully made), and when every job in the returned list is `done` marks the request READY and sends
message 3 (below). It does not know the job names and does not poll. A failure keeps the request APPROVED and shows the operator why (a failed job is named); pressing Approve
again is safe. A 401 (the sign-in ran out) creates nothing and says "Please sign in again and press Approve."

**Message 3 changed, because the engine changed.** The first version of this plan had message 3 carry a set-password link. That is not what the engine does: the
password is shown to the *operator who called `POST /tenants`* once, and the welcome mail carries the username and sign-in address. The portal is not that operator in any
useful sense (a public-facing app must never hold the password). So message 3 as built is a plain "your account is ready" notice with the reference and the tenant id and
a line that a separate message will say how to sign in; it contains no password, username or link. The portal drops the engine's `admin` block, including when a later step
failed (tested). **A8, answered:** the portal calls the engine with the operator's own sign-in (forwarded for that one call, never stored), waits for the answer, and ignores the
`admin` block; the engine mails the password to the new admin. If a step fails after the admin was made, the operator is told that the admin's password must be reset.

**Still open for v2:** whether `/tenants` accepts a service credential or needs an operator token (it needs an operator token today; the engine's own comment says a public-facing app
should not hold a credential that can reach the Vault root token); which engine serves it; and whether `tenant_provisioning_enabled` is on, with the manual steps in #149, on the
real engine (A7). The portal has no engine credential of its own: it forwards the operator's sign-in.

### 12.9 Not verified (updated)

Still not verified: how the existing realms were created, and whether the manager server on a-serv1 is running; the `relucloud` answer and the operator roles in Keycloak, and
that the portal's client exists (the C1 definitions in `keycloak/` have not been applied to any realm); rcloud-engine#65 (does a redeploy keep the app's volume; `gh` was not
available to read it); the encryption or Managed DB choice (A2) and the retention periods and legal obligations (12.7); whether the `relucloud` tenant has a mail domain and a
`noreply` mailbox on Stalwart (the engine's #194 sends the welcome mail from one, which suggests it does, but that was read in code, not tried); a real send to an outside address
(`scripts/smtp_check.py` is the check to run); the real CAPTCHA provider; whether the engine's default route passes cross-site posts and preflights; the trusted network ranges in
`deploy/nginx.conf`; how `web.p` got its second host; and any real run of `POST /tenants` (it was tested only against `tests/mock_engine.py`).
What WAS run here: the full backend test suite, the frontend build, the container images built and run with Docker (page, API, limits, forged-header check, volume surviving a
recreate), and the Postgres store against a local Postgres.

Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
