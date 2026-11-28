from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from .models import Base, engine

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        # 桌次号发号序列：并发开桌时各自取号，不再依赖 count(*)（有重复号竞态）
        conn.execute(text("CREATE SEQUENCE IF NOT EXISTS dining_session_code_seq"))
        conn.execute(text(
            "SELECT setval('dining_session_code_seq', "
            "GREATEST((SELECT COUNT(*) FROM dining_sessions), 1))"
        ))
        # 报价单号发号序列：并发创建报价各自取号（避免占位符撞唯一约束）
        conn.execute(text("CREATE SEQUENCE IF NOT EXISTS combo_quote_code_seq"))
        conn.execute(text(
            "SELECT setval('combo_quote_code_seq', "
            "GREATEST((SELECT COUNT(*) FROM combo_quotes), 1))"
        ))


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
