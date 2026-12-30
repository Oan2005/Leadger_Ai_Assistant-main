# Deploying Leadger

How to put Leadger online on a single server with your own domain. Replace `example.com` with your
domain throughout.

## What gets deployed

Leadger is a dynamic app: it runs all the time, holds secret keys and uses a database. A static host
(Netlify, Cloudflare Pages, GitHub Pages) can't run it.

The database (Supabase), the vector store (Pinecone) and the language model (OpenRouter) are already
online services. The only thing to deploy is **one Docker container**, which serves both the website
and the API.

```
User → example.com → Cloudflare (DNS, HTTPS) → server: Caddy → Docker container (port 8080)
                                                                     ↓
                                                     Supabase · Pinecone · OpenRouter
```

**Server size:** at least 8 GB of memory, because the embedding model (bge-m3) runs inside the
container. For example, a Hetzner CX33 with Ubuntu 24.04.

## 1. Domain and Cloudflare

1. Buy a domain.
2. Add it to a free Cloudflare account (**Add a site**).
3. At the domain registrar, replace the nameservers with the two that Cloudflare gives you.

## 2. Server

Create the server with Ubuntu 24.04, and add your SSH key during setup rather than using a password.
Note its IP address.

## 3. DNS

In Cloudflare → DNS, add an **A record**:

| Name | Value | Proxy |
|---|---|---|
| `@` | the server's IP | On (orange cloud) |

Then set **SSL/TLS → Overview → Full (strict)**.

## 4. Prepare the server

```bash
ssh root@SERVER_IP
apt update && apt upgrade -y
curl -fsSL https://get.docker.com | sh
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw enable
```

## 5. Code and environment

```bash
git clone https://github.com/Oan2005/Leadger_Ai_Assistant-main.git leadger
cd leadger
nano .env
```

Copy the variables from your local `.env` (see [ENVIRONMENT.md](ENVIRONMENT.md)), and set:

```
APP_BASE_URL=https://example.com
```

Never commit `.env`.

## 6. Build and start the container

```bash
docker build -t leadger .
docker run -d --name leadger --restart unless-stopped \
  --env-file .env -p 127.0.0.1:8080:8080 leadger
```

- The first build takes roughly 20–40 minutes, because it downloads the models into the image.
- **Keep `127.0.0.1:` in the port mapping.** The container trusts the client IP reported in
  forwarded headers (`--proxy-headers --forwarded-allow-ips='*'` in the Dockerfile), which the rate
  limits use. If port 8080 were public, anyone could send a fake IP and avoid the limits. Bound to
  127.0.0.1, only Caddy on the same server can reach it.
- After a start, the app needs about 3 minutes to load the models. `docker ps` shows `healthy` when
  it is ready.

## 7. HTTPS with Caddy

Caddy forwards requests to the container and obtains and renews HTTPS certificates automatically.

```bash
apt install -y caddy
cat > /etc/caddy/Caddyfile <<'EOF'
example.com {
  reverse_proxy 127.0.0.1:8080
}
EOF
systemctl reload caddy
```

Open `https://example.com` to check.

## 8. Outside services

- **Supabase → Authentication → URL Configuration:** set **Site URL** to `https://example.com` and
  add it to **Redirect URLs**. Otherwise password-reset links point to localhost.
- **Google and Microsoft sign-in (optional, Max plan):** also add `https://example.com/auth/callback`
  to **Redirect URLs**, set up the providers and set `SSO_PROVIDERS`. Step by step in
  `docs/SSO_SETUP.md`.
- **Slack (optional, Max plan):** run `app/database/migrations/014_slack.sql`, make the Slack app and
  set the `SLACK_*` settings. Step by step in `docs/SLACK_SETUP.md`.
- **Email:** with Resend (or another provider), verify the domain by adding the DNS records it gives
  you in Cloudflare, then set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM`
  in `.env` and restart the container.

## 9. Scheduled emails

Companies on the Pro and Max plans get two kinds of automatic email:

- **Weekly HR report**, to admins and HR members: questions asked, what went unanswered, missing
  policies and open HR requests. Each company picks the day and time zone under **Company**; it goes
  out at 08:00 in that zone. Weeks with nothing to report are skipped.
- **Document review reminders**, to admins: one email 30 days before a document's review date and
  another when the date is reached. New documents get a review date one year after upload.

The container sends them itself, checking every 10 minutes, so it must stay running (the
`--restart unless-stopped` above does that). Each email is recorded in the `scheduled_emails` table
before it is sent, so a restart or a second container never sends one twice.

They need:

- the email settings from step 8 (without them nothing is sent, and the logs say so once);
- `APP_BASE_URL` set to the real domain, because the emails link back to the site;
- migration `010_scheduled_emails.sql` (see *Updating*).

To check what a company's report looks like without sending it:

```bash
docker exec leadger python scripts/send_scheduled_emails.py --preview acme --out /tmp
```

To send from cron instead of the container, set `SCHEDULED_EMAILS_ENABLED=false` and run
`python scripts/send_scheduled_emails.py` every 10–15 minutes. Anything already sent is skipped.

## Updating

```bash
cd leadger && git pull
docker build -t leadger .
docker rm -f leadger
docker run -d --name leadger --restart unless-stopped \
  --env-file .env -p 127.0.0.1:8080:8080 leadger
```

The site is unavailable for about 3 minutes while the new container loads the models, so update at a
quiet time. Code-only changes rebuild much faster than the first build.

If the update adds a file to `app/database/migrations/`, run it before starting the new container:
paste it into the Supabase **SQL Editor** and run it. Run each file once, in number order. The
project has no tool that tracks which migrations have run.

## Changing a company's plan

Each company is on the Free, Pro or Max plan (limits in `app/plans.py`). New companies start on
Free. There are no payments yet, so a plan is changed from the server:

```bash
docker exec leadger python scripts/set_plan.py --list        # every company and its plan
docker exec leadger python scripts/set_plan.py acme pro      # by namespace or company_id
```

The new limits apply to the next request. A smaller plan deletes nothing: only new questions,
uploads and invitations over its limits are refused.

## Checks

| What | Command |
|---|---|
| Container running and healthy | `docker ps` |
| App logs | `docker logs --tail 100 -f leadger` |
| API answering on the server | `curl -fsS http://127.0.0.1:8080/api/` |
| Caddy logs | `journalctl -u caddy --since "1 hour ago"` |

## Before real customers

- Move Supabase to the **Pro** plan for daily backups. Free projects pause after a week without
  activity.
- Turn on server backups at your host.
- Add a free uptime monitor (for example, UptimeRobot) that emails you when the site is down.
- Put the server in the same region as the Supabase project, or every request waits on the distance
  between them.
