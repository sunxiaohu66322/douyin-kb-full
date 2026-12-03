# -*- coding: utf-8 -*-
"""把对账结果落库（新增两张表，不动任何既有表）。

  reconcile_snapshot  每夹一行对账快照（可回溯历史）
  favorite_missing    台账有、本次平台未返回的作品（待复核，绝不自动删除）

用法:
  python _对账_落库.py            # 先 --dry 看计划
  python _对账_落库.py --apply    # 真写（自动备份库）
"""
import os, sys, json, shutil, argparse, sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
KB = r'G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite'
KP = os.path.join(HERE, "数据", "knowledge_pipeline.db")
RECON = os.path.join(HERE, "数据", "对账_收藏缺口.json")
COLLECT = r'D:\DSH_Cache\cache\tmp\ego-douyin-v3-20261025-0325\data\collect.json'

DDL = [
    """CREATE TABLE IF NOT EXISTS reconcile_snapshot (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        at          TEXT NOT NULL,
        folder_id   TEXT NOT NULL,
        folder_name TEXT,
        declared    INTEGER,
        enumerable  INTEGER,
        ledger      INTEGER,
        gap_declared INTEGER,
        gap_enum_ledger INTEGER,
        stop_reason TEXT,
        seconds     REAL,
        source      TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_rs_at ON reconcile_snapshot(at)",
    "CREATE INDEX IF NOT EXISTS idx_rs_fid ON reconcile_snapshot(folder_id)",
    """CREATE TABLE IF NOT EXISTS favorite_missing (
        video_id      TEXT PRIMARY KEY,
        folder_name   TEXT,
        title         TEXT,
        found_at      TEXT,
        missing_since TEXT,
        download_status INTEGER,
        subtitle_status INTEGER,
        file_exists   INTEGER DEFAULT 0,
        reviewed      INTEGER DEFAULT 0,
        note          TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_fm_reviewed ON favorite_missing(reviewed)",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    dry = not a.apply

    recon = json.load(open(RECON, encoding="utf-8"))
    collect = json.load(open(COLLECT, encoding="utf-8"))
    enum_ids = set(collect["all_ids"])
    at = recon["at"]

    print("[源] 对账 %s  夹=%d" % (at, len(recon["folders"])))
    print("[源] 枚举 distinct=%d" % len(enum_ids))

    # ── 读台账（只读）
    c = sqlite3.connect("file:" + KB.replace("\\", "/") + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    led = {r["video_id"]: dict(r) for r in c.execute("select * from favorite_page_items")}
    c.close()

    # ── 读下载状态（只读）
    st = {}
    if os.path.exists(KP):
        k = sqlite3.connect("file:" + KP.replace("\\", "/") + "?mode=ro", uri=True)
        k.row_factory = sqlite3.Row
        try:
            st = {r["aweme_id"]: dict(r) for r in k.execute(
                "select aweme_id,download_status,subtitle_status,video_path from videos")}
        except Exception as e:
            print("[警告] knowledge_pipeline 读取失败: %s" % e)
        k.close()

    gone = [v for v in led if v not in enum_ids]
    print("[待复核] 台账有、本次未枚举到 = %d" % len(gone))

    if dry:
        print()
        print("=== DRY RUN（不写）===")
        print("将建表: reconcile_snapshot, favorite_missing（均 IF NOT EXISTS，不动既有表）")
        print("将写入: 对账快照 %d 行 / 待复核 %d 行" % (len(recon["folders"]), len(gone)))
        print("既有表行数（不变）: favorite_page_items=%d" % len(led))
        print()
        print("加 --apply 执行。")
        return

    # ── 备份
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bakdir = os.path.join(os.path.dirname(KB), "_backup")
    os.makedirs(bakdir, exist_ok=True)
    bak = os.path.join(bakdir, "douyin_kb.sqlite.bak-落库-%s" % ts)
    shutil.copy2(KB, bak)
    print("[备份] %s (%.2f MB)" % (bak, os.path.getsize(bak) / 1048576))

    # ── 写
    w = sqlite3.connect(KB)
    try:
        for ddl in DDL:
            w.execute(ddl)
        w.execute("DELETE FROM reconcile_snapshot WHERE at=?", (at,))
        for f in recon["folders"]:
            w.execute(
                "INSERT INTO reconcile_snapshot"
                "(at,folder_id,folder_name,declared,enumerable,ledger,"
                " gap_declared,gap_enum_ledger,stop_reason,seconds,source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (at, f["folder_id"], f["name"], f["declared"], f["enumerable"],
                 f["ledger"], f["gap_declared_enum"], f["gap_enum_ledger"],
                 f.get("stop_reason"), f.get("seconds"),
                 recon.get("source") or "ego-browser TaskSpace"))

        now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        ins = 0
        for v in gone:
            r = led[v]
            s = st.get(v, {})
            p = s.get("video_path")
            exists = 1 if (p and os.path.exists(p)) else 0
            w.execute(
                "INSERT OR REPLACE INTO favorite_missing"
                "(video_id,folder_name,title,found_at,missing_since,"
                " download_status,subtitle_status,file_exists,reviewed,note) "
                "VALUES (?,?,?,?,?,?,?,?,0,?)",
                (v, r["folder_name"], (r["title"] or "")[:300], r["found_at"], now,
                 s.get("download_status"), s.get("subtitle_status"), exists,
                 "台账有、本次平台未返回；未删除本地文件，待人工确认"))
            ins += 1
        w.commit()
        print("[写入] reconcile_snapshot %d 行" % len(recon["folders"]))
        print("[写入] favorite_missing  %d 行" % ins)

        # 校验
        n1 = w.execute("SELECT COUNT(*) FROM reconcile_snapshot WHERE at=?", (at,)).fetchone()[0]
        n2 = w.execute("SELECT COUNT(*) FROM favorite_missing").fetchone()[0]
        n3 = w.execute("SELECT COUNT(*) FROM favorite_page_items").fetchone()[0]
        n4 = w.execute("SELECT COUNT(*) FROM favorite_missing WHERE file_exists=1").fetchone()[0]
        print()
        print("=== 落库校验 ===")
        print("  reconcile_snapshot(本次) = %d" % n1)
        print("  favorite_missing         = %d  （其中有本地文件 %d）" % (n2, n4))
        print("  favorite_page_items      = %d  （应仍为 5460，未被改动）" % n3)
        assert n3 == 5460, "既有表行数变了！"
        print("  ✓ 既有表未变")
    except Exception as e:
        w.rollback()
        print("[失败] %s" % e)
        print("[回滚] 库备份在 %s" % bak)
        raise
    finally:
        w.close()


if __name__ == "__main__":
    main()
