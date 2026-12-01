"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from app.seed import SEED_ROWS


class _Txn:
    """一次写事务内各模块的内存快照；提交时统一写回。"""

    __slots__ = ("db", "records")

    def __init__(self, db: sqlite3.Connection, records: dict[str, list[dict[str, Any]]]):
        self.db = db
        self.records = records


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active: ContextVar[_Txn | None] = ContextVar(
            "workbench_transaction", default=None
        )
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module: str) -> Iterator[list[dict[str, Any]]]:
        """单模块写事务（兼容原有服务骨架）。"""
        with self.transaction([module]) as snapshots:
            yield snapshots[module]

    @contextmanager
    def transaction(
        self, modules: list[str] | tuple[str, ...]
    ) -> Iterator[dict[str, list[dict[str, Any]]]]:
        """跨模块原子写事务。

        事务内 ``store.rows(module)`` 对已加载模块返回同一份内存列表（直接修改即生效），
        对未加载模块走当前事务连接读取；正常退出时把所有加载模块统一写回并提交，
        异常时整体回滚。
        """
        names = list(dict.fromkeys(modules))
        db = self.connect()
        token = None
        try:
            db.execute("BEGIN IMMEDIATE")
            snapshots = {name: self.read(db, name) for name in names}
            token = self.active.set(_Txn(db, snapshots))
            try:
                yield snapshots
            except BaseException:
                db.rollback()
                raise
            else:
                for name, rows in snapshots.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(rows, ensure_ascii=False), name),
                    )
                db.commit()
        finally:
            if token is not None:
                self.active.reset(token)
            db.close()

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        txn = self.active.get()
        if txn is not None:
            if module in txn.records:
                return txn.records[module]
            return self.read(txn.db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
