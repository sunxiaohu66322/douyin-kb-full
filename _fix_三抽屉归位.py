# -*- coding: utf-8 -*-
"""把三个抽屉（口令/进度队列字幕/环境浏览器登录）从「pane 之外」搬进 p-pipe 内部。

根因：p-pipe 在 707 行就 </div> 关了，1195-1282 的三个 <details> 落在两个 pane 之间，
     不属于任何 .pane-body → go() 切页签时它们不隐藏，任何页签底下都能看到三行。
做法：整块（含上面的注释）剪切，插到 p-pipe 收尾 </div> 之前；其余一字不动。
"""
import io, os, sys

P = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板.html'
raw = open(P, 'rb').read()
bom = raw.startswith(b'\xef\xbb\xbf')
text = raw.decode('utf-8-sig')
lines = text.split('\n')

def find(pred, start=0):
    for i in range(start, len(lines)):
        if pred(i, lines[i]):
            return i
    return -1

# 1) 定位三个抽屉块：从「抽屉①（2026-10-20）」注释行 到 第三个 </details>
i_block_start = find(lambda i, l: '抽屉①（2026-10-20）' in l)
assert i_block_start > 0, '找不到抽屉① 注释'
# 第三个 </details>：从 block_start 起数第 3 个
cnt = 0
i_block_end = -1
for i in range(i_block_start, len(lines)):
    if lines[i].strip() == '</details>':
        cnt += 1
        if cnt == 3:
            i_block_end = i
            break
assert i_block_end > i_block_start, '数不到三个 </details>'
block = lines[i_block_start:i_block_end + 1]
assert sum(1 for l in block if '<details' in l) == 3, '块里不是三个抽屉'

# 2) 定位 p-pipe 的收尾 </div>（在 p-vlm 之前、低缩进的那个）
i_vlm = find(lambda i, l: 'id="p-vlm"' in l)
assert i_vlm > 0
i_pipe_close = -1
for i in range(i_block_start - 1, -1, -1):          # 抽屉块在 p-pipe 收尾之后 → 往前找
    if lines[i].rstrip() == '  </div>':
        i_pipe_close = i
        break
assert i_pipe_close > 0, '找不到 p-pipe 收尾 div'

print('抽屉块: %d..%d (%d 行)' % (i_block_start + 1, i_block_end + 1, len(block)))
print('p-pipe 收尾: %d 行 -> %r' % (i_pipe_close + 1, lines[i_pipe_close]))

new = lines[:i_pipe_close] + block + lines[i_pipe_close:i_block_start] + lines[i_block_end + 1:]

# 3) 那句已失效的 <!-- /p-pipe --> 标记换成说明
for i, l in enumerate(new):
    if l.strip() == '<!-- /p-pipe -->':
        new[i] = '  <!-- /p-pipe（三个抽屉已移入 pane 内部，见上方） -->'

out = '\n'.join(new)
data = out.encode('utf-8')
if bom:
    data = b'\xef\xbb\xbf' + data
open(P, 'wb').write(data)
print('写回完成: %d 行 -> %d 行' % (len(lines), len(new)))
