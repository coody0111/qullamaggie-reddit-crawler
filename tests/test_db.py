import sqlite3
from pathlib import Path
from unittest.mock import patch
import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from crawler import init_db, upsert_post, upsert_comment, create_run, finish_run, now_iso


@pytest.fixture
def conn():
    c = init_db(Path(":memory:"))
    yield c
    c.close()


def make_post(post_id="abc123"):
    return {
        "post_id": post_id,
        "title": "Episodic pivot setup",
        "selftext": "Great EP today on XYZ",
        "url": "https://reddit.com/r/qullamaggie/comments/abc123/",
        "permalink": "/r/qullamaggie/comments/abc123/episodic_pivot/",
        "score": 120,
        "author": "trader_joe",
        "flair": "Setup",
        "comment_count": 15,
        "created_at": "2024-01-15T10:00:00Z",
        "matched_keywords": '["episodic pivot", "EP"]',
        "fetched_at": "2024-01-15T12:00:00Z",
    }


def make_comment(comment_id="c1", post_id="abc123"):
    return {
        "comment_id": comment_id,
        "post_id": post_id,
        "parent_id": "t3_abc123",
        "author": "user1",
        "body": "Great setup, thanks!",
        "score": 5,
        "depth": 0,
        "created_at": "2024-01-15T10:30:00Z",
        "fetched_at": "2024-01-15T12:00:00Z",
    }


def test_upsert_post_new(conn):
    is_new = upsert_post(conn, make_post())
    assert is_new is True
    row = conn.execute("SELECT title, score FROM posts WHERE post_id = 'abc123'").fetchone()
    assert row == ("Episodic pivot setup", 120)


def test_upsert_post_update(conn):
    upsert_post(conn, make_post())
    updated = make_post()
    updated["score"] = 200
    is_new = upsert_post(conn, updated)
    assert is_new is False
    row = conn.execute("SELECT score FROM posts WHERE post_id = 'abc123'").fetchone()
    assert row[0] == 200


def test_upsert_post_preserves_first_seen_at(conn):
    p = make_post()
    p["first_seen_at"] = "2024-01-01T00:00:00Z"
    upsert_post(conn, p)
    p2 = make_post()
    p2["first_seen_at"] = "2024-06-01T00:00:00Z"
    upsert_post(conn, p2)
    row = conn.execute("SELECT first_seen_at FROM posts WHERE post_id = 'abc123'").fetchone()
    assert row[0] == "2024-01-01T00:00:00Z"


def test_upsert_comment_new(conn):
    upsert_post(conn, make_post())
    is_new = upsert_comment(conn, make_comment())
    assert is_new is True
    row = conn.execute("SELECT body FROM comments WHERE comment_id = 'c1'").fetchone()
    assert row[0] == "Great setup, thanks!"


def test_upsert_comment_update(conn):
    upsert_post(conn, make_post())
    upsert_comment(conn, make_comment())
    updated = make_comment()
    updated["score"] = 50
    is_new = upsert_comment(conn, updated)
    assert is_new is False
    row = conn.execute("SELECT score FROM comments WHERE comment_id = 'c1'").fetchone()
    assert row[0] == 50


def test_crawl_run_lifecycle(conn):
    run_id = create_run(conn)
    assert isinstance(run_id, int)
    finish_run(conn, run_id, status="ok", posts_found=10, comments_fetched=50,
               inserted_or_updated=8, message="")
    row = conn.execute("SELECT status, posts_found FROM crawl_runs WHERE id = ?", (run_id,)).fetchone()
    assert row == ("ok", 10)


def test_now_iso_format():
    ts = now_iso()
    assert "T" in ts
    assert len(ts) >= 19
