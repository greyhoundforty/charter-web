# Hosted mode: sign-in and a private workspace per person

Hosted mode lets several people use one Charter at a web address. They sign in through [IBM Cloud App ID](https://cloud.ibm.com/docs/appid) (or any OpenID Connect provider), and each person gets their own projects, notes, tasks, tags, documents, quick links and imports. Nobody sees anyone else's. Without the settings below, Charter behaves exactly as it does for one person.

## Turn it on

Hosted mode is on only when `CHARTER_REQUIRE_AUTH=1` (also `true`, `yes` or `on`; `0`, `false`, `no`, `off` or nothing turn it off). Then every setting below is required, and Charter refuses to start, naming what is missing, if one is not set. Anything that could leave the server open by accident is an error too, not a silent default: a switch value Charter does not understand, a misspelt setting name (`CHARTER_REQUIRE_AUTHENTICATION`), or any hosted-mode setting set without the switch.

| Variable | What it is |
|---|---|
| `CHARTER_REQUIRE_AUTH` | `1`, `true` or `yes` |
| `CHARTER_OIDC_DISCOVERY_URL` | The provider's discovery address, ending `/.well-known/openid-configuration`. App ID calls it `discoveryEndpoint` in its service credentials |
| `CHARTER_OIDC_CLIENT_ID`, `CHARTER_OIDC_CLIENT_SECRET` | The application's credentials from the provider |
| `CHARTER_SECRET_KEY` | At least 32 random characters that sign the session cookie, for example `openssl rand -hex 32` (a shorter key is refused). Keep it secret. Anyone who has it can forge a session, and changing it signs everyone out |
| `CHARTER_ALLOWED_EMAILS` | Comma-separated e-mail addresses that may use this Charter, case-insensitive, plain ASCII. Someone who can sign in to the provider but is not listed is refused |
| `CHARTER_ALLOWED_HOSTS` | The public host name, for example `charter.example.com` (this setting already existed) |

Hosted mode cannot be combined with `CHARTER_MEETINGS_DIR`: the meetings import reads one person's OneDrive.

## Set up App ID

1. In IBM Cloud, create an **App ID** instance (the Lite plan covers 1,000 users and events a month).
2. Add an application of type **Regular web application**. Note its `clientId`, `secret` and `discoveryEndpoint`.
3. Register the redirect address `https://<your host>/auth/callback` as a web redirect URL.
4. Under identity providers, enable **Cloud Directory** and add your testers as users. If the console lets you turn off self-sign-up, do so, so that only people you add can register. Charter's e-mail list is a second lock, but only as strong as the provider's proof that a person owns the address: Charter refuses a sign-in whose token says `email_verified` is anything but true, and accepts one that says nothing. So keep self-sign-up off, or make sure the provider verifies addresses.
5. Put the values in the environment as above.

## Run it behind HTTPS

- Charter must be reached through a proxy that terminates HTTPS and sets `X-Forwarded-Proto`, `X-Forwarded-Host` and `X-Forwarded-For`. The proxy must **overwrite** these headers, not pass along what a client sent: Charter trusts exactly one proxy in front of it and builds its sign-in address from them. (With nginx: `proxy_set_header X-Forwarded-Proto $scheme; proxy_set_header X-Forwarded-Host $host; proxy_set_header X-Forwarded-For $remote_addr;`.) Never expose Charter's own port.
- The session cookie is `Secure`, so a plain `http://` address cannot keep a session: use HTTPS.
- A proxy health check can use `GET /healthz`, which answers `ok` without signing in.
- Run one instance (one gunicorn worker): Charter keeps file locks and background sync inside one process.

## What each person gets

Everything a person creates lives in `data/users/<id>/`, where the id is a hash of their identity, not their e-mail. A `profile.json` there records the e-mail and name for your reference. Inside is the same layout as single-user Charter: one folder per project, plus `tags.json`, `quick-links.json` (their own sidebar links, see the README) and a hidden `.imports/` folder.

- A new hosted install starts empty. Projects in the single-user `data/` folder are not shown. Bring them across with **Import** (from the macOS app) or by copying a project folder into the person's workspace.
- Removing an address from `CHARTER_ALLOWED_EMAILS` ends that person's access at their next request. Their data stays on disk until you delete their folder.
- A session lasts 12 hours from sign-in, whatever the person does in that time. **Sign out** ends it in that browser only: a copy of the cookie keeps working until it expires. To cut someone off sooner, remove their address from `CHARTER_ALLOWED_EMAILS` (effective at their next request) or change `CHARTER_SECRET_KEY` (signs everyone out). The provider may also keep its own session, so signing in again can happen without a password.
- Calendar days and due dates follow the server's time zone for everyone.

## Not yet checked against the real provider

These could not be tested without an App ID instance, so check them the first time you deploy:

- that App ID returns an ID token with the `sub` claim, and the `email` claim for the `openid email profile` scopes (Charter requires an ID token; if it has no e-mail, Charter takes the address from the provider's user information, but only when that is for the same `sub`);
- whether App ID's ID tokens carry `email_verified` (Charter refuses a token that says it is false, and accepts one that does not say);
- that Cloud Directory sign-up can be limited to people you invite;
- App ID's own sign-out address, if you later want Sign out to end the provider session as well.
