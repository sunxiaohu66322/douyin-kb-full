# AI 画界面总是变样？一份开源文件锁住 该开源工具可将视觉规范拆分为机器可读的YAML格式数值内容与人可理解的说明内容，供AI读取使用以稳定AI生成界面的统一风格，同时自带检查、对比、导出功能，可排查规范修改错误，也可导出为前端可用格式。
#AI #开源 #AI工具 #前端开发 #设计系统

## 画面理解（qwen3-vl:2b）

1. 画面在讲什么（一句话）：GitHub界面展示DESIGN.md文件内容及其结构化规范与可复用方法。  
2. 出现的文字/字幕（逐条抄下来，不要概括）：  
- DESIGN.md Public  
- The Format 格式/样式  
- .agents/skills  
- 5 Branches  
- 5 Tags  
- release: 0.4.0 (#161)  
- Getting Started 开始吧  
- Validate a DESIGN.md against the spec, catch broken token references, check WCAG structural findings all as structured JSON that agent can action.  
- feat(cli): ship @google/design.md CLI  
- fix: resolve spec.md from the CLI ent  
- docs: set up licensing and headers (partially visible)  
- .github/workflows  
- examples  

3. 画面里的关键物件、界面、图表：GitHub的页面界面，显示DESIGN.md文件的基本信息（如分支数、标签数），文件结构列表（包括agents/skills等目录）以及规范内容。  
4. 这条视频的可复用点（能当素材/能照做的方法）：DESIGN.md的标准格式，包含字体、按钮样式等设计元素；验证流程中检查令牌引用和WCAG要求的规范化方法；使用CLI工具进行配置与验证的方法论。

## 字幕对照

总算等到了啊,兄弟们。
AI画界面反复变样这老毛病,
让一份开源文件给暗住了。
他干的事很直接,
把整套视觉规范写进一份文件。
AI每次动手前先读它,
出来的东西就是一套的。
他的思路挺巧,
把一份规范拆成两半,
一半给机器看,
一半给人看,
给机器的那半,
用YAML写好颜色,
字号,
间距这些确定值,
AI直接读数字,
不用猜,
给人的那半用说明文字讲清为什么这么定
方便团队改
同一份文件同时未给人和AI
风格自然就锁死了
它还自带检查
对比
导出三套命令
改错了能查出来
也能直接导出成前端能用的格式
记住它
没准你会用到
