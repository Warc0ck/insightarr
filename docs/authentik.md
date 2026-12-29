# Sign in with Authentik

Insightarr 0.8.1 supports one optional OpenID Connect (OIDC) provider. Authentik checks the person's identity and any MFA requirements. Insightarr controls access to the dashboard. Local sign-in remains available. Keep a working local administrator account and a separate signed-in window throughout setup.

If the provider or services change while you edit a grant, choose **Review changes**. Compare service IDs, acknowledge changes to the saved provider if prompted and select **Continue editing**. Review the draft, repeat **Test** and **Test Sign-In**, then save explicitly. Keep the local administrator available throughout.

## Before you start

- Open Insightarr at its final HTTPS address, for example `https://insightarr.example.com`. Use the site root. Enable secure cookies with `INSIGHTARR_SECURE_COOKIE=true` when deploying behind a trusted HTTPS proxy. Protect both the browser connection and the route from the proxy to the container. When upgrading an earlier copy, verify HTTPS first, update the Compose file and recreate only Insightarr in a safe maintenance window. Editing the environment file alone will not override a literal Compose value. Reopen the HTTPS address and sign in again after the restart.
- Sign in to Insightarr as a local administrator. Open the Authentik Admin interface in another tab. The browser and Insightarr container must both reach the Authentik HTTPS address and trust its certificate. For a private CA, install the trusted certificate chain in the container's trust bundle or mount a read-only bundle and set `SSL_CERT_FILE`.
- Exclude authorization headers, cookies, query strings and request bodies from proxy and application access logs. The callback query contains a temporary code. Never paste secrets into support messages or screenshots.
- Use Authentik’s OAuth2/OIDC provider directly. No Authentik proxy outpost, ForwardAuth integration or Authentik administrative API token is required. A proxy sign-in wall in front of Insightarr could block local recovery and server-to-server logout.

## 1. Create the application

![Copy the redirect and logout addresses from Create Application](screenshots/authentik081-step1.png)

[Open full-size image](screenshots/authentik081-step1.png)

1. In Insightarr, go to **Settings → Authentication → Authentik → Setup**. Check **Insightarr URL**. If it differs from the HTTPS address in your browser, reopen Insightarr at the correct address.
2. In Authentik, open **Applications → Applications → New Application**. Some releases call this action **Create with Provider**. Set **Name** to `Insightarr`, **Slug** to `insightarr` and **Launch URL** to your Insightarr HTTPS address. Choose **OAuth2/OIDC**.
3. Choose the appropriate authorization flow. For a trusted application, Authentik's `default-provider-authorization-implicit-consent` skips the separate consent screen. Use an explicit consent flow if required. Leave the authentication flow at your existing sign-in and MFA policy.
4. Configure the provider using the settings below. Use **Copy** in Insightarr to transfer the exact URLs. Record **Client ID** and **Client Secret** privately. Finish with **Create Application**.

- **Client type**

  Confidential

- **Grant type**

  Authorization Code with PKCE S256 support

- **Redirect URI**

  Strict, Authorization, e.g. `https://insightarr.example.com/api/auth/oidc/callback`

- **Signing key**

  RSA signing key for RS256 or EC P-256 for ES256

- **Scope mappings**

  `openid` and `profile`

- **Issuer mode**

  Default per-application issuer

- **Logout method**

  Back-channel, if the provider can reach Insightarr directly

- **Logout URI**

  e.g. `https://insightarr.example.com/api/auth/oidc/logout`

5. Limit access in Authentik. Create a group such as `insightarr-users` and add the intended users. Open **Applications → Applications → Insightarr → Policy / Group / User Bindings → Create or bind**. Bind the group and save. An application without bindings normally admits all Authentik users. Include your test user before continuing.

See [Authentik’s provider guide](https://docs.goauthentik.io/add-secure-apps/providers/oauth2/create-oauth2-provider/) and [application bindings](https://docs.goauthentik.io/add-secure-apps/applications/manage_apps/).

## 2. Connect the provider

![Connect Provider with an example hostname and empty credential fields](screenshots/authentik081-step2.png)

[Open full-size image](screenshots/authentik081-step2.png)

1. Return to Insightarr and select **Next**. Enter **Authentik URL**, for example `https://auth.example.com`. Keep **Application Slug** as `insightarr` unless you changed it in step 1.
2. Verify the generated issuer. For this example it is `https://auth.example.com/application/o/insightarr/`. Enter **Client ID** and **Client Secret**.
3. Select **Test**. Insightarr checks discovery and signing keys without saving the draft. The later sign-in checks the credentials and redirect. Select **Next** after a successful test.

For another compatible provider, choose **Generic OpenID Connect → Setup** and supply the exact issuer URL including its final slash when applicable. Insightarr uses discovery under that issuer. All discovered endpoints must share the issuer’s HTTPS origin. The client must support `client_secret_basic` or `client_secret_post`. No refresh token is requested.

## 3. Choose who can sign in

![Configure Access with approval, Viewer and an empty service selection](screenshots/authentik081-step3.png)

[Open full-size image](screenshots/authentik081-step3.png)

Choose an **Account Creation** policy.

- **Require administrator approval**

  New users receive a disabled external account. Review each request under **Settings → Users** and select **Enable** only after checking the person and access.

- **Automatically create users**

  New users accepted by the provider receive the configured role and service selection on first sign-in.

- **Existing linked accounts only**

  Unrecognized identities cannot create accounts. Existing identities can still sign in while enabled.

The default for new accounts is **Viewer** with no services. Select individual instances or explicitly allow all current and future services. A name from the provider is only a display hint. The account receives a separate generated username. The identity link uses the issuer and subject together. Insightarr never merges accounts automatically by name or email.

For an existing local account, enable the provider first. **Before signing in externally**, sign in locally, open **My Account → Authentication Methods**, enter the local password and select **Connect**. Authenticate as the intended person in the new tab. Connecting an account requests fresh authentication. Authentik 2026.11.1 may ask you to sign in twice when starting without a provider session. A linked local account retains its local role, service access and password. To remove the link, sign in locally and confirm **Disconnect** with the current password. If the identity already created a separate external account, do not delete it until you have reviewed its subscriptions and personal data.

### Optional group mapping

1. Select **Add Mapping** for each group. Enter the exact group name delivered in the `groups` claim, select its role and choose the services. A **Custom** role starts without extra permissions. Administrator access requires explicit confirmation and includes all services.
2. Use non-overlapping groups. Exactly one mapped group must match at each provider sign-in, including attempts to connect a local account. Missing or conflicting memberships deny access. A linked local account keeps its own grants. External accounts receive their mapped role and services at sign-in. Mapping replaces additional permission grants. Removing all mappings disables external accounts for review.
3. Select **Make external sign-in the primary button** if desired. Local recovery stays visible. Select **Next**.

Without mappings, default grants apply to new accounts. Manage existing accounts separately under **Settings → Users**. Disabling an account prevents sign-in. Deleting it also removes the link, so a later attempt can create a new account if the creation policy permits it.

## 4. Test and enable

![Time remaining while waiting for verification](screenshots/authentik082-waiting.png)

[Open full-size image](screenshots/authentik082-waiting.png)

1. Select **Test Sign-In**. Allow the new tab and authenticate with an allowed account. Approve access if prompted. Wait for **Verification complete** before closing that tab and returning to Insightarr. Testing leaves accounts, permissions and your administrator session unchanged.
2. Select **Save & Enable** before the timer expires. In 0.8.2, **Waiting for verification** and **Identity verified** show the time left in the same five-minute window. Switching tabs or completing verification does not restart it. If time runs out, select **Test Sign-In** again without closing the form. Saving replaces any previous provider and ends existing external sessions.
3. Keep the local administrator window open. Connect any existing local accounts as described above. Open a separate private browser window, select **Sign in with Authentik**, and verify the role and visible services. With approval enabled, review the new disabled external account before retrying.
4. Test a denied user and verify that the local administrator still works. If using back-channel logout, terminate the test session in Authentik and check that Insightarr requires sign-in again.

## Sessions, privacy and recovery

**Sign Out** closes the current Insightarr session. It leaves Authentik signed in. On a shared device, also sign out of Authentik and close the browser. A valid signed back-channel logout ends matching external sessions. Keep that HTTPS endpoint reachable from the provider. Insightarr verifies logout against the signing keys from the latest successful external sign-in.

Group membership is checked on provider sign-in. A provider-side group change alone may leave existing access in effect until the next sign-in or the 12-hour session limit. For immediate withdrawal, disable the account in **Settings → Users** and revoke provider access. External-only account deliveries require a live external session within the last 12 hours and a fresh sign-in after changes to the account or its assigned destinations. Ending the last external session or restarting Insightarr stops those deliveries until the next successful sign-in. Local administrator access does not require the provider.

Select **Disable → Confirm Disable** in **Settings → Authentication** to stop external sign-in, end external sessions and keep the saved configuration. On the Docker host in the Compose project directory, an administrator can also use the private maintenance command.

```sh
docker compose exec \
  insightarr python \
  -m app.setup disable-oidc
```

Sign in locally, correct the settings, repeat **Test** and **Test Sign-In**, then enable again. Provider settings including the client secret are encrypted with the volume key. Preserve the [database and matching key](backup-restore.md) together. After a restore, review account states, provider configuration, client credentials and outstanding deliveries before restoring connectivity.

## Troubleshooting

- **Provider unreachable**

  Check DNS, routing, HTTPS trust and the host clock from the container. Avoid login challenges on discovery and signing key endpoints.

- **Discovery or issuer error**

  Check the slug, trailing slash and per-application issuer. The issuer must match the value returned by discovery exactly.

- **Redirect rejected**

  Compare the exact scheme, hostname, port and path against **Copy Redirect URI**. Use **Strict**.

- **Authentik opens its application dashboard while Insightarr keeps waiting**

  Check that the correct account is signed in to Authentik. If switching accounts interrupted authorization, leave the allowed account signed in. Return to the original wizard and select **Test Sign-In** when available. Opening the application tile does not complete the pending test.

- **Code exchange failed**

  Check the confidential client, its secret and Authorization Code grant. Re-enter the secret after changing the issuer, client or address.

- **Identity verification failed**

  Check the signing key, supported algorithm, audience and time synchronization. Start a fresh test in one tab.

- **No matching group**

  Verify the profile scope and exact group names. Ensure exactly one mapped group matches.

- **Sign-in pending**

  Review the disabled external account under **Settings → Users**.

- **Local access works but external sign-in fails**

  Keep the local recovery window open. Check provider availability and repeat the wizard tests before saving.
