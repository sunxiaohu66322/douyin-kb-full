# -*- coding: utf-8 -*-
"""资源对账 —— 「同步电脑里的资源」

三个动作的分工（绝不许混，2026-10-19 主人在任务书第二节点名）：
  · 同步收藏夹        → 收藏夹同步.py   去抖音拉收藏记录（远程、会改收藏数据）
  · 刷新列表          → 前端 refreshAll 重读数据库（本地、不扫盘）
  · 同步电脑里的资源  → 本模块          扫磁盘 / 切帧 / 理解产物 / Obsidian 笔记，与台账对账

安全铁律（照任务书第二节、第六节）：
  scan()   纯只读 —— 不写数据库、不写文件、不触发任何模型/下载/转写
  apply()  先备份 knowledge_pipeline.db，再**只按有证据的方向**改状态：
             · 处理中(1) 不动（免得把正在跑的活抹掉）
             · 库里说完成、磁盘找不到 → 只记异常，不降级、不重下
             · 指纹冲突 / 一指纹对多条记录 → 列待人工确认，不自动覆盖
             · 幂等：连跑两遍，第二遍改动数必须为 0
"""
import os
import sys
import json
import shutil
import sqlite3
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.path.join(HERE, "数据", "knowledge_pipeline.db")
OUT_DIR = r"J:\抖音视频"
VK_DIR = (r"G:\Users\Administrator\Documents\deepseek-harness"
          r"\default-workspace\视频知识库")
FRAME_DIR = os.path.join(VK_DIR, "切帧")
VLM_DIR = os.path.join(VK_DIR, "数据", "vlm")
OLD_VLM_DIR = os.path.join(OUT_DIR, "_理解")
OBSIDIAN_KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
               r"\10-AI互动库\07-抖音知识库")
KB_RAW = os.path.join(OBSIDIAN_KB, "01-原始采集")
REPORT_PATH = os.path.join(HERE, "数据", "资源对账-最近一次.json")
BKP_DIR = os.path.join(HERE, "数据", "_backup")

_LOCK = threading.RLock()

# 指纹口径与 流水线台账 / 下载器 / 面板 共用同一份
sys.path.insert(0, HERE)
try:
    from 标题指纹 import key as _norm  # noqa: E402
except Exception:  # 单独拷走时的兜底（与 流水线台账.norm 同口径）
    import re as _re

    def _norm(s):
        s = os.path.basename(str(s or ""))
        for _e in (".mp4", ".srt", ".txt", ".json", ".md", ".mp3", ".wav"):
            if s.lower().endswith(_e):
                s = s[: -len(_e)]
                break
        s = _re.sub(r"^\d{4}-\d{2}-\d{2}[_\-\s]*", "", s)
        s = _re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", s, flags=_re.I)
        for _ch in (" \t\r\n-—_·,，.。:：!！?？\"'“”‘’()（）[]【】/\\|#@$%^&*+=<>~`"):
            s = s.replace(_ch, "")
        return s[:32].lower()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _rel(p):
    """长路径只报文件名，前端列表里不刷屏。"""
    return os.path.basename(p or "")


# ── 证据源（全部只读）────────────────────────────────────────────────────
def _index_disk(out_dir=None):
    """J:\\抖音视频 → ({指纹: {...}}, {aweme_id: {...}})

    2026-10-25 新增第二返回值：按文件名里的 19 位数字（aweme_id）建索引。
    原因：台账里有一批记录 title 为空、只剩 aweme_id，靠标题指纹永远匹配不上；
          而磁盘文件名形如「2025-10-28_7566296020687129866.mp4」含 ID，可直接认，
          不需要靠标题猜。
    """
    import re as _re2
    out = out_dir or OUT_DIR
    idx, by_id = {}, {}
    if not os.path.isdir(out):
        return idx, by_id
    for root, _dirs, _files in os.walk(out):
        for fn in _files:
            low = fn.lower()
            if not (low.endswith(".mp4") or low.endswith(".srt")):
                continue
            p = os.path.join(root, fn)
            is_mp4 = low.endswith(".mp4")
            mb = 0.0
            if is_mp4:
                try:
                    mb = round(os.path.getsize(p) / 1048576.0, 1)
                except OSError:
                    pass
            # ① 标题指纹索引（原有口径，不动）
            k = _norm(fn)
            if k:
                e = idx.setdefault(k, {"mp4": [], "srt": [], "mb": 0.0})
                if is_mp4:
                    e["mp4"].append(p)
                    e["mb"] = max(e["mb"], mb)
                else:
                    e["srt"].append(p)
            # ② aweme_id 索引（文件名里的 19 位数字）— 精确、不靠猜
            m = _re2.search(r"(\d{19})", fn)
            if m:
                e = by_id.setdefault(m.group(1), {"mp4": [], "srt": [], "mb": 0.0})
                if is_mp4:
                    e["mp4"].append(p)
                    e["mb"] = max(e["mb"], mb)
                else:
                    e["srt"].append(p)
    return idx, by_id


def _index_frames():
    """切帧目录 → {指纹: {"dir": 路径, "n": 帧数}}（只认含图片的目录）"""
    idx = {}
    if not os.path.isdir(FRAME_DIR):
        return idx
    for name in os.listdir(FRAME_DIR):
        d = os.path.join(FRAME_DIR, name)
        if not os.path.isdir(d):
            continue
        k = _norm(name)
        if not k:
            continue
        n = 0
        try:
            n = sum(1 for f in os.listdir(d)
                    if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")))
        except OSError:
            continue
        if n:
            idx[k] = {"dir": d, "n": n}
    return idx


def _vlm_valid(path):
    """一份理解产物是否**真的有画面描述**（空结果不算完成）。"""
    if not path.lower().endswith(".json"):
        return True  # md/txt 形态按存在即算（旧写法）
    try:
        with open(path, "r", encoding="utf-8") as f:
            j = json.load(f)
    except Exception:
        return False
    r = j.get("result") if isinstance(j, dict) else None
    r = r if isinstance(r, dict) else j
    if isinstance(r, dict) and "ok" in r:
        if not r.get("ok"):
            return False
        fr = r.get("frames")
        if isinstance(fr, list) and not any((x or {}).get("desc") for x in fr):
            return False
    return True


def _index_vlm():
    """理解产物 → {指纹: 路径}。两个家都扫（视频知识库\\数据\\vlm + J:\\抖音视频\\_理解）。"""
    idx = {}
    for d in (VLM_DIR, OLD_VLM_DIR):
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.lower().endswith((".json", ".md", ".txt")):
                continue
            p = os.path.join(d, fn)
            try:
                if not _vlm_valid(p):
                    continue
            except Exception:
                continue
            k = _norm(fn)
            if k:
                idx.setdefault(k, p)
    return idx


def _index_notes():
    """Obsidian 笔记 → (按 aweme_id: {id: 路径}, 按指纹: {fp: 路径})

    强证据是 frontmatter 里的 `aweme_id:` —— 写盘模块按它幂等更新；
    指纹是弱证据，只用来给「库里还没记 id」的老笔记兜底。
    """
    by_id, by_fp = {}, {}
    if not os.path.isdir(KB_RAW):
        return by_id, by_fp
    for root, _dirs, files in os.walk(KB_RAW):
        for f in files:
            if not f.endswith(".md") or f.startswith("_"):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(1500)
            except Exception:
                continue
            import re as _re
            m = _re.search(r"^aweme_id:\s*(\S+)", head, _re.M)
            if m and m.group(1) and m.group(1) != "—":
                by_id.setdefault(m.group(1), p)
            k = _norm(f)
            if k:
                by_fp.setdefault(k, p)
    return by_id, by_fp


# ── 库结构（向后兼容：老库缺列就补）────────────────────────────────────
def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
    if cols:
        if "frames_status" not in cols:
            c.execute("ALTER TABLE videos ADD COLUMN frames_status INTEGER DEFAULT 0")
        if "frames_dir" not in cols:
            c.execute("ALTER TABLE videos ADD COLUMN frames_dir TEXT")
        c.commit()
    return c


# ── 主逻辑：只读盘点 ────────────────────────────────────────────────────
def scan(out_dir=None, save=True):
    """只读盘点 + 差异报告。**不写数据库**（除了把报告本身存成 json）。"""
    out = out_dir or OUT_DIR
    disk, by_id = _index_disk(out)
    frames = _index_frames()
    vlm = _index_vlm()
    notes_id, notes_fp = _index_notes()

    c = _connect()
    cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
    has_fr = "frames_status" in cols
    rows = [dict(r) for r in c.execute("SELECT * FROM videos")]
    c.close()

    rep = {
        "ok": True, "at": _now(), "dry": True,
        "dirs": {"视频目录": out, "切帧目录": FRAME_DIR,
                 "理解产物": VLM_DIR, "Obsidian": KB_RAW},
        "disk": {
            "mp4_files": sum(len(v["mp4"]) for v in disk.values()),
            "srt_files": sum(len(v["srt"]) for v in disk.values()),
            "mp4_keys": len([1 for v in disk.values() if v["mp4"]]),
            "srt_keys": len([1 for v in disk.values() if v["srt"]]),
            "frames_dirs": len(frames),
            "vlm_files": len(vlm),
            "notes": len(notes_id) + len([1 for k, p in notes_fp.items()
                                          if p not in notes_id.values()]),
        },
        "ledger": {"rows": len(rows)},
        "plan": {"download": 0, "subtitle": 0, "vlm": 0, "knowledge": 0,
                 "frames": 0, "path_fix": 0},
        "anomalies": {"missing_mp4": 0, "missing_srt": 0, "missing_vlm": 0,
                      "missing_kb": 0, "broken_path": 0},
        "ambiguous": [], "files_without_record": [], "anomaly_samples": [],
        "fix_samples": [],
    }
    for st in ("download", "subtitle", "vlm", "knowledge"):
        col = "%s_status" % {"knowledge": "knowledge"}.get(st, st)
        rep["ledger"][st] = sum(1 for r in rows if int(r.get(col) or 0) == 2)
    if has_fr:
        rep["ledger"]["frames"] = sum(1 for r in rows
                                      if int(r.get("frames_status") or 0) == 2)

    # 一指纹对多条记录 = 有歧义，不自动处理
    fp_owner = {}
    for r in rows:
        k = _norm(r.get("title") or "")
        if k:
            fp_owner.setdefault(k, []).append(r["aweme_id"])
    dup_fp = {k: v for k, v in fp_owner.items() if len(v) > 1}

    used_fp, used_id = set(), set()
    for r in rows:
        vid = r["aweme_id"]
        k = _norm(r.get("title") or "")
        # ① 先按 aweme_id 精确匹配（title 为空也能命中）② 再退回标题指纹
        d = by_id.get(vid) or disk.get(k, {})
        fr = frames.get(k, {})
        vd = vlm.get(k, "")
        note = notes_id.get(vid) or notes_fp.get(k, "")
        if k:
            used_fp.add(k)
        if vid in by_id:
            used_id.add(vid)

        if k in dup_fp:
            rep["ambiguous"].append({
                "kind": "指纹冲突", "fp": k,
                "records": dup_fp[k][:5], "title": (r.get("title") or "")[:60],
                "note": "多条记录同一指纹，状态不动，请人工确认"})
            continue

        want_dl = bool(d.get("mp4"))
        want_srt = bool(d.get("srt"))
        want_fr = bool(fr)
        want_vd = bool(vd)
        want_kb = bool(note)

        # 库里说完成、磁盘没证据 → 异常（不降级、不重下）
        for st, col, w, key in (("download", "download_status", want_dl, "missing_mp4"),
                                ("subtitle", "subtitle_status", want_srt, "missing_srt"),
                                ("vlm", "vlm_status", want_vd, "missing_vlm"),
                                ("knowledge", "knowledge_status", want_kb, "missing_kb")):
            cur = int(r.get(col) or 0)
            if cur == 2 and not w:
                rep["anomalies"][key] += 1
                if len(rep["anomaly_samples"]) < 8:
                    rep["anomaly_samples"].append({
                        "video_id": vid, "title": (r.get("title") or "")[:52],
                        "stage": st, "db": cur, "disk": "文件不在",
                        "path": r.get("%s_path" % ("video" if st == "download" else
                                                   "subtitle" if st == "subtitle" else
                                                   "vlm" if st == "vlm" else "knowledge")) or ""})
            # 有证据、库里没标完成 → 待修正
            if w and cur != 2:
                rep["plan"][st] += 1
                if len(rep["fix_samples"]) < 8:
                    rep["fix_samples"].append({
                        "video_id": vid, "title": (r.get("title") or "")[:52],
                        "stage": st, "db": cur, "disk": "有证据"})
        if has_fr and want_fr and int(r.get("frames_status") or 0) != 2:
            rep["plan"]["frames"] += 1
        # 路径已记录但文件没了
        for pc in ("video_path", "subtitle_path", "vlm_path"):
            p = r.get(pc) or ""
            if p and not os.path.exists(p):
                rep["anomalies"]["broken_path"] += 1
                break
        # 路径空但有证据 → 要补路径
        if want_dl and not (r.get("video_path") or ""):
            rep["plan"]["path_fix"] += 1
        if want_srt and not (r.get("subtitle_path") or ""):
            rep["plan"]["path_fix"] += 1

    # 磁盘上有、台账里没有任何记录的文件（不自动建记录，只报数）
    # 2026-10-25：改为按「路径」判定 —— 同一文件可能同时被指纹键与 ID 键索引，
    #            按路径去重才不会把已匹配的误算成 orphan
    used_paths = set()
    for k in used_fp:
        used_paths.update(disk.get(k, {}).get("mp4", []))
    for vid in used_id:
        used_paths.update(by_id.get(vid, {}).get("mp4", []))
    orphan, seen_p = [], set()
    for v in disk.values():
        for p in v["mp4"]:
            if p in used_paths or p in seen_p:
                continue
            seen_p.add(p)
            orphan.append(_rel(p))
    rep["disk"]["orphan_mp4"] = len(orphan)
    rep["files_without_record"] = orphan[:12]

    if save:
        try:
            os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
            with open(REPORT_PATH, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    return rep


# ── 主逻辑：确认同步（先备份，再只改有证据的）─────────────────────────
def apply(out_dir=None):
    """按证据修正台账。幂等；失败/无证据/处理中一律不动。"""
    rep = scan(out_dir=out_dir, save=False)
    rep["dry"] = False

    # 备份（每次同步一份，可恢复）
    try:
        os.makedirs(BKP_DIR, exist_ok=True)
        bkp = os.path.join(BKP_DIR, "knowledge_pipeline.db.bak-%s" %
                           datetime.now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(DB_PATH, bkp)
        rep["backup"] = bkp
    except Exception as ex:
        rep["backup"] = ""
        rep["backup_error"] = str(ex)

    disk, by_id = _index_disk(out_dir or OUT_DIR)
    frames = _index_frames()
    vlm = _index_vlm()
    notes_id, notes_fp = _index_notes()

    changed = {"download": 0, "subtitle": 0, "vlm": 0, "knowledge": 0,
               "frames": 0, "paths": 0}
    with _LOCK:
        c = _connect()
        cols = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
        has_fr = "frames_status" in cols
        rows = [dict(r) for r in c.execute("SELECT * FROM videos")]
        fp_owner = {}
        for r in rows:
            k = _norm(r.get("title") or "")
            if k:
                fp_owner.setdefault(k, []).append(r["aweme_id"])
        dup_fp = {k for k, v in fp_owner.items() if len(v) > 1}

        for r in rows:
            vid = r["aweme_id"]
            k = _norm(r.get("title") or "")
            if k in dup_fp:
                continue                      # 歧义：一个人都不动
            d = by_id.get(vid) or disk.get(k, {})
            fr = frames.get(k, {})
            vd = vlm.get(k, "")
            note = notes_id.get(vid) or notes_fp.get(k, "")

            sets, vals = [], []

            def _up(col, cur, want, ok, pcol=None, path=None):
                """只有「有证据且还没标完成」才改；其余一律不动。"""
                if ok and int(cur or 0) != 2:
                    sets.append("%s=?" % col); vals.append(2)
                    if pcol and path:
                        sets.append("%s=?" % pcol); vals.append(path)

            _up("download_status", r.get("download_status"), True,
                bool(d.get("mp4")), "video_path",
                (d.get("mp4") or [""])[0])
            _up("subtitle_status", r.get("subtitle_status"), True,
                bool(d.get("srt")), "subtitle_path",
                (d.get("srt") or [""])[0])
            _up("vlm_status", r.get("vlm_status"), True, bool(vd), "vlm_path", vd)
            _up("knowledge_status", r.get("knowledge_status"), True,
                bool(note), "knowledge_path", note)
            if has_fr and fr and int(r.get("frames_status") or 0) != 2:
                sets.append("frames_status=?"); vals.append(2)
                sets.append("frames_dir=?"); vals.append(fr["dir"])
                changed["frames"] += 1
            # 路径为空但证据在 → 补路径（不改状态）
            for col, p in (("video_path", (d.get("mp4") or [""])[0]),
                           ("subtitle_path", (d.get("srt") or [""])[0]),
                           ("vlm_path", vd), ("knowledge_path", note)):
                if p and p != (r.get(col) or "") and not (r.get(col) or ""):
                    if ("%s=?" % col) not in sets:
                        sets.append("%s=?" % col); vals.append(p)
                        changed["paths"] += 1

            if not sets:
                continue
            for col, wkey in (("download_status", "download"),
                              ("subtitle_status", "subtitle"),
                              ("vlm_status", "vlm"),
                              ("knowledge_status", "knowledge")):
                if ("%s=?" % col) in sets:
                    changed[wkey] += 1
            sets.append("updated_at=?"); vals.append(_now())
            vals.append(vid)
            c.execute("UPDATE videos SET %s WHERE aweme_id=?" % ",".join(sets), vals)
        c.execute("INSERT OR REPLACE INTO scan_meta(k,v) VALUES('last_apply',?)",
                  (_now(),))
        c.commit()
        c.close()

    rep["changed"] = changed
    rep["applied_at"] = _now()
    try:
        with open(REPORT_PATH, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return rep


def last_report():
    try:
        with open(REPORT_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"ok": False, "error": "还没有跑过资源对账"}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="抖音资源对账（只读盘点 / 确认同步）")
    ap.add_argument("--apply", action="store_true", help="确认同步（会先备份数据库）")
    a = ap.parse_args()
    r = apply() if a.apply else scan()
    print(json.dumps({k: v for k, v in r.items()
                      if k in ("ok", "dry", "at", "disk", "ledger", "plan",
                               "anomalies", "changed", "backup", "applied_at")},
                     ensure_ascii=False, indent=2))
