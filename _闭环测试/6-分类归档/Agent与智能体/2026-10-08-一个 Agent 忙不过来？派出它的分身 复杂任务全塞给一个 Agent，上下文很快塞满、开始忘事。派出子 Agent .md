---
name: 一个agent忙不过来派出它的分身复杂任务全塞给一个agent上
title: Agent分身处理大型网站任务
category: Agent与智能体
grade: A
tags: [知识库与检索, 本地部署与工具, 编码助手, 任务分配, Agent管理]
aweme_id: 7692811911691308351
source: 抖音
classified: 2026-10-12 00:06:53
---

# Agent分身处理大型网站任务

> 通过拆分任务页面、配置子Agent和主Agent，避免上下文爆炸，提升大型网站任务处理效率

1. 使用`task_split`参数将多个页面的网站任务拆分为独立子任务，每个页面单独设置对应规则；  
2. 主Agent仅负责分配和验收任务，不存储中间过程，配置参数`only_assign_and_verify=True`以确保高效处理；  
3. 每个子Agent需严格配置`context_limit`避免上下文爆炸，防止信息过载；  
4. 创建子Agent时指定页码范围（如`agent.create_sub_agents(page_range=1-5)`）；  
5. 详细说明任务目标和遵守规则以确保分身有效；  
6. 避免过早拆分任务，优先保证每个部分独立。  
可照做的步骤：定义拆分规则将任务按页码划分（如每5页为子任务），执行`agent.create_sub_agents(page_range=1-5)`创建子Agent，设置主Agent参数`only_assign_and_verify=True`，并确保各子Agent的上下文限制合理。适用于处理有十几页的网站时单个Agent效率低下的场景。

---

## 原始素材

- 视频：`J:\抖音视频\2026-10-07_一个 Agent 忙不过来？派出它的分身 复杂任务全塞给一个 Agent，上下文很快塞满、开始忘事。派出子 Agent .......mp4`
- 字幕：`J:\抖音视频\2026-10-07_一个 Agent 忙不过来？派出它的分身 复杂任务全塞给一个 Agent，上下文很快塞满、开始忘事。派出子 Agent .......srt`
