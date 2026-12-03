import os,json
# 找知识库真实位置
for p in ["视频知识库/数据","视频知识库","数据/知识库","知识库"]:
    if os.path.exists(p):
        print(p,"→",os.listdir(p)[:10])
print("--- VLM产物数 ---")
print(len(os.listdir(r"J:\抖音视频\_理解")) if os.path.exists(r"J:\抖音视频\_理解") else "MISSING")
print("--- 第2轮知识稿 ---")
d="_闭环测试/2-知识稿"
print(len(os.listdir(d)), os.listdir(d)[:3])
