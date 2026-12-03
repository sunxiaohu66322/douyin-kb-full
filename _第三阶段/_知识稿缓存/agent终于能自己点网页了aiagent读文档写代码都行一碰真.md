HERMES AGENT 浏览器自动化工具集核心功能详解  
核心要点：  
1. 支持多提供商云浏览器配置（Browser use、Browser base、Firecrawl三选一），无需本地安装浏览器即可使用云端托管Chromium。  
2. 本地浏览器直连功能，通过CTP接入Chrome/Brave Edge实现直接操作，支持快速验证和测试场景。  
3. 云反爬支持默认集成隐身住宅代理和验证码自动解决能力，降低反爬拦截风险。  
4. 持久云端登录态，复用Cookie和本地存储数据进行跨对话操作，提升自动化效率。  
5. 对话隔离功能，每个任务独立使用专属浏览器对话，避免冲突和干扰。  
6. 视觉分析能力，支持截图加AI分析理解图表、验证码等动态内容，辅助识别隐藏信息。  

可照做的步骤：  
1. 在波浪线斜槓點和MIS斜槓點ENV裡添加指定配置行（如BALTURF ESE API KG或BOS R-BASE API CACRE），具体格式为`加一行<参数名>`。  
2. 根据所选方案设置密钥，例如：  
   - 对于Browser use，填写`BALTURF ESE API KG`；  
   - 对于Browser Base，填写`BOS R-BASE API CACRE`；  
   - 对于FireCrawl，填写`BOS R-BASE PROJECT ID`。  
3. 选择云浏览器服务后，在配置中指定工具类型（如Browser use或Browser base），并运行Hermes Setup2S以匹配工具配置。  

适用场景：  
- 适用于Web自动化测试、数据抓取和登录验证等场景，特别是处理动态内容、实时数据和反爬拦截的复杂需求。