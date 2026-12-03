# -*- coding: utf-8 -*-
"""重建 FTS 索引（换 trigram 分词器），并验证中文检索真的能命中。"""
import importlib.util, sqlite3

P = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音知识库向量.py"
s = importlib.util.spec_from_file_location("kb", P)
kb = importlib.util.module_from_spec(s)
s.loader.exec_module(kb)

VEC = r"I:\DSHHome\douyin_kb\kb_vec.sqlite"
c = sqlite3.connect(VEC)
c.row_factory = sqlite3.Row

# 旧表用的是 unicode61 —— 中文不可检索，整表重建
c.execute("DROP TABLE IF EXISTS kb_fts")
c.commit()
c.close()

# 让 kb.vecdb() 的 _schema 用新分词器建表
c = kb.vecdb()
cols = c.execute("PRAGMA table_info(kb_fts)").fetchall()
print("kb_fts 已重建，列:", [r[1] for r in cols])

# 回灌全部文档
rows = c.execute("SELECT id,title,transcript,summary FROM kb_docs").fetchall()
n = 0
for r in rows:
    c.execute("INSERT INTO kb_fts (title,transcript,summary,doc_id) VALUES (?,?,?,?)",
              (r["title"] or "", r["transcript"] or "", r["summary"] or "", str(r["id"])))
    n += 1
c.commit()
print("回灌 %d 条" % n)

print("\n=== 分词器实测 ===")
for t in ("开源", "开源项目", "codex", "hermes", "视频"):
    try:
        r = c.execute("SELECT COUNT(*) FROM kb_fts WHERE kb_fts MATCH ?",
                      ('"%s"' % t,)).fetchone()[0]
        print("  MATCH \"%s\" → %d" % (t, r))
    except Exception as e:
        print("  MATCH \"%s\" 报错: %s" % (t, e))
c.close()

print("\n=== 端到端检索（kw 模式）===")
for q in ["开源项目", "codex", "视频解析", "知识库"]:
    r = kb.search(q, limit=3, mode="kw")
    print("「%s」→ %d 条" % (q, r.get("count", 0)))
    for it in r.get("items", [])[:3]:
        print("    kw=%.2f | %s" % (it["kw"], it["title"][:50]))
