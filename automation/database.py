"""
Database connection module for Anime SEO Site.
Replaces db.js — connects to Supabase PostgreSQL via psycopg2.
使用连接池避免频繁建立/断开连接，解决 Supabase 免费版连接不稳定问题。
"""
import os
import time
import threading
import psycopg2
from psycopg2 import pool as pg_pool
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "")

# ── 连接池单例 ──────────────────────────────────────────────
KEEPALIVE_INTERVAL = 180  # seconds between keepalive pings
_CONN_ALIVE_CACHE_TTL = 8  # seconds to trust cached alive status
_pool = None  # type: pg_pool.ThreadedConnectionPool or None
_pool_lock = threading.Lock()
_keepalive_started = False


def _get_pool() -> pg_pool.ThreadedConnectionPool:
    """懒初始化连接池（最小1个，最大5个连接）。"""
    global _pool
    if _pool is not None and not _pool.closed:
        return _pool
    with _pool_lock:
        # double-check after acquiring lock
        if _pool is not None and not _pool.closed:
            return _pool
        for attempt in range(3):
            try:
                _pool = pg_pool.ThreadedConnectionPool(
                    minconn=2,
                    maxconn=15,
                    dsn=DATABASE_URL,
                    connect_timeout=10,
                )
                _start_keepalive_thread()
                return _pool
            except psycopg2.OperationalError as e:
                if attempt == 2:
                    raise
                time.sleep(3)
    return _pool  # type: ignore


_conn_last_check = {}

def _is_conn_alive(conn) -> bool:
    """Check connection health. Cache result for _CONN_ALIVE_CACHE_TTL seconds."""
    now = time.time()
    conn_id = id(conn)
    last_check = _conn_last_check.get(conn_id, 0)
    if now - last_check < _CONN_ALIVE_CACHE_TTL:
        return True
        
    try:
        conn.cursor().execute("SELECT 1")
        _conn_last_check[conn_id] = time.time()
        return True
    except Exception:
        _conn_last_check.pop(conn_id, None)
        return False


def _start_keepalive_thread():
    """Start a daemon thread that pings all pool connections every KEEPALIVE_INTERVAL seconds.
    This prevents Postgres from closing idle connections overnight."""
    global _keepalive_started
    if _keepalive_started:
        return
    _keepalive_started = True

    def _loop():
        while True:
            time.sleep(KEEPALIVE_INTERVAL)
            pool = _pool
            if pool is None or pool.closed:
                continue
            # Borrow one connection, ping it, return it
            try:
                conn = pool.getconn()
                try:
                    conn.cursor().execute("SELECT 1")
                    conn.rollback()
                    _conn_last_check[id(conn)] = time.time()
                except Exception:
                    pass
                finally:
                    pool.putconn(conn)
            except Exception:
                pass

    t = threading.Thread(target=_loop, daemon=True, name="db-keepalive")
    t.start()


def get_connection():
    """
    从连接池获取一个健康的连接。
    若连接已被服务端断开（SSL EOF 等），自动丢弃并重新获取。
    """
    pool = _get_pool()
    for attempt in range(3):
        try:
            conn = pool.getconn()
            # 检查连接是否仍然有效
            if not _is_conn_alive(conn):
                try:
                    pool.putconn(conn, close=True)
                except Exception:
                    pass
                continue
            
            # _is_conn_alive(SELECT 1) 会开启隐式事务，必须回滚掉
            conn.rollback()
            return conn
        except pg_pool.PoolError:
            # 池满时等待后重试
            if attempt == 2:
                raise
            time.sleep(1)
    raise RuntimeError("无法从连接池获取有效连接")


def release_connection(conn):
    """将连接归还给连接池（代替 conn.close()）。"""
    global _pool
    if _pool and not _pool.closed and conn:
        try:
            # 回滚未提交的事务，确保连接干净
            if not conn.closed:
                conn.rollback()
        except Exception as e:
            # 如果 rollback 失败（如连接已断开），我们标记需要丢弃此连接
            try:
                _pool.putconn(conn, close=True)
            except Exception:
                pass
            return
            
        try:
            _pool.putconn(conn)
        except Exception:
            pass


def init_db():
    """Create tables if they don't exist."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            print("Connecting to PostgreSQL...")

            # Articles Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS articles (
                    id SERIAL PRIMARY KEY,
                    slug VARCHAR(255) UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT,
                    excerpt TEXT,
                    category VARCHAR(100),
                    status VARCHAR(50) DEFAULT 'draft',
                    author VARCHAR(100),
                    cover_image TEXT,
                    date DATE,
                    read_time INTEGER,
                    meta_description TEXT,
                    keywords TEXT[],
                    translations JSONB DEFAULT '{}',
                    schema_data JSONB DEFAULT '{}',
                    views INTEGER DEFAULT 0,
                    likes_count INTEGER DEFAULT 0,
                    comments_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            # Safe migration for existing databases
            cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS translations JSONB DEFAULT '{}';")
            cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS schema_data JSONB DEFAULT '{}';")
            cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS likes_count INTEGER DEFAULT 0;")
            cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS comments_count INTEGER DEFAULT 0;")
            cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;")

            # Analytics Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS analytics (
                    id SERIAL PRIMARY KEY,
                    page VARCHAR(255),
                    referrer TEXT,
                    visitor_id VARCHAR(255),
                    ip_address TEXT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Safe migration: add ip_address to existing analytics tables
            cur.execute("ALTER TABLE analytics ADD COLUMN IF NOT EXISTS ip_address TEXT;")

            # Subscribers Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS subscribers (
                    id SERIAL PRIMARY KEY,
                    email VARCHAR(255) UNIQUE NOT NULL,
                    subscribed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Anime Series Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS anime_series (
                    id SERIAL PRIMARY KEY,
                    mal_id INTEGER UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    synopsis TEXT,
                    cover_image TEXT,
                    score DECIMAL,
                    status VARCHAR(50),
                    episodes INTEGER,
                    streaming_links JSONB DEFAULT '[]',
                    trailer_url TEXT,
                    type VARCHAR(50),
                    genres TEXT[],
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # AI Settings Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS ai_settings (
                    key VARCHAR(100) PRIMARY KEY,
                    value TEXT,
                    description TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Public Users Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    google_id VARCHAR(255) UNIQUE NOT NULL,
                    email VARCHAR(255) NOT NULL,
                    name VARCHAR(255),
                    picture TEXT,
                    role VARCHAR(50) DEFAULT 'user',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_login TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Article Comments Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS article_comments (
                    id SERIAL PRIMARY KEY,
                    article_slug VARCHAR(255) NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    content TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Comment Likes Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS comment_likes (
                    id SERIAL PRIMARY KEY,
                    comment_id INTEGER NOT NULL REFERENCES article_comments(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (comment_id, user_id)
                );
            """)

            # Article Likes Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS article_likes (
                    id SERIAL PRIMARY KEY,
                    article_slug VARCHAR(255) NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (article_slug, user_id)
                );
            """)

            # Scraped News Cache Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS scraped_news (
                    id SERIAL PRIMARY KEY,
                    slug VARCHAR(255) UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    link TEXT NOT NULL,
                    date VARCHAR(100),
                    author VARCHAR(100),
                    category VARCHAR(100),
                    cover_image TEXT,
                    extra_images TEXT[] DEFAULT '{}',
                    html_content TEXT,
                    text_content TEXT,
                    keywords TEXT[],
                    is_processed BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Safe migration: add extra_images to existing databases
            cur.execute("ALTER TABLE scraped_news ADD COLUMN IF NOT EXISTS extra_images TEXT[] DEFAULT '{}';")

            # Token Usage Logs Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS token_usage_logs (
                    id SERIAL PRIMARY KEY,
                    model_name VARCHAR(100) NOT NULL,
                    prompt_content TEXT,
                    response_content TEXT,
                    prompt_tokens INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    total_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Content quality audit history.  Keeping this separate from
            # schema_data prevents internal scoring fields from leaking into
            # public Article/NewsArticle JSON-LD.
            cur.execute("""
                CREATE TABLE IF NOT EXISTS article_quality_audits (
                    id SERIAL PRIMARY KEY,
                    article_slug VARCHAR(255) NOT NULL,
                    score INTEGER NOT NULL,
                    verdict VARCHAR(20) NOT NULL,
                    dimensions JSONB NOT NULL DEFAULT '{}',
                    vetoes JSONB NOT NULL DEFAULT '[]',
                    reasons JSONB NOT NULL DEFAULT '[]',
                    top_fixes JSONB NOT NULL DEFAULT '[]',
                    model_version VARCHAR(80) NOT NULL,
                    evaluated_at TIMESTAMP NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                ALTER TABLE token_usage_logs
                ADD COLUMN IF NOT EXISTS cached_tokens INTEGER DEFAULT 0;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS agent_research_runs (
                    id BIGSERIAL PRIMARY KEY,
                    candidate_id BIGINT,
                    decision VARCHAR(32) NOT NULL,
                    topic TEXT NOT NULL,
                    dossier JSONB NOT NULL,
                    prompt_version VARCHAR(80) NOT NULL,
                    model_name VARCHAR(120),
                    public_candidate JSONB,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
            """)
            for column, definition in (
                ("judge_evidence", "JSONB"), ("indexing_value_summary", "TEXT"),
                ("recommended_action", "VARCHAR(32)"), ("required_changes", "JSONB"),
                ("research_run_id", "BIGINT"), ("prompt_version", "VARCHAR(80)"),
                ("model_name", "VARCHAR(120)"), ("article_fingerprint", "TEXT"),
                ("audit_payload", "JSONB"),
            ):
                cur.execute(f"ALTER TABLE article_quality_audits ADD COLUMN IF NOT EXISTS {column} {definition};")
            cur.execute("ALTER TABLE article_quality_audits ALTER COLUMN score DROP NOT NULL;")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS article_indexing_observations (
                    id BIGSERIAL PRIMARY KEY,
                    article_slug VARCHAR(255) NOT NULL,
                    inspected_url TEXT NOT NULL,
                    age_bucket_days INTEGER NOT NULL CHECK (age_bucket_days IN (3, 7, 14, 28)),
                    verdict TEXT,
                    normalized_state TEXT,
                    coverage_state TEXT,
                    robots_txt_state TEXT,
                    indexing_state TEXT,
                    page_fetch_state TEXT,
                    google_canonical TEXT,
                    user_canonical TEXT,
                    last_crawl_time TIMESTAMPTZ,
                    raw_result JSONB,
                    inspected_at TIMESTAMPTZ NOT NULL,
                    UNIQUE (article_slug, inspected_url, age_bucket_days)
                );
            """)

            # System Logs Table
            cur.execute("""
                CREATE TABLE IF NOT EXISTS system_logs (
                    id SERIAL PRIMARY KEY,
                    level VARCHAR(50) DEFAULT 'INFO',
                    module VARCHAR(100),
                    message TEXT NOT NULL,
                    details JSONB DEFAULT '{}',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            # Mascot Chat Limits Table (防刷)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS mascot_chat_limits (
                    ip_address VARCHAR(50),
                    chat_date DATE,
                    count INT DEFAULT 1,
                    PRIMARY KEY (ip_address, chat_date)
                );
            """)

            conn.commit()
            print("Database tables initialized")

    except Exception as err:
        print(f"Database initialization error: {err}")
        conn.rollback()
        raise
    finally:
        release_connection(conn)


if __name__ == "__main__":
    init_db()
