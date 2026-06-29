# qullamaggie-reddit-crawler

Crawls posts and comments from r/qullamaggie via the [Arctic Shift](https://arctic-shift.photon-reddit.com) public API, filters by keyword and upvote score, and stores everything in a local SQLite database.

No Reddit API key required.

---

## How It Works

### 1. Data Source — Arctic Shift API

The crawler does **not** use the official Reddit API. Instead it queries [Arctic Shift](https://arctic-shift.photon-reddit.com/api), a public archive that mirrors Reddit data. This means:

- No OAuth credentials or Reddit app needed
- Full-text search across the entire post history of the subreddit
- Rate limit is handled by a 0.5 s delay between every request

### 2. Keyword Search

The crawler iterates over a list of trading-related keywords and searches each one against `r/qullamaggie`:

**Strategy / Setup**
`episodic pivot`, `EP`, `parabolic`, `breakout`, `momentum`, `stage 2`, `supernovae`, `setup`, `high tight flag`

**Trade Review**
`trade review`, `recap`, `case study`, `trade log`, `what I learned`, `lessons`

For each keyword the crawler pages through results 100 posts at a time (using a `before` cursor) until the API returns fewer than 100 results.

### 3. Score Filter

Posts with an upvote score below `--min-score` (default **50**) are discarded immediately. This keeps only high-signal content.

### 4. Deduplication

Because multiple keywords can match the same post, each post is tracked in a `seen` dict keyed by `post_id`. When the same post is found again under a different keyword, that keyword is appended to the post's `matched_keywords` list rather than creating a duplicate row.

### 5. Comment Fetching

After all posts are collected and stored, the crawler fetches every comment for each post:

- Uses the Arctic Shift `/comments/search` endpoint with `link_id`
- Pages 100 comments at a time with the same `before` cursor pattern
- Computes comment **depth** from the `parent_id` chain (`t3_` prefix = top-level, `t1_` prefix = reply)
- Skips re-fetching if a post already has comments in the DB (override with `--force`)

### 6. Storage — SQLite (WAL mode)

Three tables:

| Table | What it stores |
|-------|----------------|
| `posts` | Post metadata: title, body, score, author, flair, matched keywords |
| `comments` | All comments per post: author, body, score, depth, parent |
| `crawl_runs` | One row per crawler run: start/end time, counts, status |

Both posts and comments use **upsert** (`INSERT … ON CONFLICT DO UPDATE`), so re-running the crawler refreshes scores and text without duplicating rows. `first_seen_at` is preserved across upserts.

### Flow Diagram

```
for each KEYWORD
  └─ page through Arctic Shift /posts/search (100 at a time)
       └─ score ≥ min_score?  →  add to seen dict (merge matched_keywords)

for each post in seen
  └─ upsert into posts table
  └─ already has comments? (and not --force)  →  skip
  └─ page through Arctic Shift /comments/search (100 at a time)
       └─ compute depth from parent_id chain
       └─ upsert into comments table
```

---

## Setup

```bash
pip install -r requirements.txt
```

No credentials needed — Arctic Shift is a public API.

---

## Usage

```bash
# Full run (posts + comments, score ≥ 50)
python crawler.py

# Posts only, skip fetching comments
python crawler.py --skip-comments

# Lower score threshold
python crawler.py --min-score 30

# Custom DB path
python crawler.py --db /path/to/output.db

# Re-fetch comments for all posts
python crawler.py --force
```

---

## Export to CSV

```bash
python export_csv.py
# → posts.csv and comments.csv next to the DB file
```

---

## Customise Keywords

Edit the `KEYWORDS` list at the top of `crawler.py`.

---

## Database Schema

```sql
posts (
    post_id          TEXT PRIMARY KEY,
    title            TEXT,
    selftext         TEXT,
    url              TEXT,
    permalink        TEXT,
    score            INTEGER,
    author           TEXT,
    flair            TEXT,
    comment_count    INTEGER,
    created_at       TEXT,
    matched_keywords TEXT,   -- JSON array of matched keyword strings
    first_seen_at    TEXT,
    fetched_at       TEXT
)

comments (
    comment_id  TEXT PRIMARY KEY,
    post_id     TEXT,
    parent_id   TEXT,
    author      TEXT,
    body        TEXT,
    score       INTEGER,
    depth       INTEGER,     -- 0 = top-level reply to post
    created_at  TEXT,
    fetched_at  TEXT
)

crawl_runs (
    id                  INTEGER PRIMARY KEY,
    started_at          TEXT,
    finished_at         TEXT,
    posts_found         INTEGER,
    comments_fetched    INTEGER,
    inserted_or_updated INTEGER,
    status              TEXT,    -- 'running' | 'ok' | 'error'
    message             TEXT
)
```
