---
aweme_id: 7676825024041686969
title: 第33集：HermesAgent接入BrowserSkill Hermes 接入BrowserSkill 后，不只是能“看网页”，而是可以复用真实浏览器登录态，让 Hermes 从……版本过低，升级后可展示全部信息
kind: 教程
verify_at: 2026-10-12 02:47:03
---

# 第33集：HermesAgent接入BrowserSkill Hermes 接入BrowserSkill 后，不只是能“看网页”，而是可以复用真实浏览器登录态，让 Hermes 从……版本过低，升级后可展示全部信息

如何让AI Agent使用真实浏览器登录态访问数字工作环境  

核心要点：

1. Hermes Agent接入BrowserSkill的核心功能是使AI Agent能使用真实浏览器登录态进入数字工作环境，通过直接集成真实浏览器环境完成浏览操作。

2. 界面布局包含蓝色顶部栏设计用于展示登录状态；功能项分类分为GitHub私有项目、个人后台系统和ModelScope页面三类，每个类别下含具体操作选项（如Issue/PR/页面状态、账号权限数据、模型版本/文件/更新）。

3. 接入步骤包括：在macros下获取browser skills CLI命令，运行BSK version下载BrowserSkill并完成BSK 0.1.9检查后执行技能启用命令进入选择界面验证登录状态。

4. 使用真实浏览器环境访问GitHub私有项目、管理个人后台数据和查看ModelScope页面资源，实现AI Agent直接操作数字工作环境的实时信息能力。

5. Hermes Agent接入BrowserSkill的核心价值在于让模型连接真实世界，AI不再仅能聊天，而是通过登录态执行任务如浏览、操作工具调用和环境交互。  

可照做的步骤：

1. 获取browser skills CLI命令：在macros目录下找到并运行指定的CLI命令，确认其可用性（见画面理解中的“browser skills CLI”标识）。

2. 运行BSK version：下载最新版本BrowserSkill，并检查BSK 0.1.9状态以确保CLI正常工作。

3. 执行技能启用命令：进入选择界面后，选择Hermes Agent和Browser Skill功能，验证登录状态（如Start、Navigate、Stop操作）。  

适用场景：数字工作环境中的AI Agent集成真实浏览器能力，特别是需要访问GitHub私有项目、管理个人账号权限数据或查看ModelScope页面资源的场景。
