CREATE TABLE daily_metrics (
    user_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    task_count INTEGER NOT NULL,
    completed_count INTEGER NOT NULL,
    checked INTEGER NOT NULL,
    has_review INTEGER NOT NULL,
    mood TEXT,
    focus_score INTEGER,
    issues TEXT NOT NULL,
    search_text TEXT NOT NULL,
    PRIMARY KEY (user_id, date),
    FOREIGN KEY (user_id, date) REFERENCES days(user_id, date) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX metrics_checked ON daily_metrics(user_id, date) WHERE checked=1;
CREATE INDEX metrics_reviews ON daily_metrics(user_id, date, mood, focus_score) WHERE has_review=1;
