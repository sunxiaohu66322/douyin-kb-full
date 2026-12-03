# -*- coding: utf-8 -*-
"""阶段 1.5：把「免做清单.json」的判定结果同步到 videos 的 subtitle_status。

为什么要这一步（2026-10-25 实测）：
  · 免做判据.py 是唯一真值来源（classify / save_mark），清单里已有 53 条判定
  · 但 videos.subtitle_status=3（不适用）全库 0 条 —— 派生字段从未被写
  · 后果：SQL 统计"待转写"时把已豁免的也算进去，数字虚高

设计原则：
  · ★不改判据、不新增判定 —— 只做"清单 → 派生字段"的搬运
  · 幂等：已经 =3 的跳过
  · 可逆：改前自动备份 DB
  · 默认 dry-run，--apply 才写

用法：
  python _同步豁免.py            # 只报告
  python _同步豁免.py --apply    # 真写（自动备份）
"""
import os
import sys
import json
import shutil
import sqlite3
import argparse
import importlib.util
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")


def _load(name, fname):
    sp = importlib.util.spec_from_file_location(name, os.path.join(HERE, fname))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def _db(ro=True):
    if ro:
        return sqlite3.connect("file:" + DB.replace("\\", "/") + "?mode=ro", uri=True)
    return sqlite3.connect(DB, timeout=20)


def scan():
    """只读：清单里有多少条、其中多少条需要同步。"""
    M = _load("mianzuo", "免做判据.py")
    marks = M.load_marks()
    exempt = {str(k): v for k, v in marks.items()
              if (v or {}).get("kind") in ("no_speech", "image_text")}

    c = _db(True)
    c.row_factory = sqlite3.Row
    try:
        rows = {}
        ph = ",".join("?" * len(exempt)) if exempt else None
        if ph:
            for r in c.execute(
                    "select aweme_id,subtitle_status,vlm_status from videos "
                    "where aweme_id in (%s)" % ph, list(exempt)):
                rows[r["aweme_id"]] = (r["subtitle_status"], r["vlm_status"])
    finally:
        c.close()

    need, already, missing = [], [], []
    for aid, info in exempt.items():
        hit = rows.get(aid)
        if hit is None:
            missing.append(aid)
            continue
        ss, vs = hit
        if int(ss or 0) == 3:
            already.append(aid)
        else:
            need.append({"aweme_id": aid, "cur_ss": ss, "vlm": vs,
                         "kind": info.get("kind"),
                         "why": (info.get("why") or "")[:60]})
    return {"marks_total": len(marks), "exempt_total": len(exempt),
            "need": need, "already": len(already), "missing": len(missing)}


def apply():
    s = scan()
    if not s["need"]:
        return {"ok": True, "changed": 0, "note": "没有需要同步的"}
    bkp = os.path.join(HERE, "数据", "_backup",
                       "knowledge_pipeline.db.bak-同步豁免-%s"
                       % datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(bkp), exist_ok=True)
    shutil.copy2(DB, bkp)

    c = _db(False)
    n = 0
    try:
        for it in s["need"]:
            c.execute(
                "update videos set subtitle_status=3, note=?, updated_at=? "
                "where aweme_id=?",
                ((it["why"] or "免做清单：不适用")[:200],
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 it["aweme_id"]))
            n += 1
        c.commit()
    finally:
        c.close()
    return {"ok": True, "changed": n, "backup": bkp}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    s = scan()
    print("=== 免做清单 → subtitle_status 同步 %s ==="
          % ("（DRY-RUN）" if not a.apply else ""))
    print("  清单总条数        = %d" % s["marks_total"])
    print("  其中豁免类        = %d" % s["exempt_total"])
    print("  已同步(=3)        = %d" % s["already"])
    print("  需要同步          = %d" % len(s["need"]))
    print("  台账里找不到      = %d" % s["missing"])
    print()
    if s["need"]:
        print("  待改样本（前 8 条）：")
        for it in s["need"][:8]:
            print("    %s  ss %s→3  vlm=%s  %s"
                  % (it["aweme_id"], it["cur_ss"], it["vlm"], it["kind"]))
    print()

    if a.apply:
        r = apply()
        print("  ✅ 已写入 %d 行" % r["changed"])
        print("  备份：%s" % r.get("backup"))
    else:
        print("  （未写入。加 --apply 真写，会自动备份）")


if __name__ == "__main__":
    main()
