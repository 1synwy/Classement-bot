MIGRATIONS = [
    (1, [
        """CREATE TABLE IF NOT EXISTS guild_config (
            guild_id INTEGER PRIMARY KEY,
            leaderboard_channel_id INTEGER,
            rewards_channel_id INTEGER,
            logs_channel_id INTEGER,
            leaderboard_message_id INTEGER,
            leaderboard_period TEXT DEFAULT 'week',
            refresh_seconds INTEGER DEFAULT 60,
            accent_color INTEGER DEFAULT 5793266,
            count_solo INTEGER DEFAULT 1,
            count_muted INTEGER DEFAULT 1,
            count_deafened INTEGER DEFAULT 1,
            count_camera INTEGER DEFAULT 1,
            count_stream INTEGER DEFAULT 1,
            rewards_enabled INTEGER DEFAULT 1,
            stats_enabled INTEGER DEFAULT 1
        )""",
        """CREATE TABLE IF NOT EXISTS voice_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            channel_id INTEGER,
            joined_at TEXT NOT NULL,
            left_at TEXT,
            muted_seconds INTEGER DEFAULT 0,
            deafen_seconds INTEGER DEFAULT 0,
            camera_seconds INTEGER DEFAULT 0,
            stream_seconds INTEGER DEFAULT 0,
            UNIQUE(guild_id, user_id, joined_at)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_sessions_guild_user ON voice_sessions(guild_id,user_id)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_joined ON voice_sessions(joined_at)",
        """CREATE TABLE IF NOT EXISTS member_stats (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            display_name TEXT,
            total_seconds INTEGER DEFAULT 0,
            session_count INTEGER DEFAULT 0,
            longest_session INTEGER DEFAULT 0,
            stream_seconds INTEGER DEFAULT 0,
            camera_seconds INTEGER DEFAULT 0,
            muted_seconds INTEGER DEFAULT 0,
            PRIMARY KEY(guild_id,user_id)
        )""",
        """CREATE TABLE IF NOT EXISTS active_sessions (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            channel_id INTEGER,
            joined_at TEXT NOT NULL,
            muted_since TEXT,
            deafen_since TEXT,
            camera_since TEXT,
            stream_since TEXT,
            PRIMARY KEY(guild_id,user_id)
        )""",
        """CREATE TABLE IF NOT EXISTS exclusions (
            guild_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            target_id INTEGER NOT NULL,
            PRIMARY KEY(guild_id,kind,target_id)
        )""",
        """CREATE TABLE IF NOT EXISTS period_archives (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            seconds INTEGER NOT NULL,
            PRIMARY KEY(guild_id,period,period_start,user_id)
        )""",
        """CREATE TABLE IF NOT EXISTS reward_roles (
            guild_id INTEGER NOT NULL,
            place INTEGER NOT NULL,
            role_id INTEGER NOT NULL,
            PRIMARY KEY(guild_id,place)
        )""",
        """CREATE TABLE IF NOT EXISTS tier_rewards (
            guild_id INTEGER NOT NULL,
            threshold_seconds INTEGER NOT NULL,
            role_id INTEGER,
            announcement TEXT,
            enabled INTEGER DEFAULT 1,
            PRIMARY KEY(guild_id,threshold_seconds)
        )""",
        """CREATE TABLE IF NOT EXISTS tier_claims (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            threshold_seconds INTEGER NOT NULL,
            PRIMARY KEY(guild_id,user_id,threshold_seconds)
        )""",
        """CREATE TABLE IF NOT EXISTS period_state (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            period_key TEXT NOT NULL,
            PRIMARY KEY(guild_id,period)
        )""",
        """CREATE TABLE IF NOT EXISTS leaderboard_snapshot (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            seconds INTEGER NOT NULL,
            snapshot_at TEXT NOT NULL,
            PRIMARY KEY(guild_id,period,user_id,snapshot_at)
        )""",
    ]),
    (2, [
        """CREATE TABLE IF NOT EXISTS record_seed_state (
            guild_id INTEGER PRIMARY KEY,
            seeded_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS record_personal_bests (
            guild_id INTEGER NOT NULL,
            metric TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            value INTEGER NOT NULL CHECK(value > 0),
            achieved_at TEXT,
            period_key TEXT,
            display_name TEXT,
            avatar_url TEXT,
            PRIMARY KEY(guild_id,metric,user_id)
        )""",
        """CREATE TABLE IF NOT EXISTS record_holders (
            guild_id INTEGER NOT NULL,
            metric TEXT NOT NULL,
            holder_key TEXT NOT NULL,
            user_id INTEGER,
            value INTEGER NOT NULL CHECK(value > 0),
            obtained_at TEXT,
            display_name TEXT,
            avatar_url TEXT,
            PRIMARY KEY(guild_id,metric,holder_key)
        )""",
        """CREATE TABLE IF NOT EXISTS record_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            metric TEXT NOT NULL,
            previous_holder_key TEXT,
            new_holder_key TEXT NOT NULL,
            previous_user_id INTEGER,
            new_user_id INTEGER,
            previous_name TEXT,
            new_name TEXT,
            previous_value INTEGER NOT NULL,
            new_value INTEGER NOT NULL,
            changed_at TEXT,
            period_key TEXT
        )""",
        "CREATE INDEX IF NOT EXISTS idx_record_history_guild ON record_history(guild_id,id DESC)",
        """CREATE TABLE IF NOT EXISTS record_announcement_config (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            general_enabled INTEGER NOT NULL DEFAULT 1,
            activity_enabled INTEGER NOT NULL DEFAULT 1,
            temporal_enabled INTEGER NOT NULL DEFAULT 1,
            community_enabled INTEGER NOT NULL DEFAULT 1
        )""",
        """CREATE TABLE IF NOT EXISTS record_pending_announcements (
            guild_id INTEGER NOT NULL,
            metric TEXT NOT NULL,
            category TEXT NOT NULL,
            previous_value INTEGER NOT NULL,
            new_value INTEGER NOT NULL,
            previous_user_id INTEGER,
            new_user_id INTEGER,
            previous_name TEXT,
            new_name TEXT,
            new_avatar_url TEXT,
            changed_at TEXT NOT NULL,
            not_before TEXT NOT NULL,
            PRIMARY KEY(guild_id,metric)
        )""",
        """CREATE TABLE IF NOT EXISTS record_period_contributions (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            period_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            session_key TEXT NOT NULL,
            seconds INTEGER NOT NULL CHECK(seconds >= 0),
            PRIMARY KEY(guild_id,period,period_key,user_id,session_key)
        )""",
        """CREATE TABLE IF NOT EXISTS record_day_contributions (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            activity_date TEXT NOT NULL,
            session_key TEXT NOT NULL,
            seconds INTEGER NOT NULL CHECK(seconds >= 0),
            PRIMARY KEY(guild_id,user_id,activity_date,session_key)
        )""",
        """CREATE TABLE IF NOT EXISTS record_period_closures (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            period_key TEXT NOT NULL,
            closed_at TEXT NOT NULL,
            PRIMARY KEY(guild_id,period,period_key)
        )""",
        """CREATE TABLE IF NOT EXISTS record_community_members (
            guild_id INTEGER NOT NULL,
            metric TEXT NOT NULL,
            holder_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY(guild_id,metric,holder_key,user_id)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_record_period_user ON record_period_contributions(guild_id,user_id,period,period_key)",
        "CREATE INDEX IF NOT EXISTS idx_record_days_user ON record_day_contributions(guild_id,user_id,activity_date)",
    ]),
    (3, [
        "ALTER TABLE active_sessions ADD COLUMN camera_segment_max INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE active_sessions ADD COLUMN stream_segment_max INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE active_sessions ADD COLUMN camera_record_since TEXT",
        "ALTER TABLE active_sessions ADD COLUMN stream_record_since TEXT",
    ]),
    (4, [
        "ALTER TABLE leaderboard_snapshot ADD COLUMN period_key TEXT NOT NULL DEFAULT ''",
        """CREATE TABLE IF NOT EXISTS rank_snapshot_runs (
            guild_id INTEGER NOT NULL,
            period TEXT NOT NULL,
            period_key TEXT NOT NULL,
            snapshot_date TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            PRIMARY KEY(guild_id,period,snapshot_date)
        )""",
    ]),
    (5, [
        "CREATE INDEX IF NOT EXISTS idx_leaderboard_snapshot_history ON leaderboard_snapshot(guild_id,snapshot_at,period,user_id)",
    ]),
    (6, [
        "ALTER TABLE guild_config ADD COLUMN leaderboard_show_icon INTEGER NOT NULL DEFAULT 1",
    ]),
    (7, [
        """WITH ranked_snapshots AS (
            SELECT rowid AS snapshot_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY guild_id,period,period_key,snapshot_at
                       ORDER BY seconds DESC,user_id ASC
                   ) AS position
            FROM leaderboard_snapshot
        )
        DELETE FROM leaderboard_snapshot
        WHERE rowid IN (
            SELECT snapshot_id FROM ranked_snapshots WHERE position > 10
        )""",
    ]),
]
