# Support Ticket System

A modular, production-patterned backend API (with a minimal developer UI) built with **FastAPI**, **PostgreSQL (Prisma)**, and **Redis (Upstash)**. Designed to demonstrate real-world backend engineering fundamentals: connection pooling, relational modeling with B-Tree indexes, `bcrypt` + JWT authentication with live role verification, RBAC + resource ownership, Redis caching/rate-limiting, and automated `pytest` coverage.

---

## Tech Stack

- **Web Framework:** FastAPI + Uvicorn (modular `APIRouter` architecture)
- **Database:** Cloud PostgreSQL via `psycopg` (v3) + `psycopg_pool.ConnectionPool` (`dict_row`)
- **Cache & Rate Limiting:** Cloud TLS Redis (`rediss://`) via `redis-py`
- **Authentication & Security:** `bcrypt` salted password hashing, `PyJWT` (HS256), `HTTPBearer`
- **Validation:** Pydantic v2 models with field length and `Literal` constraints
- **Testing:** `pytest` + FastAPI `TestClient`

---

## System Architecture

```text
[ Browser / Minimal UI (index.html) ]
        │  HTTP + Authorization: Bearer <JWT>
        ▼
[ FastAPI App (main.py) ]
   ├── Auth & RBAC (auth.py)     ──▶ bcrypt + JWT + live DB role lookup + login rate limit
   ├── Tickets API (tickets.py)  ──▶ JOINs, pagination, ownership checks, stats cache
   └── lifespan + get_db (db.py) ──▶ borrows/returns warm Postgres connections
        │
        ├──────────────────────────────────────┐
        ▼                                      ▼
[ Upstash Redis (RAM / TLS) ]       [ Prisma PostgreSQL (Disk / ACID) ]
  • st:rate:login:{ip}    (429)       • st_users
  • st:rate:ticket:{id}   (429)       • st_tickets  (FK -> st_users)
  • st:tickets:stats      (ex=60)     • st_comments (FK -> st_tickets, st_users)
```

---

## Database Schema & Indexes (`init_db.py`)

Tables are prefixed with `st_` inside the `public` schema and created idempotently during server startup (`lifespan`):

| Table | Key Columns & Constraints | Purpose |
| :--- | :--- | :--- |
| **`st_users`** | `id` (`IDENTITY PK`), `username` (`UNIQUE NOT NULL`), `hashed_pass`, `role` (`CHECK` `'customer'` or `'agent'`, default `'customer'`) | Stores registered accounts and roles. |
| **`st_tickets`** | `id` (`IDENTITY PK`), `user_id` (`FK -> st_users.id ON DELETE CASCADE`), `title`, `description`, `priority` (`low`/`medium`/`high`), `status` (`open`/`in_progress`/`resolved`), `created_at` (`TIMESTAMPTZ`) | Stores support tickets linked to creators. |
| **`st_comments`** | `id` (`IDENTITY PK`), `ticket_id` (`FK -> st_tickets.id ON DELETE CASCADE`), `author_id` (`FK -> st_users.id ON DELETE CASCADE`), `body`, `created_at` (`TIMESTAMPTZ`) | Stores threaded replies per ticket. |

### B-Tree Indexes
Because PostgreSQL does not automatically index foreign keys or filter columns, explicit B-Tree indexes are created on:
- `idx_st_tickets_user_id` (`st_tickets.user_id`) — speeds up customer ownership queries (`WHERE user_id = %s`).
- `idx_st_tickets_status` (`st_tickets.status`) — speeds up `?status=` filtering and `GROUP BY status` aggregations.
- `idx_st_comments_ticket_id` (`st_comments.ticket_id`) — speeds up fetching comments for a ticket detail view.

---

## Security & Access Control (`auth.py` & `tickets.py`)

- **Salted Slow Hashing:** Passwords are never stored in plain text or exposed in responses; `bcrypt.gensalt()` + `bcrypt.hashpw()` is used on registration and `bcrypt.checkpw()` on login.
- **No Stale JWT Roles:** `get_current_user` decodes and verifies the JWT (`401` on invalid/expired tokens), then performs a live Primary Key lookup in `st_users` so role promotions take effect immediately without waiting for token expiry.
- **Role-Based Access Control (RBAC):** `require_agent` (`403 Forbidden`) restricts `/tickets/stats`, `PATCH /tickets/{id}/status`, and `/auth/promote` strictly to `'agent'` accounts.
- **Resource Ownership:** `_assert_ticket_access` ensures customers can only read, comment on, or delete their own tickets (`403` when targeting another customer's ticket), while agents can access all tickets.
- **UI Safety:** [index.html](file:///home/dancingracoon/Projects/fastlearn/support_tickets/index.html) escapes dynamic text with `esc()` before rendering to prevent XSS.

---

## Redis Caching & Rate Limiting

- **Cache-Aside on `GET /tickets/stats`:**
  - Checks `st:tickets:stats` in Redis first; on a **Cache Hit**, returns immediately with `"source": "redis"`.
  - On a **Cache Miss**, runs `SELECT status, COUNT(*) FROM st_tickets GROUP BY status`, caches the counts in Redis with a `60`-second TTL (`ex=60`), and returns `"source": "postgres"`.
  - **Cache Invalidation:** `redis_client.delete("st:tickets:stats")` runs after `conn.commit()` whenever a ticket is created, its status is updated, or it is deleted.
- **Sliding/Fixed-Window Rate Limiting (`INCR` + `EXPIRE`):**
  - `st:rate:login:{ip}` — max **5** login attempts per IP every **60 seconds** (`429 Too Many Requests`).
  - `st:rate:ticket:{user_id}` — max **5** new tickets per user every **60 seconds** (`429 Too Many Requests`).

---

## API Endpoints

### Auth (`/auth`)
| Method | Path | Access | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/auth/register` | Public | Register a new `'customer'` account (`201`, `400` on duplicate). |
| `POST` | `/auth/login` | Public (Rate-limited) | Verify password and return HS256 JWT (`200`, `401`, `429`). |
| `GET` | `/auth/me` | Authenticated | Return current user's live `id`, `username`, and `role`. |
| `POST` | `/auth/promote` | Agent only (`403`) | Promote a customer account to `'agent'` (`404` if missing). |

### Tickets (`/tickets`)
| Method | Path | Access | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/tickets` | Authenticated (Rate-limited) | Create a ticket (`201`) and invalidate stats cache. |
| `GET` | `/tickets/stats` | Agent only (`403`) | Get status counts (`redis` cached `60s` or `postgres`). |
| `GET` | `/tickets` | Authenticated | Paginated list (`?status=&page=1&limit=10`), joined with author username; scoped by role. |
| `GET` | `/tickets/{ticket_id}` | Owner or Agent (`403`) | Fetch ticket details + all comments joined with commenter info. |
| `POST` | `/tickets/{ticket_id}/comments` | Owner or Agent (`403`) | Add a comment (`201`). |
| `PATCH` | `/tickets/{ticket_id}/status` | Agent only (`403`) | Update ticket status (`open`, `in_progress`, `resolved`) and invalidate stats cache. |
| `DELETE` | `/tickets/{ticket_id}` | Owner or Agent (`403`) | Delete a ticket and invalidate stats cache. |

### System
| Method | Path | Access | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | Public | Serves the minimal developer UI (`index.html`). |
| `GET` | `/health` | Public | Verifies live connectivity to both PostgreSQL and Redis. |

---

## Project Structure

```text
support_tickets/
├── .env                  # Local secrets (gitignored — fill with your own URLs)
├── .env.example          # Template for required environment variables
├── .gitignore            # Excludes .env, venv/, __pycache__/, .pytest_cache/
├── pytest.ini            # Configures pythonpath = . and testpaths = tests
├── requirements.txt      # Python dependencies
├── db.py                 # Postgres ConnectionPool, Redis client, get_db()
├── init_db.py            # Idempotent table & B-Tree index creation
├── auth.py               # Registration, login, JWT, RBAC, login rate limiter
├── tickets.py            # Tickets/comments CRUD, JOINs, pagination, stats cache
├── main.py               # FastAPI app, lifespan, CORSMiddleware, /health, UI route
├── index.html            # Minimal developer UI for testing endpoints
└── tests/
    ├── conftest.py       # Session-scoped TestClient & agent_headers fixtures
    ├── test_auth.py      # Auth & 429 rate-limit tests
    ├── test_tickets.py   # CRUD, pagination, comment JOIN, & ownership 403 tests
    └── test_agent.py     # RBAC 403, triage, promotion, & Redis cache hit/miss tests
```

---

## Setup & Running Locally

### 1. Configure Environment Variables
Edit `.env` inside `support_tickets/` (see `.env.example`):
```env
DATABASE_URL="postgres://USER:PASSWORD@HOST:5432/postgres?sslmode=require"
REDIS_URL="rediss://default:PASSWORD@HOST.upstash.io:6379"
SECRET_KEY="your_long_random_secret_string"
```

### 2. Create Virtual Environment & Install Dependencies
```bash
cd support_tickets
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Run the Automated Test Suite
```bash
pytest -v
```

### 4. Start the Server
```bash
uvicorn main:app --reload
```
- **Minimal UI:** `http://127.0.0.1:8000/`
- **Interactive API Docs (Swagger):** `http://127.0.0.1:8000/docs`

### 5. Promote Your First Agent
Public registration creates `'customer'` accounts by default. After registering your first user, promote them once in PostgreSQL:
```sql
UPDATE st_users SET role = 'agent' WHERE username = 'your_username';
```
From that point on, agents can promote other users directly through the UI or `POST /auth/promote`.
