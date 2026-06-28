import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import praw


SUBREDDIT_NAME = "qullamaggie"
DEFAULT_MIN_SCORE = 50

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


def build_reddit_client() -> praw.Reddit:
    return praw.Reddit(site_name="DEFAULT")


def submission_to_dict(submission: Any, matched_keywords: list[str]) -> dict[str, Any]:
    author = str(submission.author) if submission.author else "[deleted]"
    created_at = datetime.fromtimestamp(submission.created_utc, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return {
        "post_id": submission.id,
        "title": submission.title,
        "selftext": submission.selftext,
        "url": submission.url,
        "permalink": submission.permalink,
        "score": submission.score,
        "author": author,
        "flair": submission.link_flair_text or "",
        "comment_count": submission.num_comments,
        "created_at": created_at,
        "matched_keywords": json.dumps(matched_keywords, ensure_ascii=False),
        "fetched_at": now_iso(),
    }


def search_subreddit(reddit: praw.Reddit, min_score: int) -> list[dict[str, Any]]:
    subreddit = reddit.subreddit(SUBREDDIT_NAME)
    seen: dict[str, dict[str, Any]] = {}

    for keyword in KEYWORDS:
        for submission in subreddit.search(
            keyword, sort="relevance", time_filter="all", limit=1000
        ):
            if submission.score < min_score:
                continue
            if submission.id in seen:
                existing_kw = json.loads(seen[submission.id]["matched_keywords"])
                if keyword not in existing_kw:
                    existing_kw.append(keyword)
                    seen[submission.id]["matched_keywords"] = json.dumps(
                        existing_kw, ensure_ascii=False
                    )
            else:
                seen[submission.id] = submission_to_dict(submission, [keyword])

    return list(seen.values())


def walk_comments(comment_forest: Any, post_id: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    def recurse(comments: Any, depth: int) -> None:
        for comment in comments:
            if not hasattr(comment, "id"):
                continue
            author = str(comment.author) if comment.author else "[deleted]"
            created_at = datetime.fromtimestamp(
                comment.created_utc, tz=timezone.utc
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            results.append(
                {
                    "comment_id": comment.id,
                    "post_id": post_id,
                    "parent_id": comment.parent_id,
                    "author": author,
                    "body": comment.body,
                    "score": comment.score,
                    "depth": depth,
                    "created_at": created_at,
                    "fetched_at": now_iso(),
                }
            )
            recurse(comment.replies, depth + 1)

    recurse(comment_forest, 0)
    return results


def fetch_and_store_comments(
    submission: Any, post_id: str, conn: sqlite3.Connection
) -> int:
    submission.comments.replace_more(limit=None)
    comments = walk_comments(submission.comments, post_id)
    count = 0
    for c in comments:
        upsert_comment(conn, c)
        count += 1
    conn.commit()
    return count


def run(args: argparse.Namespace) -> int:
    db_path = Path(args.db).resolve()
    conn = init_db(db_path)
    run_id = create_run(conn)
    posts_found = 0
    comments_fetched = 0
    changed = 0

    try:
        reddit = build_reddit_client()
        print(f"[search] subreddit=r/{SUBREDDIT_NAME} min_score={args.min_score}", flush=True)
        posts = search_subreddit(reddit, min_score=args.min_score)
        posts_found = len(posts)
        print(f"[found] {posts_found} qualifying posts", flush=True)

        for index, post in enumerate(posts, start=1):
            upsert_post(conn, post)
            changed += 1
            conn.commit()

            if args.skip_comments:
                print(f"[post] {index}/{posts_found} {post['post_id']} (comments skipped)", flush=True)
                continue

            already_has_comments = conn.execute(
                "SELECT COUNT(*) FROM comments WHERE post_id = ?", (post["post_id"],)
            ).fetchone()[0]
            if already_has_comments and not args.force:
                print(f"[skip] {index}/{posts_found} {post['post_id']} already has comments", flush=True)
                continue

            print(f"[comments] {index}/{posts_found} {post['post_id']}", flush=True)
            try:
                submission = reddit.submission(id=post["post_id"])
                n = fetch_and_store_comments(submission, post["post_id"], conn)
                comments_fetched += n
            except Exception as exc:
                print(f"[warn] comments failed for {post['post_id']}: {exc}", flush=True)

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
        description="Crawl r/qullamaggie posts and comments into SQLite."
    )
    parser.add_argument("--min-score", type=int, default=DEFAULT_MIN_SCORE,
                        help=f"Minimum upvotes (default: {DEFAULT_MIN_SCORE})")
    parser.add_argument("--db", default="reddit_posts.db",
                        help="SQLite output path (default: reddit_posts.db)")
    parser.add_argument("--skip-comments", action="store_true",
                        help="Fetch posts only, skip comments")
    parser.add_argument("--force", action="store_true",
                        help="Re-fetch comments even if already stored")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
