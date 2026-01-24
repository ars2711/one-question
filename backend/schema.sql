-- One Honest Question: SQLite schema

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS weeks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_start_date TEXT NOT NULL, -- ISO date (YYYY-MM-DD)
  question_text TEXT NOT NULL,
  question_type TEXT NOT NULL DEFAULT 'free_text', -- free_text | multiple_choice | scale_1_5
  expires_at TEXT, -- ISO datetime (UTC). When expired, responses are locked.
  is_locked INTEGER NOT NULL DEFAULT 0,
  locked_at TEXT,
  created_at TEXT NOT NULL,
  is_current INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_weeks_current ON weeks(is_current) WHERE is_current = 1;
CREATE UNIQUE INDEX IF NOT EXISTS idx_weeks_week_start ON weeks(week_start_date);

CREATE TABLE IF NOT EXISTS responses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_id INTEGER NOT NULL,
  response_text TEXT NOT NULL,
  choice_option_id INTEGER,
  scale_value INTEGER,
  country TEXT,
  city TEXT,
  age INTEGER,
  gender TEXT,
  sid TEXT NOT NULL,
  ip_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_responses_week_id ON responses(week_id);
CREATE INDEX IF NOT EXISTS idx_responses_created_at ON responses(created_at);

CREATE TABLE IF NOT EXISTS question_options (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_id INTEGER NOT NULL,
  option_text TEXT NOT NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_question_options_week_id ON question_options(week_id);

CREATE TABLE IF NOT EXISTS insights (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  week_id INTEGER NOT NULL,
  rank INTEGER NOT NULL, -- 1..3
  text TEXT NOT NULL,
  approved INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_insights_week_rank_unique ON insights(week_id, rank);

CREATE TABLE IF NOT EXISTS subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT,
  phone TEXT,
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_subscriptions_email ON subscriptions(email) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_subscriptions_phone ON subscriptions(phone) WHERE phone IS NOT NULL;

CREATE TABLE IF NOT EXISTS push_subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  endpoint TEXT NOT NULL,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_push_endpoint ON push_subscriptions(endpoint);

CREATE TABLE IF NOT EXISTS question_suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  suggestion_text TEXT NOT NULL,
  suggested_type TEXT,
  suggested_options_text TEXT,
  sid TEXT NOT NULL,
  ip_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  is_reviewed INTEGER NOT NULL DEFAULT 0,
  is_used INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_question_suggestions_created_at ON question_suggestions(created_at);

-- Question pool (admin-managed), and an archive of used questions.
-- Policy: When a question is selected for a week, it is removed from the pool and recorded in used_questions.
CREATE TABLE IF NOT EXISTS question_pool (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_text TEXT NOT NULL,
  question_type TEXT NOT NULL DEFAULT 'free_text',
  options_text TEXT,
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_question_pool_active_created ON question_pool(is_active, created_at);

CREATE TABLE IF NOT EXISTS used_questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_text TEXT NOT NULL,
  question_type TEXT NOT NULL,
  options_text TEXT,
  used_week_start_date TEXT NOT NULL,
  week_id INTEGER,
  source_pool_id INTEGER,
  source_suggestion_id INTEGER,
  created_at TEXT NOT NULL,
  FOREIGN KEY(week_id) REFERENCES weeks(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_used_questions_used_week_start ON used_questions(used_week_start_date);
CREATE INDEX IF NOT EXISTS idx_used_questions_week_id ON used_questions(week_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_used_questions_week_id_unique ON used_questions(week_id) WHERE week_id IS NOT NULL;

-- User ideas (not necessarily question suggestions)
CREATE TABLE IF NOT EXISTS user_ideas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  idea_text TEXT NOT NULL,
  kind TEXT,
  sid TEXT NOT NULL,
  ip_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  is_reviewed INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_user_ideas_created_at ON user_ideas(created_at);
