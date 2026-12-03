import importlib.util, time
f = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板路由.py"
spec = importlib.util.spec_from_file_location("r", f); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
for i in range(3):
    t0=time.time(); r=m._media_list({}); print("  第%d次 %.2fs items=%d" % (i+1, time.time()-t0, len(r.get("items") or [])))
