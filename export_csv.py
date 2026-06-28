import argparse
import csv
import sqlite3
from pathlib import Path


def export_posts(conn: sqlite3.Connection, out_path: Path) -> int:
    rows = conn.execute(
        "SELECT post_id, title, selftext, url, permalink, score, author, flair, "
        "comment_count, created_at, matched_keywords, first_seen_at, fetched_at "
        "FROM posts ORDER BY score DESC"
    ).fetchall()
    headers = [
        "post_id", "title", "selftext", "url", "permalink", "score", "author",
        "flair", "comment_count", "created_at", "matched_keywords",
        "first_seen_at", "fetched_at",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return len(rows)


def export_comments(conn: sqlite3.Connection, out_path: Path) -> int:
    rows = conn.execute(
        "SELECT comment_id, post_id, parent_id, author, body, score, depth, "
        "created_at, fetched_at FROM comments ORDER BY post_id, depth, created_at"
    ).fetchall()
    headers = [
        "comment_id", "post_id", "parent_id", "author", "body", "score",
        "depth", "created_at", "fetched_at",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export reddit_posts.db to CSV.")
    parser.add_argument("--db", default="reddit_posts.db")
    args = parser.parse_args()

    db_path = Path(args.db).resolve()
    conn = sqlite3.connect(str(db_path))
    base = db_path.parent

    posts_path = base / "posts.csv"
    n_posts = export_posts(conn, posts_path)
    print(f"[export] posts={n_posts} → {posts_path}")

    comments_path = base / "comments.csv"
    n_comments = export_comments(conn, comments_path)
    print(f"[export] comments={n_comments} → {comments_path}")

    conn.close()


if __name__ == "__main__":
    main()
