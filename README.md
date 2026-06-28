# reddit-crawler — r/qullamaggie

Scrapes posts and comments from r/qullamaggie, filtered by keyword and upvote score, into SQLite.

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Create a Reddit App

1. Go to https://www.reddit.com/prefs/apps
2. Click **Create App** (choose **script** type)
3. Set redirect URI to `http://localhost:8080`
4. Copy your **client_id** (under the app name) and **client_secret**

### 3. Configure credentials

```bash
cp praw.ini.example praw.ini
```

Edit `praw.ini` and fill in your `client_id`, `client_secret`, and a `user_agent` string.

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

## Export to CSV

```bash
python export_csv.py
# → posts.csv and comments.csv in the same directory as the DB
```

## Keywords

The crawler searches for two groups of keywords in r/qullamaggie:

**Strategy/Setup:** episodic pivot, EP, parabolic, breakout, momentum, stage 2, supernovae, setup, high tight flag

**Trade Review:** trade review, recap, case study, trade log, what I learned, lessons

Edit the `KEYWORDS` list in `crawler.py` to customise.
