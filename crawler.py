import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests


SUBREDDIT_NAME = "qullamaggie"
DEFAULT_MIN_SCORE = 50
ARCTIC_BASE = "https://arctic-shift.photon-reddit.com/api"
REQUEST_DELAY = 0.5  # seconds between API calls

KEYWORDS = [
    # Strategy / Setup
    "episodic pivot",
    "EP",
    "parabolic",
    "breakout",
    "momentum",
    "stage 2",
    "supernovae",
    "setup",
    "high tight flag",
    # Trade Review
    "trade review",
    "recap",
    "case study",
    "trade log",
    "what I learned",
    "lessons",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "reddit-crawler/2.0 (arctic-shift)"})
    return session


# ── DB layer ──────────────────────────────────────────────────────────────────

def init_db(db_path: Path) -> sqlite3.Connection:
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS posts (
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
            matched_keywords TEXT NOT NULL DEFAULT '[]',
            first_seen_at    TEXT NOT NULL,
            fetched_at       TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS comments (
            comment_id  TEXT PRIMARY KEY,
            post_id     TEXT NOT NULL,
            parent_id   TEXT,
            author      TEXT,
            body        TEXT,
            score       INTEGER,
            depth       INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT,
            fetched_at  TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_comments_post_id ON comments(post_id);

        CREATE TABLE IF NOT EXISTS crawl_runs (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at          TEXT NOT NULL,
            finished_at         TEXT,
            posts_found         INTEGER NOT NULL DEFAULT 0,
            comments_fetched    INTEGER NOT NULL DEFAULT 0,
            inserted_or_updated INTEGER NOT NULL DEFAULT 0,
            status              TEXT NOT NULL,
            message             TEXT
        );
    """)
    conn.commit()
    return conn


def upsert_post(conn: sqlite3.Connection, post: dict[str, Any]) -> bool:
    existing = conn.execute(
        "SELECT first_seen_at FROM posts WHERE post_id = ?", (post["post_id"],)
    ).fetchone()
    first_seen_at = existing[0] if existing else (post.get("first_seen_at") or now_iso())

    conn.execute(
        """
        INSERT INTO posts (
            post_id, title, selftext, url, permalink, score, author, flair,
            comment_count, created_at, matched_keywords, first_seen_at, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(post_id) DO UPDATE SET
            title            = excluded.title,
            selftext         = excluded.selftext,
            url              = excluded.url,
            permalink        = excluded.permalink,
            score            = excluded.score,
            author           = excluded.author,
            flair            = excluded.flair,
            comment_count    = excluded.comment_count,
            created_at       = excluded.created_at,
            matched_keywords = excluded.matched_keywords,
            fetched_at       = excluded.fetched_at
        """,
        (
            post["post_id"],
            post.get("title", ""),
            post.get("selftext", ""),
            post.get("url", ""),
            post.get("permalink", ""),
            post.get("score"),
            post.get("author", ""),
            post.get("flair", ""),
            post.get("comment_count"),
            post.get("created_at", ""),
            post.get("matched_keywords", "[]"),
            first_seen_at,
            post.get("fetched_at") or now_iso(),
        ),
    )
    return existing is None


def upsert_comment(conn: sqlite3.Connection, comment: dict[str, Any]) -> bool:
    existing = conn.execute(
        "SELECT comment_id FROM comments WHERE comment_id = ?", (comment["comment_id"],)
    ).fetchone()
    conn.execute(
        """
        INSERT INTO comments (
            comment_id, post_id, parent_id, author, body, score, depth, created_at, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(comment_id) DO UPDATE SET
            score      = excluded.score,
            body       = excluded.body,
            fetched_at = excluded.fetched_at
        """,
        (
            comment["comment_id"],
            comment["post_id"],
            comment.get("parent_id", ""),
            comment.get("author", ""),
            comment.get("body", ""),
            comment.get("score"),
            comment.get("depth", 0),
            comment.get("created_at", ""),
            comment.get("fetched_at") or now_iso(),
        ),
    )
    return existing is None


def create_run(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "INSERT INTO crawl_runs (started_at, status) VALUES (?, ?)",
        (now_iso(), "running"),
    )
    conn.commit()
    return int(cur.lastrowid)


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    posts_found: int,
    comments_fetched: int,
    inserted_or_updated: int,
    message: str = "",
) -> None:
    conn.execute(
        """
        UPDATE crawl_runs
        SET finished_at = ?, status = ?, posts_found = ?,
            comments_fetched = ?, inserted_or_updated = ?, message = ?
        WHERE id = ?
        """,
        (now_iso(), status, posts_found, comments_fetched, inserted_or_updated, message, run_id),
    )
    conn.commit()


# ── Arctic Shift layer ────────────────────────────────────────────────────────

def _api_get(session: requests.Session, url: str, params: dict[str, str], retries: int = 2) -> Any:
    for attempt in range(retries + 1):
        try:
            response = session.get(url, params=params, timeout=60)
            response.raise_for_status()
            time.sleep(REQUEST_DELAY)
            return response.json()
        except requests.Timeout:
            if attempt < retries:
                time.sleep(5)
                continue
            raise


def post_from_json(data: dict[str, Any], matched_keywords: list[str]) -> dict[str, Any]:
    author = data.get("author") or "[deleted]"
    created_at = datetime.fromtimestamp(data["created_utc"], tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "post_id": data["id"],
        "title": data.get("title", ""),
        "selftext": data.get("selftext", ""),
        "url": data.get("url", ""),
        "permalink": data.get("permalink", ""),
        "score": data.get("score", 0),
        "author": author,
        "flair": data.get("link_flair_text") or "",
        "comment_count": data.get("num_comments", 0),
        "created_at": created_at,
        "matched_keywords": json.dumps(matched_keywords, ensure_ascii=False),
        "fetched_at": now_iso(),
    }


def search_subreddit(session: requests.Session, min_score: int) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    url = f"{ARCTIC_BASE}/posts/search"

    for keyword in KEYWORDS:
        before = ""
        print(f"[keyword] 搜尋: {keyword}", flush=True)
        try:
            while True:
                params: dict[str, str] = {
                    "subreddit": SUBREDDIT_NAME,
                    "query": keyword,
                    "limit": "100",
                }
                if before:
                    params["before"] = before

                data = _api_get(session, url, params)
                posts = data.get("data") or []

                if not posts:
                    break

                for post_data in posts:
                    if post_data.get("score", 0) < min_score:
                        continue
                    post_id = post_data["id"]
                    if post_id in seen:
                        existing_kw = json.loads(seen[post_id]["matched_keywords"])
                        if keyword not in existing_kw:
                            existing_kw.append(keyword)
                            seen[post_id]["matched_keywords"] = json.dumps(
                                existing_kw, ensure_ascii=False
                            )
                    else:
                        seen[post_id] = post_from_json(post_data, [keyword])

                if len(posts) < 100:
                    break
                before = str(posts[-1]["created_utc"])
        except Exception as exc:
            print(f"[warn] 關鍵字 '{keyword}' 爬取失敗: {exc}", flush=True)

    return list(seen.values())


def walk_comments(children: list[dict], post_id: str, depth: int = 0) -> list[dict[str, Any]]:
    """Walk Reddit native nested comment tree (kept for test compatibility)."""
    results: list[dict[str, Any]] = []
    for child in children:
        if child.get("kind") != "t1":
            continue
        data = child["data"]
        author = data.get("author") or "[deleted]"
        created_at = datetime.fromtimestamp(data["created_utc"], tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        results.append({
            "comment_id": data["id"],
            "post_id": post_id,
            "parent_id": data.get("parent_id", ""),
            "author": author,
            "body": data.get("body", ""),
            "score": data.get("score", 0),
            "depth": depth,
            "created_at": created_at,
            "fetched_at": now_iso(),
        })
        replies = data.get("replies")
        if isinstance(replies, dict):
            nested = replies.get("data", {}).get("children", [])
            results.extend(walk_comments(nested, post_id, depth + 1))
    return results


def _flat_comments_to_rows(flat: list[dict], post_id: str) -> list[dict[str, Any]]:
    """Convert Arctic Shift flat comment list to DB rows, computing depth from parent chain."""
    depth_map: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for c in flat:
        cid = c.get("id", "")
        parent_id = c.get("parent_id", "")
        if parent_id.startswith("t3_"):
            depth = 0
        else:
            parent_cid = parent_id[3:] if parent_id.startswith("t1_") else ""
            depth = depth_map.get(parent_cid, 0) + 1
        depth_map[cid] = depth

        author = c.get("author") or "[deleted]"
        created_at = datetime.fromtimestamp(c["created_utc"], tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        rows.append({
            "comment_id": cid,
            "post_id": post_id,
            "parent_id": parent_id,
            "author": author,
            "body": c.get("body", ""),
            "score": c.get("score", 0),
            "depth": depth,
            "created_at": created_at,
            "fetched_at": now_iso(),
        })
    return rows


def fetch_and_store_comments(
    session: requests.Session, post_id: str, conn: sqlite3.Connection
) -> int:
    url = f"{ARCTIC_BASE}/comments/search"
    before = ""
    total = 0
    while True:
        params: dict[str, str] = {"link_id": post_id, "limit": "100"}
        if before:
            params["before"] = before
        data = _api_get(session, url, params)
        flat = data.get("data") or []
        if not flat:
            break
        rows = _flat_comments_to_rows(flat, post_id)
        for row in rows:
            upsert_comment(conn, row)
        total += len(rows)
        conn.commit()
        if len(flat) < 100:
            break
        before = str(flat[-1]["created_utc"])
    return total


# ── Main ──────────────────────────────────────────────────────────────────────

def run(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve()
    conn = init_db(db_path)
    run_id = create_run(conn)
    posts_found = 0
    comments_fetched = 0
    changed = 0

    try:
        session = make_session()

        print(f"[search] subreddit=r/{SUBREDDIT_NAME} min_score={args.min_score}", flush=True)
        posts = search_subreddit(session, min_score=args.min_score)
        posts_found = len(posts)
        print(f"[found] {posts_found} 篇符合條件的貼文", flush=True)

        for index, post in enumerate(posts, start=1):
            upsert_post(conn, post)
            changed += 1
            conn.commit()

            if args.skip_comments:
                print(f"[post] {index}/{posts_found} {post['post_id']} (跳過留言)", flush=True)
                continue

            already_has_comments = conn.execute(
                "SELECT COUNT(*) FROM comments WHERE post_id = ?", (post["post_id"],)
            ).fetchone()[0]
            if already_has_comments and not args.force:
                print(f"[skip] {index}/{posts_found} {post['post_id']} 已有留言", flush=True)
                continue

            print(f"[comments] {index}/{posts_found} {post['post_id']}", flush=True)
            try:
                n = fetch_and_store_comments(session, post["post_id"], conn)
                comments_fetched += n
            except Exception as exc:
                print(f"[warn] 留言爬取失敗 {post['post_id']}: {exc}", flush=True)

        finish_run(
            conn,
            run_id,
            status="ok",
            posts_found=posts_found,
            comments_fetched=comments_fetched,
            inserted_or_updated=changed,
            message=f"db={db_path}",
        )
        print(
            f"[done] posts={posts_found} comments={comments_fetched} inserted={changed} db={db_path}",
            flush=True,
        )
        return 0

    except Exception as exc:
        finish_run(
            conn,
            run_id,
            status="error",
            posts_found=posts_found,
            comments_fetched=comments_fetched,
            inserted_or_updated=changed,
            message=str(exc),
        )
        print(f"[error] {exc}", file=sys.stderr, flush=True)
        return 1

    finally:
        conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Crawl r/qullamaggie posts and comments into SQLite via Arctic Shift."
    )
    parser.add_argument("--min-score", type=int, default=DEFAULT_MIN_SCORE,
                        help=f"最低 upvotes (default: {DEFAULT_MIN_SCORE})")
    parser.add_argument("--db", default="reddit_posts.db",
                        help="SQLite 輸出路徑 (default: reddit_posts.db)")
    parser.add_argument("--skip-comments", action="store_true",
                        help="只爬貼文，跳過留言")
    parser.add_argument("--force", action="store_true",
                        help="強制重新爬留言")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
