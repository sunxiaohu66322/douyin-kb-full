import importlib.util, time
f = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板路由.py"
spec = importlib.util.spec_from_file_location("r", f)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
for i in range(3):
    t0=time.time(); r=m._media_list({}); dt=time.time()-t0
    print("第%d次  %.2fs  items=%d  videos=%d images=%d" % (i+1, dt, len(r.get("items") or []), r["counts"]["videos"], r["counts"]["images"]))
