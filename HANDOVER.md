# Handover: tenant onboarding portal

> Copyright (c) 2026 ReLU Technologies Private Limited - Confidential

Written when the task list (A to H) had been worked through up to H. Plain statements only: what is built, what was actually run, what was not, and what needs a person.
The plan is `tenant_onboarding_portal.md` (section 12 wins where they differ); settings are in `.env.example`; how to run, deploy and test is in `README.md`.

## What it does

1. A visitor fills the public form (organisation and contact; CAPTCHA on the review step). The portal stores the request as `REQ-nnnn` (`PENDING_REVIEW`), mails ops two
   decision links, and mails the applicant message 1 (received, with a confirm-email link).
2. The applicant presses the confirm button on the page the link opens (a POST records it; a GET never does).
3. An operator opens the review link or the dashboard, signs in (Keycloak in production), sets the plan, SSO provider, database quota and the **tenant id**, and approves or rejects.
   A decision is final. A rejection can carry a note, shown to the applicant only if marked shareable.
4. Approval: a log line (no contact details), message 2 to the applicant (approved, reference, tenant id; no secret), an email to ops with the details, and, when
   `ENGINE_API_URL` is set, `POST /tenants` on the real engine. The request goes `READY` only when the engine answers "created" with every job it lists done (the call uses the operator's own sign-in and waits), then message 3 (a plain
   notice, only to a confirmed address). If the engine call fails the request stays `APPROVED` and the operator sees why; pressing Approve again continues.
5. **The portal never holds, stores, mails or logs the engine's one-time admin password.** Anything password-shaped in engine text is removed; the engine's `admin` block is dropped.

## Where things are

| What | Where |
|---|---|
| Rules, one place each | `backend/app/`: `domain.py` (models), `service.py` (the decision path), `identity.py` (tenant id rules), `applicant_view.py` (what an applicant may see), `approved_details.py` (log-safe event vs ops hand-off), `provisioner.py` + `engine_client.py` (the engine call), `captcha.py`, `embed.py`, `auth.py` (Keycloak and the dev login), `config.py` (all validation) |
| Stores | `repository.py`: JSON file and Postgres, same contract. Schema `backend/db/schema.sql`; migrations `backend/db/migrate_*.py` (idempotent) |
| Tests | `backend/tests/` (about 650). `mock_engine.py` mimics the engine's tenant API. Real-Postgres tests run when `TEST_DATABASE_URL` is set |
| Deploy | `deploy/build.sh`, `deploy/docker-compose.yml`, `deploy/nginx.conf`; README "Deploying" |
| Keycloak client | `keycloak/` (definitions and a README for the person who administers the realm) |
| Related changes elsewhere | `rcloud-engine` (branch `sujai-v1`): email-only local login for approved tenants, deploy-gate acceptance; `rcloud-cli` (branch `sujai-v1`): `rcloud auth login --local-email`. Development aids only, off by default |

## What was actually run, and what was not

Run here: the full backend suite (629 passed, 13 skipped without Postgres/aiosmtpd extras; the Postgres ones pass against a local Postgres); the frontend build; the dev server serving every page;
the container images built and started with Docker (page, API, production refusals, body cap, rate limit, forged-header test, data kept after a recreate); a real SMTP/TLS conversation against a
local test server; end-to-end submit-review-approve on a live server. The new tests were mutation-checked (a rule was broken on purpose to see a test fail).

**Never run against the real thing:** SMTP to an outside address (E5: use `backend/scripts/smtp_check.py`), Keycloak (no portal client exists in any realm; C1), the CAPTCHA provider, the real engine's
`POST /tenants` (mock only), a real `rcloud app deploy`, whether a redeploy keeps the data volume (rcloud-engine#65), whether the engine's default route passes cross-site posts and preflights, the
trusted network ranges in `deploy/nginx.conf`, and a person using the pages in a browser (the author did not).

## Not built

- Encrypting contact fields at rest (B8, waits for A2). Contact details are plain in the JSON file or the Postgres row.
- Retention and deletion of old requests (A9, 12.7), and an applicant's deletion request.
- The embeddable web component (one script tag). The embed allow-list for browser posts is built.
- Renewing the operator's sign-in. A sign-in lasts about 5 minutes. The page renews it quietly only if Keycloak gives the portal's client a refresh token (a
  setting on that Keycloak client; NOT yet tried against a real Keycloak); otherwise, after 5 minutes, Approve gets a 401 from the engine, nothing is created, and
  the page says "Please sign in again and press Approve." Pressing it again is safe.
- Reading the first admin's one-time password anywhere. By design.
- Shared limiter state across replicas: the rate limits are in memory, per process.

## Decisions that are not mine to make

| # | Decision | Why it matters |
|---|---|---|
| A2 | Store: JSON with encrypted contact fields, or the Managed DB | B8; contact details are plain today; also settles the redeploy-data question |
| A3 / A4 | Who is alerted when the engine call fails; who creates tenants by hand when the engine is not connected | Today both are `OPS_EMAIL` |
| A5 / A6 | The Keycloak realm for operators (probably `relucloud`), who creates the client, and whether `platform-admins` and `platform-ops` have the same access | The production operator sign-in does not work until the client exists |
| A7 | Is `tenant_provisioning_enabled` on, and the manual steps in rcloud-engine#149 done, on the engine to use | Needed before the engine call can work |
| **A8 (answered)** | Which credential the portal uses to call `POST /tenants` | The operator's own sign-in, sent with the create; no fixed engine token. The portal ignores the engine's admin password block: the engine mails it to the new admin (and a failure after the admin was made tells the operator that the password must be reset) |
| A9 | Retention periods and a legal check (India's DPDP Act is believed to apply; not verified) | The first real submission starts the clock |
| - | The public host name and its Traefik route; the sender mailbox, SPF and DKIM for `MAIL_FROM` | Production changes owned by the platform side |

## To do before the first real launch, in order

1. Decide A2 and A5 (above). Have the Keycloak client created from `keycloak/`, then sign in once as an operator.
2. Create the CAPTCHA site (Turnstile or hCaptcha) for the real host; set `CAPTCHA_SITE_KEY` and `CAPTCHA_SECRET`.
3. Set up the sender mailbox, SPF and DKIM; run `backend/scripts/smtp_check.py` to an outside address and read the result in the mailbox.
4. Check rcloud-engine#65 or test a redeploy with a throwaway request; if the volume is not kept, use `DATABASE_URL`.
5. Deploy with `deploy/build.sh`. Then: forged `X-Forwarded-For` posts still limited; a post from a listed embed origin and its preflight reach the portal; the admin routes 401 without sign-in.
6. Only then consider `ENGINE_API_URL`: first against a **dev** engine, never production while developing.
7. Settle retention and get the legal check before the form is public.

## Things that will bite

- The app refuses to start without strong secrets, and in production without Keycloak and a CAPTCHA. The message names the setting, never the value.
- A request keeps its tenant id forever once approved; a correction means reject and resubmit.
- The poller retries a failed engine call every 2 minutes up to 20 times, then stops; "Send to engine again" resets the count. A 409 from the engine is read back, not alarmed.
- `READY` is one-way. A later odd answer from the engine cannot move it back.
- With `DATABASE_URL` empty the JSON file is single-instance only.
