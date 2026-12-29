# Google and Microsoft sign-in

Companies on the Max plan can let their team sign in with a work Google or Microsoft account.
Admins can also:

- **require it** for everyone except admins. Passwords stop working for those people; admins keep
  theirs, so a provider outage can't lock the company out.
- **let colleagues join from the company's email domain**, as employees and without an invitation.
  Only an email address that Google or Microsoft has confirmed counts.

Leadger uses Supabase Auth for this (OAuth with PKCE), so it works on Supabase's free plan. SAML is
not supported; it needs Supabase Pro.

The code is in `app/auth/sso.py` (the flow and the admin settings) and `app/auth/sso_policy.py`
(the rules). The frontend side is `frontend/src/lib/auth/sso.ts` and
`frontend/src/pages/auth/SsoCallback.tsx`.

## 0. Before you start

- Apply `app/database/migrations/013_audit_log_and_sso.sql` to the database.
- Find your Supabase callback URL: **Supabase → Authentication → Sign In / Providers**. It appears
  under any provider and looks like `https://<project-ref>.supabase.co/auth/v1/callback`. Google and
  Microsoft redirect there, not to Leadger.
- Know your `APP_BASE_URL` (for example `https://example.com`). Supabase then redirects to
  `APP_BASE_URL/auth/callback`.

## 1. Supabase: allow the return address

**Authentication → URL Configuration → Redirect URLs:** add `https://example.com/auth/callback`,
using your own `APP_BASE_URL`. If it's missing, Supabase sends people to the Site URL instead and the
sign-in never finishes.

For local testing, also add `http://localhost:5173/auth/callback`.

## 2. Google

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and choose or create a project.
2. **Google Auth Platform → Branding:** fill in the app name, support email and your domain.
   **Audience:** choose *External*, then publish the app so it isn't limited to test users.
   **Data access:** the `openid`, `email` and `profile` scopes are enough.
3. **Google Auth Platform → Clients → Create client:**
   - Application type: *Web application*.
   - Authorized redirect URIs: your **Supabase callback URL** from step 0.
4. Copy the **Client ID** and **Client secret**.
5. **Supabase → Authentication → Sign In / Providers → Google:** turn it on, paste the ID and
   secret, then save.

## 3. Microsoft (Microsoft Entra ID)

1. Go to the [Microsoft Entra admin center](https://entra.microsoft.com/), then **App registrations
   → New registration**.
   - Supported account types: *Accounts in any organizational directory (multitenant)*. Personal
     Microsoft accounts (outlook.com, hotmail.com) can't join a company by domain anyway.
   - Redirect URI: platform *Web*, with your **Supabase callback URL**.
2. **Certificates & secrets → New client secret.** Copy the secret's **Value**; it is shown only
   once.
3. **Token configuration → Add optional claim → ID token:** add `email` and `xms_edov`. If Microsoft
   asks, also allow the Microsoft Graph `email` permission.

   `xms_edov` tells Supabase that the tenant has verified the email's domain. Without it, Supabase
   marks Microsoft emails as unconfirmed, and Leadger refuses them with "Google or Microsoft didn't
   confirm the email address of this account". This check is deliberate: an Entra tenant can put
   any address on an account, so an unverified one can't be trusted to match an invitation or a
   domain.
4. Copy the **Application (client) ID** from the Overview page.
5. **Supabase → Authentication → Sign In / Providers → Azure:** turn it on, then paste the
   application ID and the secret value. Leave **Azure Tenant URL** empty, so any organisation can
   sign in. Save.

## 4. Turn the buttons on in Leadger

In the server's `.env`:

```
SSO_PROVIDERS=google,azure
```

List only the providers you set up (`google`, or `azure`, or both), then restart the container. The
sign-in and invitation pages show a button for each one. With `SSO_PROVIDERS` empty (the default),
there are no buttons and admins can't turn the feature on.

## 5. What a company admin does

The admin of a company on the Max plan:

1. Signs out, then signs in once with **Continue with Google** (or Microsoft), using their work
   account. Supabase links it to their existing account when the email matches. This proves the
   company's domain belongs to them.
2. Opens **Company → Google and Microsoft sign-in**. There they can:
   - add the domain (their verified domains are suggested), so colleagues with a confirmed address
     there join as employees;
   - turn on **Require Google or Microsoft sign-in**.

Admins can't add a public email domain (gmail.com, outlook.com and so on), or a domain another
workspace already uses.

People an admin removes can't rejoin through the domain. A new invitation still brings them back.

If the company leaves the Max plan, the settings stop applying (passwords work again) but stay
saved. An admin can still turn them off.

## 6. Check it works

- On the sign-in page, a new browser tab shows the buttons.
- Signing in with an account nobody invited fails with "No workspace has invited … yet". No sign-in
  account is left behind in **Supabase → Authentication → Users**.
- An invited person who uses the button lands in the app, and the invitation shows as accepted.
- With **Require** turned on, an employee who signs in with a password gets "Your workspace signs
  in with Google or Microsoft". An admin still gets in with their password.
- **Audit log** (Max) shows each sign-in with its method, and every change to these settings.

## Troubleshooting

| What you see | Why |
|---|---|
| "Unsupported provider: provider is not enabled" from Supabase | The provider is listed in `SSO_PROVIDERS` but not turned on in Supabase. |
| After Google or Microsoft, you land on the home page, signed out | `APP_BASE_URL/auth/callback` is missing from Supabase's Redirect URLs. |
| "redirect_uri_mismatch" (Google) or AADSTS50011 (Microsoft) | The redirect URI in Google or Entra isn't exactly the Supabase callback URL. |
| "Google or Microsoft didn't confirm the email address…" | Microsoft: the `xms_edov` claim is missing, or the domain isn't verified in that tenant. |
| "This sign-in was started in another tab or has expired" | The sign-in started in another tab, or took more than 15 minutes. Start again. |
| "Sign in once with your Google or Microsoft account at … then try again" | The admin hasn't signed in with an account at that domain yet (step 5.1). |
