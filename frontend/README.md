# Leadger — Frontend

React + TypeScript + Vite frontend for the Leadger HR knowledge assistant. It talks to the FastAPI app in `../main.py`. The backend's business logic was not changed.

## Run locally

```bash
# 1. Backend (from the project root)
uvicorn main:app --port 8000

# 2. Frontend
cd frontend
cp .env.example .env      # optional; defaults work for local dev
npm install
npm run dev               # http://localhost:5173
```

Other scripts: `npm run typecheck` · `npm run build` (type check + production bundle in `dist/`) · `npm run preview`.

### Why requests go through `/api`

`main.py` has no CORS middleware, so a browser on another origin can't call the API directly. The Vite dev and preview servers proxy `/api/*` to `VITE_BACKEND_ORIGIN` (default `http://127.0.0.1:8000`) and strip the prefix. In production, do one of the following:

- serve `dist/` and the API behind one reverse proxy that maps `/api` to FastAPI (no backend change needed), or
- add `CORSMiddleware` to `main.py` and set `VITE_API_BASE_URL` to the API's full URL.

### Invitation links

The backend's invitation email links to `<host>/company/invite/validate?token=…`. The frontend serves its invitation page at that exact path (and at `/invite?token=…`). If the host in `app/features/invitation/routes.py` points at the frontend, invitees land straight on the sign-up form.

## Roles and screens

Access mirrors the backend guards in `app/auth/user_auth.py`. The backend stays the security boundary. The frontend only hides what a role can't use.

| Screen | Route | Admin | HR | Employee |
|---|---|:-:|:-:|:-:|
| Sign in / Register company / Accept invitation | `/sign-in`, `/register`, `/invite` | public | public | public |
| Overview (KPIs, volume, answer quality, recent activity, storage) | `/overview` | ✓ | ✓ | |
| Assistant (chat) | `/assistant` | ✓ | ✓ | ✓ (home) |
| Analytics (KPIs, volume with date range, topics, sentiment) | `/analytics` | ✓ | ✓ | |
| Documents (upload, archive, restore, delete, storage) | `/documents` | ✓ | | |
| People (list, search, filter, invite, edit, remove) | `/people` | ✓ | | |
| Company (rename, workspace IDs, storage, delete workspace) | `/settings/company` | ✓ | | |
| Profile (edit name and phone, sign out) | `/profile` | ✓ | ✓ | ✓ |

## API integration

All calls go through `src/lib/api/client.ts`. It attaches the bearer token, refreshes once on a 401 through `/refresh_token` (concurrent requests share one refresh), ends the session if the refresh fails, and turns FastAPI `detail` errors into readable messages. The endpoints live in `src/lib/api/services.ts`. Response normalizers are in `normalize.ts`, and the types in `types.ts` match the FastAPI handlers.

| Feature | Method + path |
|---|---|
| Sign in · register company · log out · refresh | `POST /signin` · `POST /signup` · `POST /logout` · `POST /refresh_token` |
| Current user | `POST /company/users/me` |
| Validate / accept invitation | `GET /company/invite/validate?token=` · `POST /signup/invited` |
| Invite · re-send pending invite | `POST /admin/invite` · `POST /company/users/invite_user` |
| List members · edit member · remove member | `GET /company/users` · `PATCH /admin/employee/{id}` · `DELETE /company/users/{id}` |
| Edit own profile | `PATCH /employee/{id}` |
| Upload · archive · unarchive · delete document | `POST /upload` · `POST /archive/{id}` · `POST /unarchive/{id}` · `POST /delete/{id}` |
| Knowledge-base storage | `GET /namespace/stats/` |
| Ask the assistant | `POST /employee/question/stream?question=&session_id=`, JSON body `{"history": [{question, answer}]}` (last 3 turns) |
| Analytics · dashboard | `GET /analysis` · `POST /analysis_dashboard` |
| Workspace ID · rename · delete company | `GET /company/company_id` · `PATCH /company/company_id/{name}` · `DELETE /delete_company` |

Not used: `GET /test-current-user` (test-only and admin-only; `/company/users/me` covers it). `PATCH /company/users/{id}/{role}` is also unused, because `PATCH /admin/employee/{id}` already updates the role along with the other fields.

## Backend limitations that shaped the UI

These were found by reading the code. Each one is handled honestly in the UI instead of being faked.

1. **No endpoint lists documents.** `get_documents()` exists in `documents_crud.py` but no route exposes it. The Documents page keeps a browser-local **upload log** (document ID, name and chunk count from each upload response, plus the result of your last archive or restore). The page says this plainly, and it lets you manage any document by pasting its ID. Adding `GET /documents` would let the page show the real list.
2. **Archived documents still inform answers.** `pinecone_query()` doesn't filter on `status`, so archiving only marks the document. The UI explains this and points to delete as the way to stop a document from being used.
3. **Archive and restore need at least 3 chunks.** `status_documents()` looks up chunk index 2, so very short documents return "Document chunk not found."
4. **The company name is never returned.** Only signup (which you submit) and rename return it. The frontend remembers it locally when you register or rename. Elsewhere it shows "Your workspace". Employees can't read company details at all.
5. **Citations name files and sections only.** Answers carry `sources` (file name and section headings of the cited chunks); the chunk text itself isn't exposed.
6. **No conversation history endpoint.** The current conversation (including its `session_id`) is kept in `sessionStorage` for the tab, so it survives navigation and reloads, and its last 3 answered turns are sent with each question so follow-ups work. **New conversation** starts a fresh session. Past sessions can't be listed.
7. **No invitation listing or status.** Pending invitations aren't shown. A repeat invite to a pending email offers **Send a new link**, which uses `/company/users/invite_user`.
8. **Analytics fail for brand-new companies.** `get_avg_response_time()` calls `round(None)` when there are no conversations, which returns a 500. The UI explains that analytics appear after the first question.
9. **Chat fails on an empty knowledge base.** `pinecone_query()` raises when there are no matches. The chat shows a retry with a hint that documents may be missing.
10. **Analytics have no server-side filters.** The date-range control only filters the daily-volume series the API already returns. Totals, topics and sentiment are all-time.
11. **Positional member rows.** `GET /company/users` returns raw `SELECT *` tuples. `toMember()` identifies fields by their shape (UUIDs, email, role, timestamp, phone), so it doesn't depend on column order.
12. **Security notes for the backend team, not changed here:** `DELETE /company/users/{id}`, `PATCH /admin/employee/{id}` and `PATCH /company/users/{id}/{role}` don't check that the target user belongs to the caller's company. `/delete_company` and `/company/company_id` return exception objects with HTTP 200 on failure. The frontend checks response bodies to catch these cases.
13. **Docs are out of date.** `docs/API.md` and `docs/ARCHITECTURE.md` describe an older `/chat` API. The code was treated as the source of truth.

## Structure

```
src/
  main.tsx, App.tsx            # providers, router, role-guarded routes
  index.css                    # design tokens (CSS variables) + base styles
  lib/
    api/                       # client.ts, services.ts, types.ts, normalize.ts
    auth/                      # tokens.ts, AuthProvider.tsx, guards.tsx
    queries.ts                 # shared TanStack Query hooks
    roles.ts                   # role model + navigation
    storage.ts                 # browser-local upload log, company name, conversation
    format.ts, validation.ts, cn.ts
  components/
    ui/                        # Button, Field/Input/Select, Dialog/ConfirmDialog, Badge, Card,
                               # Table/Pagination, Menu, Toast, Avatar, Spinner, Feedback (skeleton/empty/error/alert)
    layout/                    # AppShell (sidebar, drawer, top bar), AuthLayout, PageHeader, Logo
    charts/                    # StatTile, VolumeChart, RankedBars, SentimentBar
    assistant/                 # RichText (safe markdown subset), Confidence
    people/                    # InviteDialog, EditMemberDialog
    StorageCard.tsx
  pages/                       # auth/, admin/, Assistant.tsx, Profile.tsx, NotFound.tsx
```

## Design system

The design comes from the original Ledger prototype: IBM Plex Serif for headings, Plex Sans for UI text, Plex Mono for labels and IDs, warm paper backgrounds, and dashed "ledger rule" details. The primary color is deep navy, the accent is a restrained teal, and secondary violet is used in charts. Red is kept for destructive actions. Tokens are CSS variables in `index.css`, exposed through `tailwind.config.ts`.

- **Confidence** is shown as three plain-language levels ("Well supported", "Partly supported", "Not found in documents"). The bands are the ones the LLM prompt defines. The exact percentage is in the tooltip.
- **Charts** use one hue for magnitude. Sentiment uses a diverging pair (teal and rust, checked for colour-blind separation) with a gray neutral midpoint. Each chart has a legend or direct labels, and the daily-volume chart has a data-table view.
- **RTL-ready:** layouts use logical properties (`ps-`, `me-`, `start-`, `end-`), and directional icons flip. Setting `<html dir="rtl">` mirrors the whole shell. IBM Plex Sans Arabic is in the font stack. UI strings are English and not yet extracted for translation.
- **Accessibility:** a skip link, labelled controls, visible focus states, `aria-live` regions for toasts and chat, keyboard-operable menus and dialogs (Radix), and reduced-motion support.
