"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"

#: 线程级连接复用：命令派发每请求都经过 transaction()，复用同一线程的连接可避免
#: 反复建连以及“最后一个连接关闭时 WAL checkpoint”的尾延迟（300 镜×64 帧的
#: 性能口径下这是主要开销）。直接调用 connect() 的断言/备份路径仍每次新建连接。
_thread_local = threading.local()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def _connection_cache():
    cache = getattr(_thread_local, "connections", None)
    if cache is None:
        cache = {}
        _thread_local.connections = cache
    return cache


def _cache_key(path):
    target = Path(path) if path is not None else location()
    try:
        return str(target.resolve())
    except OSError:
        return str(target)


def reset_connection_cache():
    """关闭并清空当前线程缓存的连接（测试/运维辅助）。"""
    cache = getattr(_thread_local, "connections", None)
    if cache:
        for conn in cache.values():
            try:
                conn.close()
            except sqlite3.Error:
                pass
        cache.clear()


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known:
        applied = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM service_metadata WHERE name LIKE 'schema:%'"
            )
        }
        expected = {"schema:domain", *(f"schema:{path.name}" for path in migrations)}
        if expected.issubset(applied):
            # 热路径：所有结构均已应用时不再开启写事务、不再重读迁移 SQL。
            return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        # WAL 下 NORMAL 对进程崩溃仍保证已提交事务不丢，且避免每次提交 fsync
        # 造成的尾延迟尖峰；恢复语义由包号快照与幂等续作在应用层保证。
        conn.execute("PRAGMA synchronous=NORMAL")
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(path=None, *, write=True):
    key = _cache_key(path)
    cache = _connection_cache()
    conn = cache.get(key)
    if conn is None:
        conn = connect(path)
        cache[key] = conn
    begin = "BEGIN IMMEDIATE" if write else "BEGIN"
    try:
        try:
            conn.execute(begin)
        except sqlite3.ProgrammingError:
            # 缓存连接已被外部关闭：重建一次。
            conn = connect(path)
            cache[key] = conn
            conn.execute(begin)
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    # 连接保留在线程缓存中供同线程的下一命令复用；事务已提交或回滚。
