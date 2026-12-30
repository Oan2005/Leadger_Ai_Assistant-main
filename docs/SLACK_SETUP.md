# Slack (Max plan)

Employees ask the assistant in a private message to the Leadger app in their company's Slack. They get
the same answers as on the website, from the documents each of them may see, and HR sees the questions
in the same pages.

Whoever runs the Leadger server makes **one** Slack app (steps 1 to 4). Each company's admin then
connects their own Slack workspace to it with a button (step 5).

## 1. Prepare the server

- Run `app/database/migrations/014_slack.sql` on the database.
- Slack must be able to reach the server: `APP_BASE_URL` has to be a public `https://` address.
  `localhost` doesn't work; for a test on your own computer, use a tunnel such as ngrok and set
  `APP_BASE_URL` to its address.

## 2. Make the Slack app

At https://api.slack.com/apps choose **Create New App**, then **From a manifest**, pick your workspace
and paste this. Replace `https://YOUR-ADDRESS` in both places with `APP_BASE_URL`.

```yaml
display_information:
  name: Leadger
  description: Ask your company's HR assistant
features:
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: Leadger
    always_online: true
oauth_config:
  redirect_urls:
    - https://YOUR-ADDRESS/settings/slack
  scopes:
    bot:
      - app_mentions:read
      - chat:write
      - im:history
      - users:read
      - users:read.email
settings:
  event_subscriptions:
    request_url: https://YOUR-ADDRESS/api/slack/events
    bot_events:
      - app_mention
      - app_uninstalled
      - message.im
      - tokens_revoked
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
```

Slack checks the `request_url` by calling it, which only succeeds after step 3. If it shows as not
verified, finish step 3 and press **Retry** under **Event Subscriptions**.

## 3. Add the settings

From the app's **Basic Information** page, copy the three values into the server's settings, and make
a key for `SLACK_TOKEN_KEY`:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```
SLACK_CLIENT_ID=...
SLACK_CLIENT_SECRET=...
SLACK_SIGNING_SECRET=...
SLACK_TOKEN_KEY=...
```

Restart the server. These are secrets: never commit them.

## 4. Let other companies install it

A new Slack app can only be installed in the workspace that made it. For other companies, open
**Manage Distribution** and activate public distribution. (Being listed in Slack's Marketplace is
separate, needs Slack's review, and isn't required. Check Slack's current limits for unlisted apps.)

## 5. Connect a company

As an admin on the Max plan: **Company** → **Slack** → **Connect Slack**, then approve in Slack. Some
workspaces only let their own admins approve apps.

To ask, an employee opens **Apps** → **Leadger** in Slack and writes a message.

## How people are recognised

By the email address on their Slack profile. It must be confirmed in Slack and be the same as their
Leadger email. People from other workspaces, bots, and anyone who isn't a member get no answers.

By connecting Slack, a company trusts it to say who its people are. Someone who manages the Slack
workspace may be able to change the email on another person's profile. This also means that a company
that requires Google or Microsoft sign-in on the website relies on Slack's own sign-in here.

Leadger answers only in private messages. In a channel, mentioning it shows a note to that person alone,
because an answer can come from a document that others there aren't allowed to see. Questions and
answers in Slack are also stored by Slack, under that company's own Slack settings.

## If something doesn't work

| What you see | Why |
| --- | --- |
| "Slack isn't set up on this Leadger server yet" | One of the four settings is missing, or `SLACK_TOKEN_KEY` isn't a valid key (the log says so). |
| Slack: "Your URL didn't respond with the value of the challenge parameter" | `SLACK_SIGNING_SECRET` is wrong or the server wasn't restarted, or the address isn't reachable. |
| Slack: "redirect_uri did not match any configured URIs" | The redirect URL in the Slack app isn't exactly `APP_BASE_URL` + `/settings/slack`. |
| Slack: "Sending messages to this app has been turned off" | Turn on the Messages tab under **App Home** and allow messages from it. |
| "I can't match you to a Leadger account" | The person's Slack email isn't confirmed or isn't their Leadger email. |
| No reply at all | The workspace isn't connected, `message.im` isn't subscribed, or the log shows "SLACK_TOKEN_KEY can't read the stored token": connect again. |
