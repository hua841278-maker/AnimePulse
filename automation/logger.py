"""
logger.py — 动漫 SEO 自动化平台统一日志模块
输出格式: [2026-04-30 10:38:16] [INFO] 消息内容
"""
import logging
import sys
from datetime import datetime
import json
from database import get_connection, release_connection

# ── ANSI 颜色（Windows Terminal / PowerShell 均支持）──
RESET  = "\033[0m"
BOLD   = "\033[1m"
GRAY   = "\033[90m"
GREEN  = "\033[92m"
YELLOW = "\033[93m"
RED    = "\033[91m"
CYAN   = "\033[96m"
MAGENTA= "\033[95m"


class _ColorFormatter(logging.Formatter):
    LEVEL_COLORS = {
        "DEBUG":    GRAY,
        "INFO":     GREEN,
        "WARNING":  YELLOW,
        "ERROR":    RED,
        "CRITICAL": f"{BOLD}{RED}",
    }

    def format(self, record):
        ts    = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        color = self.LEVEL_COLORS.get(record.levelname, RESET)
        level = f"{color}[{record.levelname}]{RESET}"
        ts_str= f"{GRAY}[{ts}]{RESET}"
        msg   = record.getMessage()
        return f"{ts_str} {level} {msg}"


def _make_logger(name: str = "anime-seo") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:          # 防止重复添加
        return logger
    logger.setLevel(logging.DEBUG)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_ColorFormatter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger


# 全局单例
log = _make_logger()

# ── 快捷函数（保持 print 风格的使用习惯）──

def info(msg: str, **kw):
    log.info(msg, **kw)

def warn(msg: str, **kw):
    log.warning(msg, **kw)

def error(msg: str, **kw):
    log.error(msg, **kw)

def debug(msg: str, **kw):
    log.debug(msg, **kw)

def success(msg: str):
    """绿色加粗的成功日志"""
    log.info(f"{BOLD}{GREEN}{msg}{RESET}")

def section(title: str):
    """打印分隔线 + 章节标题"""
    bar = "─" * 54
    log.info(f"\n{CYAN}{bar}{RESET}")
    log.info(f"{CYAN}{BOLD}  {title}{RESET}")
    log.info(f"{CYAN}{bar}{RESET}")

def db_log(level: str, module: str, message: str, details: dict = None):
    """同时打印日志并写入数据库的 system_logs 表"""
    # 打印到控制台
    log_msg = f"[{module}] {message}"
    if level.upper() == "INFO":
        info(log_msg)
    elif level.upper() == "WARN" or level.upper() == "WARNING":
        warn(log_msg)
    elif level.upper() == "ERROR":
        error(log_msg)
    elif level.upper() == "SUCCESS":
        success(log_msg)
        level = "INFO" # 数据库中用 INFO
    else:
        debug(log_msg)
        
    # 写入数据库
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            details_json = json.dumps(details) if details else "{}"
            cur.execute(
                "INSERT INTO system_logs (level, module, message, details) VALUES (%s, %s, %s, %s)",
                (level.upper(), module, message, details_json)
            )
            conn.commit()
    except Exception as e:
        error(f"无法写入系统日志到数据库: {e}")
    finally:
        if conn:
            release_connection(conn)

