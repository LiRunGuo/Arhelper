"""
数据库管理模块

基于 SQLAlchemy 实现数据库管理，初期支持 SQLite，
后续可扩展至 MySQL/PostgreSQL。
"""

import os
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from arh.core.logger import get_logger

logger = get_logger(__name__)


class DatabaseManager:
    """数据库管理器

    封装 SQLAlchemy 引擎和会话管理，
    提供简洁的数据库操作接口。
    """

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        engine_type = config.get("engine", "sqlite")

        if engine_type == "sqlite":
            # 优先使用 ARH_HOME 下的路径；config 显式指定 sqlite_path 则尊重它
            db_path = config.get("sqlite_path") or ""
            if not db_path or db_path == "data/arh.db":
                try:
                    from arh.core.paths import get_db_path
                    db_path = str(get_db_path())
                except Exception:
                    db_path = "data/arh.db"
            if db_path != ":memory:":
                db_dir = os.path.dirname(db_path)
                if db_dir:
                    os.makedirs(db_dir, exist_ok=True)
            self.engine = create_engine(f"sqlite:///{db_path}", echo=False)
        elif config.get("url"):
            self.engine = create_engine(config["url"], echo=False)
        else:
            raise ValueError(f"不支持的数据库引擎: {engine_type}")

        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

    def get_session(self) -> Session:
        """获取数据库会话"""
        return self.SessionLocal()

    def create_tables(self) -> None:
        """创建所有数据表"""
        from arh.data.models import Base
        Base.metadata.create_all(self.engine)
        # 自动迁移：为已有表补充缺失的列
        self._auto_migrate()
        logger.info("数据库表创建完成")

    def _auto_migrate(self) -> None:
        """自动为已有表补充 Model 中定义但 DB 中缺失的列

        仅支持 SQLite 的 ALTER TABLE ADD COLUMN。
        对比 Model 定义和 PRAGMA table_info，补齐差异。
        """
        from arh.data.models import Base

        # 仅 SQLite 支持此逻辑
        if not str(self.engine.url).startswith("sqlite"):
            return

        with self.engine.connect() as conn:
            for table in Base.metadata.sorted_tables:
                # 获取 DB 中已有的列
                try:
                    result = conn.execute(
                        __import__("sqlalchemy").text(f"PRAGMA table_info({table.name})")
                    )
                    existing_cols = {row[1] for row in result}
                except Exception:
                    continue  # 表不存在则跳过（create_all 已处理）

                # 对比 Model 定义的列
                for column in table.columns:
                    if column.name not in existing_cols:
                        col_type = column.type.compile(self.engine.dialect)
                        nullable = "" if column.nullable else " NOT NULL"
                        default = ""
                        if column.server_default is not None:
                            default = f" DEFAULT {column.server_default.arg}"
                        elif column.default is not None:
                            if column.default.is_scalar:
                                default = f" DEFAULT {column.default.arg!r}"

                        sql = f"ALTER TABLE {table.name} ADD COLUMN {column.name} {col_type}{nullable}{default}"
                        try:
                            conn.execute(__import__("sqlalchemy").text(sql))
                            conn.commit()
                            logger.info(f"自动迁移: {table.name}.{column.name} 已添加")
                        except Exception as e:
                            logger.debug(f"迁移跳过 {table.name}.{column.name}: {e}")

    def drop_tables(self) -> None:
        """删除所有数据表（危险操作，仅用于测试）"""
        from arh.data.models import Base
        Base.metadata.drop_all(self.engine)
        logger.warning("数据库表已删除")

    def close(self) -> None:
        """关闭数据库连接"""
        self.engine.dispose()
        logger.info("数据库连接已关闭")
