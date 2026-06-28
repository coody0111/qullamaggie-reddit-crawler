import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from crawler import post_from_json, search_subreddit, walk_comments


def make_post_data(
    id="abc123",
    title="Episodic pivot trade review",
    selftext="Great EP setup today",
    url="https://reddit.com/r/qullamaggie/comments/abc123/",
    permalink="/r/qullamaggie/comments/abc123/",
    score=120,
    author="trader_joe",
    flair="Setup",
    num_comments=5,
    created_utc=1705312800.0,
):
    return {
        "id": id,
        "title": title,
        "selftext": selftext,
        "url": url,
        "permalink": permalink,
        "score": score,
        "author": author,
        "link_flair_text": flair,
        "num_comments": num_comments,
        "created_utc": created_utc,
    }


def make_comment_child(id, body, score, parent_id="t3_abc123", created_utc=1705316400.0, replies=None):
    data = {
        "id": id,
        "body": body,
        "score": score,
        "parent_id": parent_id,
        "author": "user1",
        "created_utc": created_utc,
        "replies": replies if replies is not None else "",
    }
    return {"kind": "t1", "data": data}


def make_more_child():
    return {"kind": "more", "data": {"children": []}}


# --- post_from_json tests ---

def test_post_from_json_fields():
    data = make_post_data()
    result = post_from_json(data, ["episodic pivot", "EP"])
    assert result["post_id"] == "abc123"
    assert result["title"] == "Episodic pivot trade review"
    assert result["score"] == 120
    assert result["author"] == "trader_joe"
    assert result["flair"] == "Setup"
    assert result["comment_count"] == 5
    assert "episodic pivot" in json.loads(result["matched_keywords"])
    assert "EP" in json.loads(result["matched_keywords"])


def test_post_from_json_deleted_author():
    data = make_post_data()
    data["author"] = None
    result = post_from_json(data, [])
    assert result["author"] == "[deleted]"


def test_post_from_json_created_at_iso():
    data = make_post_data(created_utc=0.0)
    result = post_from_json(data, [])
    assert result["created_at"] == "1970-01-01T00:00:00Z"


# --- search_subreddit tests ---

def _make_search_response(posts, after=None):
    return {
        "data": {
            "children": [{"kind": "t3", "data": p} for p in posts],
            "after": after,
        }
    }


def test_search_subreddit_filters_by_score():
    session = MagicMock()
    low = make_post_data(id="low", score=30)
    high = make_post_data(id="high", score=100)
    session.get.return_value.json.return_value = _make_search_response([low, high])
    session.get.return_value.raise_for_status = MagicMock()

    with patch("crawler.KEYWORDS", ["episodic pivot"]), patch("crawler.time.sleep"):
        results = search_subreddit(session, min_score=50)

    post_ids = [r["post_id"] for r in results]
    assert "high" in post_ids
    assert "low" not in post_ids


def test_search_subreddit_deduplicates():
    session = MagicMock()
    sub = make_post_data(id="dup123", score=80)
    session.get.return_value.json.return_value = _make_search_response([sub])
    session.get.return_value.raise_for_status = MagicMock()

    with patch("crawler.KEYWORDS", ["episodic pivot", "EP"]), patch("crawler.time.sleep"):
        results = search_subreddit(session, min_score=50)

    assert len(results) == 1
    keywords = json.loads(results[0]["matched_keywords"])
    assert "episodic pivot" in keywords
    assert "EP" in keywords


def test_search_subreddit_empty():
    session = MagicMock()
    session.get.return_value.json.return_value = _make_search_response([])
    session.get.return_value.raise_for_status = MagicMock()

    with patch("crawler.KEYWORDS", ["episodic pivot"]), patch("crawler.time.sleep"):
        results = search_subreddit(session, min_score=50)

    assert results == []


# --- walk_comments tests ---

def test_walk_comments_top_level():
    c1 = make_comment_child("c1", "Great post!", 10)
    c2 = make_comment_child("c2", "Agreed", 5)
    result = walk_comments([c1, c2], "abc123")
    assert len(result) == 2
    assert result[0]["comment_id"] == "c1"
    assert result[0]["depth"] == 0
    assert result[0]["post_id"] == "abc123"


def test_walk_comments_nested():
    reply_child = make_comment_child("c2", "Reply here", 3, parent_id="t1_c1")
    replies = {"kind": "Listing", "data": {"children": [reply_child]}}
    c1 = make_comment_child("c1", "Top level", 10, replies=replies)
    result = walk_comments([c1], "abc123")
    assert len(result) == 2
    depths = {r["comment_id"]: r["depth"] for r in result}
    assert depths["c1"] == 0
    assert depths["c2"] == 1


def test_walk_comments_empty():
    result = walk_comments([], "abc123")
    assert result == []


def test_walk_comments_skips_more():
    more = make_more_child()
    c1 = make_comment_child("c1", "Real comment", 5)
    result = walk_comments([more, c1], "abc123")
    assert len(result) == 1
    assert result[0]["comment_id"] == "c1"
