import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from crawler import submission_to_dict, search_subreddit, walk_comments


def make_submission(
    id="abc123",
    title="Episodic pivot trade review",
    selftext="Great EP setup today",
    url="https://reddit.com/r/qullamaggie/comments/abc123/",
    permalink="/r/qullamaggie/comments/abc123/",
    score=120,
    author_name="trader_joe",
    flair="Setup",
    num_comments=5,
    created_utc=1705312800.0,  # 2024-01-15 10:00 UTC
):
    sub = MagicMock()
    sub.id = id
    sub.title = title
    sub.selftext = selftext
    sub.url = url
    sub.permalink = permalink
    sub.score = score
    sub.author = MagicMock()
    sub.author.__str__ = lambda self: author_name
    sub.link_flair_text = flair
    sub.num_comments = num_comments
    sub.created_utc = created_utc
    sub.comments = MagicMock()
    sub.comments.list.return_value = []
    return sub


def test_submission_to_dict_fields():
    sub = make_submission()
    result = submission_to_dict(sub, ["episodic pivot", "EP"])
    assert result["post_id"] == "abc123"
    assert result["title"] == "Episodic pivot trade review"
    assert result["score"] == 120
    assert result["author"] == "trader_joe"
    assert result["flair"] == "Setup"
    assert result["comment_count"] == 5
    assert "episodic pivot" in json.loads(result["matched_keywords"])
    assert "EP" in json.loads(result["matched_keywords"])


def test_submission_to_dict_deleted_author():
    sub = make_submission()
    sub.author = None
    result = submission_to_dict(sub, [])
    assert result["author"] == "[deleted]"


def test_submission_to_dict_created_at_iso():
    sub = make_submission(created_utc=0.0)
    result = submission_to_dict(sub, [])
    assert result["created_at"] == "1970-01-01T00:00:00Z"


def test_search_subreddit_filters_by_score():
    reddit = MagicMock()
    subreddit = MagicMock()
    reddit.subreddit.return_value = subreddit

    low_score = make_submission(id="low", score=30)
    high_score = make_submission(id="high", score=100)
    subreddit.search.return_value = [low_score, high_score]

    with patch("crawler.KEYWORDS", ["episodic pivot"]):
        results = search_subreddit(reddit, min_score=50)

    post_ids = [r["post_id"] for r in results]
    assert "high" in post_ids
    assert "low" not in post_ids


def test_search_subreddit_deduplicates():
    reddit = MagicMock()
    subreddit = MagicMock()
    reddit.subreddit.return_value = subreddit

    sub = make_submission(id="dup123", score=80)
    subreddit.search.return_value = [sub]

    with patch("crawler.KEYWORDS", ["episodic pivot", "EP"]):
        results = search_subreddit(reddit, min_score=50)

    assert len(results) == 1
    keywords = json.loads(results[0]["matched_keywords"])
    assert "episodic pivot" in keywords
    assert "EP" in keywords


def test_search_subreddit_empty():
    reddit = MagicMock()
    subreddit = MagicMock()
    reddit.subreddit.return_value = subreddit
    subreddit.search.return_value = []

    with patch("crawler.KEYWORDS", ["episodic pivot"]):
        results = search_subreddit(reddit, min_score=50)

    assert results == []


def make_comment(id, body, score, parent_id="t3_abc123", depth=0, replies=None):
    c = MagicMock()
    c.id = id
    c.body = body
    c.score = score
    c.parent_id = parent_id
    c.author = MagicMock()
    c.author.__str__ = lambda self: "user1"
    c.created_utc = 1705316400.0
    c.replies = replies if replies is not None else []
    return c


def test_walk_comments_top_level():
    c1 = make_comment("c1", "Great post!", 10, depth=0)
    c2 = make_comment("c2", "Agreed", 5, depth=0)
    result = walk_comments([c1, c2], "abc123")
    assert len(result) == 2
    assert result[0]["comment_id"] == "c1"
    assert result[0]["depth"] == 0
    assert result[0]["post_id"] == "abc123"


def test_walk_comments_nested():
    reply = make_comment("c2", "Reply here", 3, parent_id="t1_c1", depth=1)
    c1 = make_comment("c1", "Top level", 10, replies=[reply])
    result = walk_comments([c1], "abc123")
    assert len(result) == 2
    depths = {r["comment_id"]: r["depth"] for r in result}
    assert depths["c1"] == 0
    assert depths["c2"] == 1


def test_walk_comments_empty():
    result = walk_comments([], "abc123")
    assert result == []
