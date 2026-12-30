# Single sign-on

People can sign in to MCP Central through an OpenID Connect provider. This guide uses Authentik;
other providers work the same way.

## 1. Create the provider in Authentik

Create an application with an **OAuth2/OpenID** provider and set:

| Setting | Value |
| --- | --- |
| Client type | Confidential |
| Redirect URI | Strict, `https://<your hub>/api/v1/auth/sso/callback` (shown on the Settings page) |
| Signing Key | Any certificate. Without one, MCP Central refuses the sign-in. |
| Scopes | `openid`, `profile` and `email`. Groups are part of `profile`. |

Set `SERVICE_URL` to the public address of the hub, because the redirect address is built from it.

## 2. Connect MCP Central

On **Settings → Single sign-on**, enter the issuer address
(`https://auth.example.com/application/o/<application>/`), client ID and client secret. Then choose
**Save and check**. The check tests the connection, the signing keys and the credentials without
signing anyone in.

## 3. Choose who may sign in

Only people who match a rule under **Who may sign in** can enter. A rule applies to the members of a
provider group or to one email address, and gives a role:

| | Admin | User | Viewer |
| --- | --- | --- | --- |
| See servers, groups and their logs | All | Chosen ones | Chosen ones |
| Start, stop, change description, tools and limits | All | Those marked **Edit** | No |
| API keys | All | Their own | No |
| Code, parameters, secrets, group membership, new servers, settings | Yes | No | No |

- Giving access to an MCP Central group includes every server in it, now and later.
- If several rules match, the access adds up and the highest role counts.
- Changed rules and blocks apply immediately, also to people who are signed in. Changes to someone's
  groups *in the provider* apply the next time they sign in, at most 24 hours later.
- A user's own API key stops working when they are blocked or lose access. Keys made by admins belong
  to the hub and keep working.
- Email rules only match addresses that the provider marks as verified. Authentik marks none by
  default (since 2025.10). Use groups, or turn on **Trust unverified email addresses** if people
  cannot change their own address in Authentik.

These rules cover the web UI and its API. MCP endpoints are still protected by API keys, and
`/.well-known/mcp-central.json` still lists every server without signing in.

## Turning off the admin password

Set `SSO_ONLY=true` and restart. The password form disappears, the API refuses passwords, and
sessions that were opened with the password end. API keys for MCP clients are not affected.

Test single sign-on with an admin account first, or configure everything in the environment:

```env
SSO_ONLY=true
SSO_ISSUER_URL=https://auth.example.com/application/o/mcp-central/
SSO_CLIENT_ID=...
SSO_CLIENT_SECRET=...
SSO_ADMIN_GROUPS=mcp-admins
```

These values take precedence over the Settings page, where they appear as read-only. Members of
`SSO_ADMIN_GROUPS` (comma-separated) are always admins, so nobody can remove the last way in.

## If you cannot sign in

The **Logs** page and the container's log say why someone was refused, including the groups that the
provider sent. If single sign-on is the only way in and it is broken, remove `SSO_ONLY`, restart, and
sign in with the admin password. Changing `SECRET_KEY` makes the saved client secret unreadable, so
enter it again afterwards.
