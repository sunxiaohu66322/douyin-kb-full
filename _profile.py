import importlib.util, time, os, json
f = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板路由.py"
spec = importlib.util.spec_from_file_location("r", f)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

def T(name, fn):
    t0 = time.time(); r = fn(); print("  %-22s %6.2fs" % (name, time.time()-t0)); return r

print("=== 分段计时 ===")
out = T("_read_ini_path", lambda: m._read_ini_path())
files = T("os.walk(全部文件)", lambda: [os.path.join(r_,x) for r_,_d,fs in os.walk(out) for x in fs])
print("     文件数:", len(files))
mm = T("_video_meta_map", m._video_meta_map); print("     条数:", len(mm))
aw = T("_aweme_meta_map", m._aweme_meta_map); print("     条数:", len(aw))
A = T("_asset_mod 模块加载", m._asset_mod)
ex = T("资产 get_all", A.get_all); print("     条数:", len(ex))
im = T("scan_image_posts", lambda: A.scan_image_posts(out)); print("     图文:", len(im))
T("_video_url_map", m._video_url_map)
print("=== 整体 _media_list ===")
t0=time.time(); r=m._media_list({}); print("  _media_list %.2fs  items=%d" % (time.time()-t0, len(r.get("items") or [])))
t0=time.time(); r=m._media_list({}); print("  第二次 %.2fs  items=%d" % (time.time()-t0, len(r.get("items") or [])))
