# Hosted mode: sign-in and a private workspace per person

Hosted mode lets several people use one Charter at a web address. They sign in through [IBM Cloud App ID](https://cloud.ibm.com/docs/appid) (or any OpenID Connect provider), and each person gets their own projects, notes, tasks, tags, documents, quick links and imports. Nobody sees anyone else's. Without the settings below, Charter behaves exactly as it does for one person.

## Turn it on

Hosted mode is on only when `CHARTER_REQUIRE_AUTH=1`. Then every setting below is required, and Charter refuses to start, naming what is missing, if one is not set. Setting any `CHARTER_OIDC_*` variable without the switch is also an error, so a half-configured server never starts open to everyone.

| Variable | What it is |
|---|---|
| `CHARTER_REQUIRE_AUTH` | `1`, `true` or `yes` |
| `CHARTER_OIDC_DISCOVERY_URL` | The provider's discovery address, ending `/.well-known/openid-configuration`. App ID calls it `discoveryEndpoint` in its service credentials |
| `CHARTER_OIDC_CLIENT_ID`, `CHARTER_OIDC_CLIENT_SECRET` | The application's credentials from the provider |
| `CHARTER_SECRET_KEY` | A long random string that signs the session cookie, for example `openssl rand -hex 32`. Keep it secret and keep it the same across restarts, or everyone is signed out |
| `CHARTER_ALLOWED_EMAILS` | Comma-separated e-mail addresses that may use this Charter, case-insensitive. Someone who can sign in to the provider but is not listed is refused |
| `CHARTER_ALLOWED_HOSTS` | The public host name, for example `charter.example.com` (this setting already existed) |

Hosted mode cannot be combined with `CHARTER_MEETINGS_DIR`: the meetings import reads one person's OneDrive.

## Set up App ID

1. In IBM Cloud, create an **App ID** instance (the Lite plan covers 1,000 users and events a month).
2. Add an application of type **Regular web application**. Note its `clientId`, `secret` and `discoveryEndpoint`.
3. Register the redirect address `https://<your host>/auth/callback` as a web redirect URL.
4. Under identity providers, enable **Cloud Directory** and add your testers as users. If the console lets you turn off self-sign-up, do so, so that only people you add can register. Charter's e-mail list is a second lock: it applies even if someone registers.
5. Put the values in the environment as above.

## Run it behind HTTPS

- Charter must be reached through a proxy that terminates HTTPS and sets `X-Forwarded-Proto` and `X-Forwarded-Host`. Charter trusts exactly one proxy in front of it, so never expose its port directly.
- The session cookie is `Secure`, so a plain `http://` address cannot keep a session: use HTTPS.
- A proxy health check can use `GET /healthz`, which answers `ok` without signing in.
- Run one instance (one gunicorn worker): Charter keeps file locks and background sync inside one process.

## What each person gets

Everything a person creates lives in `data/users/<id>/`, where the id is a hash of their identity, not their e-mail. A `profile.json` there records the e-mail and name for your reference. Inside is the same layout as single-user Charter: one folder per project, plus `tags.json`, `quick-links.json` (their own sidebar links, see the README) and a hidden `.imports/` folder.

- A new hosted install starts empty. Projects in the single-user `data/` folder are not shown. Bring them across with **Import** (from the macOS app) or by copying a project folder into the person's workspace.
- Removing an address from `CHARTER_ALLOWED_EMAILS` ends that person's access at their next request. Their data stays on disk until you delete their folder.
- **Sign out** ends the Charter session only. The provider may keep its own session, so signing in again can happen without a password.
- Calendar days and due dates follow the server's time zone for everyone.

## Not yet checked against the real provider

These could not be tested without an App ID instance, so check them the first time you deploy:

- that App ID returns the `email` claim for the `openid email profile` scopes (Charter falls back to the provider's userinfo address if the ID token has none);
- whether App ID's ID tokens carry `email_verified` (Charter refuses a token that says it is false, and accepts one that does not say);
- that Cloud Directory sign-up can be limited to people you invite;
- App ID's own sign-out address, if you later want Sign out to end the provider session as well.
