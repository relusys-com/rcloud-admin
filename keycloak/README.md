# Keycloak client for the portal (task C1)

> Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.

Needs someone with **admin access to the operator realm** (plan Q14: `relucloud`, not yet confirmed). Nothing here has been applied to any
realm: this folder is the definition and the steps. The portal's admin pages sign people in through this client, so until it exists the
portal can only run in its development login mode.

## What to create

| File | What it is |
|---|---|
| `tenant-onboarding-portal-client.json` | The client. **Public** (no secret), authorization code flow with **PKCE S256** only. Direct grants, implicit flow and service accounts are off. |
| `tenant-onboarding-portal-audience-scope.json` | A client scope whose mapper puts `tenant-onboarding-portal` in the access token's `aud`. The portal **refuses a token that does not carry it**, so a token issued for another application cannot be used here. |
| `groups-mapper.json` | A groups claim (full path, e.g. `/platform-ops`) in the access token, unless the realm already has one. |

## Steps (Admin console, realm `relucloud`)

1. **Client scopes -> Create client scope**: import or recreate `tenant-onboarding-portal-audience-scope.json` (type *None*, so it is only used where attached).
2. **Clients -> Import client**: upload `tenant-onboarding-portal-client.json`. The scope above is already listed in its default scopes; if the import
   does not attach it, open the client's *Client scopes* tab and add `tenant-onboarding-portal-audience` as **Default**.
3. **Redirect URIs.** The file lists only the local ones (`http://localhost:5173/auth/callback`). **Add the deployed address** to *Valid redirect URIs*,
   *Web origins* and *Valid post logout redirect URIs* before going live, and no wildcard.
4. **Groups claim.** Open the client's dedicated scope (`tenant-onboarding-portal-dedicated`) -> *Add mapper -> By configuration -> Group Membership*,
   or import `groups-mapper.json`. Skip this if the access token already carries `groups` (check step 6).
5. **Test user, not a production one.** Create a user `portal-test-admin` and add it to the group `platform-ops`; create a second, `portal-test-none`,
   in no group. Do not use real operators' accounts to test.
6. **Look at a real token before trusting it.** Sign in as the test user through the portal, or use *Clients -> tenant-onboarding-portal -> Client scopes ->
   Evaluate* with that user, and check the **access token** contains: `iss` = `<KEYCLOAK_URL>/realms/relucloud`, `aud` includes `tenant-onboarding-portal`,
   `azp` = `tenant-onboarding-portal`, and `groups` includes `/platform-ops`. If `groups` is missing, step 4 is not done: every operator would get 403.
7. Tell the portal's owner the realm and the client id, and which of the two groups each operator is in.

## Then configure the portal

```
KEYCLOAK_URL=https://keycloak.p.relucloud.in/auth
KEYCLOAK_REALM=relucloud
KEYCLOAK_CLIENT_ID=tenant-onboarding-portal
ADMIN_ROLES=platform-admins,platform-ops     # either one grants the same access (task A6 is still a decision for the owner)
```

With these set the portal needs **no** `ADMIN_PASSWORD` or `SESSION_SECRET`, `/api/admin/login` does not exist, and a built-in session is not accepted.
Production **refuses to start** without them.

## What the client must carry for the engine call

The portal sends the operator's own access token on to the engine (`POST /tenants`). The engine checks it with `relucloud_sdk.verify_token`
(rcloud-sdk `src/relucloud_sdk/auth.py`) and then `tenant_routes._require_operator_and_enabled`. Read from that code, not yet tried on a real realm:

| What the engine does | What that means for the portal's client |
|---|---|
| Reads the realm name from the token's `iss` (text after `/realms/`) and fetches the signing keys from ITS OWN Keycloak address, `https://auth.p.relucloud.in/auth/realms/<realm>/protocol/openid-connect/certs` (the SDK builds it that way; the issuers it serves are on `https://keycloak.p.relucloud.in/auth`, which is what the portal's `KEYCLOAK_URL` must be) (`RELUCLOUD_SDK_REALM_NAMING` default `bare`) | The operator's realm must exist on that Keycloak. The portal's `KEYCLOAK_URL` must equal the token's issuer host: `https://keycloak.p.relucloud.in/auth`. A realm on any other Keycloak is a 401. |
| Verifies the RS256 signature and expiry; does NOT check audience (`verify_token` is called without one, so `verify_aud` is off) | The portal's audience mapper (`tenant-onboarding-portal-audience`) is for the PORTAL's own check and does no harm to the engine. Nothing audience-related is needed for the engine. |
| Does NOT check `azp` or the client id | Any client in that realm works for the engine; the portal's own check still pins `azp` to `tenant-onboarding-portal`. |
| Operator = the token's `groups` claim contains `platform-admins` or `platform-ops` (slashes are stripped, so `/platform-admins` from `full.path=true` is fine) | The `groups` mapper (`groups-mapper.json`) MUST be on the portal's client with "Add to access token" on. Without it the portal's own check can still pass on a realm role, but the engine answers 403 "Operator access required". Realm roles and client roles do NOT count for the engine: it must be GROUP membership. |
| Lifetime of the token | The client file sets `access.token.lifespan` to 900 s; the realm default is 300 s. Whatever it is, an Approve after expiry gets a 401 and the page says "Please sign in again and press Approve". |

Also needed on the portal's client before it can work in production: the real portal address in `redirectUris`, `webOrigins` and `post.logout.redirect.uris`
(the file has only `http://localhost:5173`), and, for the quiet renewal, that "refresh tokens" stay enabled (they are by default for a standard-flow client).

Newer Keycloak puts the user id (`sub`) in the access token only through the built-in `basic` scope, so the client MUST have `basic` as a default scope (the file lists it). Without it the portal logs `MissingRequiredClaimError (claim: sub)` and signs the operator straight out, and the engine would fail on the same token.

Checklist for whoever creates the client: same Keycloak as the engine; client `tenant-onboarding-portal`, public, PKCE S256; scopes `basic`, `profile`, `email`, `roles`,
the audience scope; the `groups` mapper; the operator is a member of the GROUP `platform-admins` or `platform-ops`; production redirect URIs.

## What is not verified

Nothing in this folder has been run against the real realm. Everything the portal checks (signature, issuer, audience, client, role) is tested
against locally generated keys. What only a real realm can show: that sign-in completes end to end, that the roles really reach the access token
(step 6), and which realm the operators are actually in.
