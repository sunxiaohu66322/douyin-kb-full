# -*- coding: utf-8 -*-
"""收藏缺口对账：读 ego-browser 采集结果 + 台账，出完整分解。

架构（2026-10-25 V3 调整）：
  浏览器侧  ego-browser TaskSpace（collect.mjs）→ collect.json
  本工具    只读 collect.json + 只读台账 → 对账报告
  本工具【不再连接任何浏览器】，不启动实例、不开调试端口。

用法:
  python _对账_收藏缺口.py
  python _对账_收藏缺口.py --json D:/.../collect.json
"""
import sys, os, json, argparse
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_JSON = r'D:\DSH_Cache\cache\tmp\ego-douyin-v3-20261025-0325\data\collect.json'
KB   = r'G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite'
KP   = os.path.join(HERE, "数据", "knowledge_pipeline.db")
OUT  = os.path.join(HERE, "数据", "对账_收藏缺口.json")


def load_collect(path):
    if not os.path.exists(path):
        sys.exit("找不到采集结果：%s\n先跑 collect.mjs" % path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_ledger():
    import sqlite3
    c = sqlite3.connect("file:" + KB.replace("\\", "/") + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    by_fid = {r[0]: r[1] for r in c.execute(
        "select folder_id, count(*) from favorite_page_items group by folder_id")}
    by_name = {}
    for r in c.execute("select folder_name, count(*) from favorite_page_items "
                       "group by folder_name"):
        by_name[r[0]] = r[1]
    dup_names = [(r[0], r[1]) for r in c.execute(
        "select folder_name, count(distinct folder_id) n from favorite_page_items "
        "group by folder_name having n>1")]
    rows = c.execute("select count(*) from favorite_page_items").fetchone()[0]
    vids = set(r[0] for r in c.execute("select video_id from favorite_page_items"))
    # 台账里的 folder_id 是否都出现在当前平台清单里（检出已消失的夹）
    all_fids = set(r[0] for r in c.execute(
        "select distinct folder_id from favorite_page_items where folder_id is not null"))
    c.close()
    return {
        "by_fid": by_fid, "by_name": by_name, "dup_names": dup_names,
        "rows": rows, "vids": vids, "all_fids": all_fids,
    }


def load_download_state():
    """knowledge_pipeline: 下载/字幕/理解状态计数"""
    import sqlite3
    out = {}
    if not os.path.exists(KP):
        return out
    c = sqlite3.connect("file:" + KP.replace("\\", "/") + "?mode=ro", uri=True)
    try:
        def cnt(where):
            try:
                return c.execute("select count(*) from videos where " + where).fetchone()[0]
            except Exception:
                return None
        out["videos_total"] = cnt("1=1")
        out["download_done"] = cnt("download_status=2")
        out["subtitle_done"] = cnt("subtitle_status=2")
        out["vlm_done"] = cnt("vlm_status=2")
    finally:
        c.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    col = load_collect(a.json)
    led = load_ledger()
    dl = load_download_state()

    folders = col["folders"]
    all_ids = set(col.get("all_ids") or [])
    print("[采集] %s  来源=%s  夹=%d  耗时=%ss"
          % (col.get("at", "?"), col.get("source", "?"), len(folders),
             col.get("elapsed_seconds", "?")))
    print("[台账] 行数=%d  distinct=%d  同名多 id 的夹=%s"
          % (led["rows"], len(led["vids"]), led["dup_names"] or "无"))
    if dl:
        print("[状态] videos=%s 下载完成=%s 字幕完成=%s 理解完成=%s"
              % (dl.get("videos_total"), dl.get("download_done"),
                 dl.get("subtitle_done"), dl.get("vlm_done")))
    print()

    # 平台夹清单 vs 台账里的 folder_id
    platform_fids = set(f["folder_id"] for f in folders)
    orphan_fids = led["all_fids"] - platform_fids

    rows = []
    for f in folders:
        fid, nm, dec = f["folder_id"], f["name"], f["declared"]
        enum = f["enumerable"]
        led_cnt = led["by_fid"].get(fid, 0)
        led_by_name = led["by_name"].get(nm, 0)
        rows.append({
            "name": nm, "folder_id": fid,
            "declared": dec, "enumerable": enum,
            "ledger": led_cnt, "ledger_by_name": led_by_name,
            "gap_declared_enum": dec - enum,
            "gap_enum_ledger": enum - led_cnt,
            "stop_reason": f.get("stop_reason"),
            "pages": f.get("pages"), "seconds": f.get("seconds"),
        })

    # ── 全量级分解
    total_declared = sum(r["declared"] for r in rows)
    total_enum = sum(r["enumerable"] for r in rows)
    enum_distinct = len(all_ids)
    cross_dup = total_enum - enum_distinct
    overlap = len(all_ids & led["vids"])
    enum_not_in_ledger = len(all_ids - led["vids"])
    ledger_not_in_enum = len(led["vids"] - all_ids)

    print("%-20s %8s %8s %8s %8s %8s %10s" %
          ("收藏夹", "声明", "枚举", "台账", "声明-枚举", "枚举-台账", "结束原因"))
    print("-" * 84)
    for r in sorted(rows, key=lambda x: -x["gap_declared_enum"]):
        warn = ""
        if r["ledger"] != r["ledger_by_name"]:
            warn = " ⚠按名=%d" % r["ledger_by_name"]
        print("%-20s %8d %8d %8d %8d %8d %10s%s" %
              (r["name"][:18], r["declared"], r["enumerable"], r["ledger"],
               r["gap_declared_enum"], r["gap_enum_ledger"],
               (r["stop_reason"] or "")[:10], warn))

    payload = {
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": col.get("source"),
        "collect_at": col.get("at"),
        "folders": rows,
        "total": {
            "folders": len(rows),
            "declared": total_declared,
            "enum_sum": total_enum,
            "enum_distinct": enum_distinct,
            "cross_folder_dup": cross_dup,
            "gap_declared_vs_enum": total_declared - total_enum,
            "unreachable_pct": round(100.0 * (total_declared - total_enum)
                                     / max(total_declared, 1), 1),
            "ledger_rows": led["rows"],
            "ledger_distinct": len(led["vids"]),
            "overlap": overlap,
            "enum_not_in_ledger": enum_not_in_ledger,
            "ledger_not_in_enum": ledger_not_in_enum,
            "orphan_folder_ids": sorted(orphan_fids),
            "dup_folder_names": led["dup_names"],
        },
        "download_state": dl,
        "note": (
            "declared=平台 total_number；enumerable=翻到 has_more=0 的 distinct 数；"
            "cross_folder_dup=enum_sum-enum_distinct；"
            "enum_not_in_ledger=抓到但台账没入库（真漏）；"
            "ledger_not_in_enum=台账有但本次没抓到（历史残留）；"
            "orphan_folder_ids=台账里有但平台已不存在的夹"
        ),
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)

    print()
    print("=" * 84)
    print("【平台侧】声明 %d ｜ 枚举(按夹和) %d ｜ 不可枚举 %d (%.1f%%)"
          % (total_declared, total_enum, total_declared - total_enum,
             payload["total"]["unreachable_pct"]))
    print("【跨夹重复】枚举 distinct %d ｜ 跨夹重复 %d" % (enum_distinct, cross_dup))
    print("【台账】行数 %d ｜ distinct %d" % (led["rows"], len(led["vids"])))
    print("【三方对照】两边都有 %d ｜ 枚举有台账无 %d ← 真漏 ｜ 台账有枚举无 %d ← 残留"
          % (overlap, enum_not_in_ledger, ledger_not_in_enum))
    if orphan_fids:
        print("【孤儿夹】台账里有、平台已无: %s" % sorted(orphan_fids))
    print("=" * 84)
    print("[输出] %s" % a.out)


if __name__ == "__main__":
    main()
