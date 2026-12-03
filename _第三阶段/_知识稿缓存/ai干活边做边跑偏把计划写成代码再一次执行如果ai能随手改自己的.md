DeepSeek哈希官网四种模式配置文件结构详解  

核心要点：  
1. DeepSeek哈希官网的四个模式对应不同的配置目录路径：Standard模式位于agent-presets/standard/下，Code模式在agent-presets/code/下，Minimal模式在agent-presets/minimal/下，Creator Mode模式（官方名称为Cordis）在agent-presets/cordis/中。  
2. 每个模式的核心配置文件包括preset.yml和agent.cordis.yml等子目录内容，具体如下：standard/含skills/、preset.yml；code/含run-code工具链；minimal/含persistent shell和file editor；cordis/含dsh tool cordis等插件。  
3. 模式之间的差异在于配置表而非功能分支，例如标准模式挂载更多插件项（如技能清单），而创作者模式专注于读写运行时的能力（如agent.cordis.yml文件）。  
4. 创作者模式的独特之处：其文件夹名codis和子目录skills/直接映射到具体配置项，与官方注释中"读写正在运行的插件系统的能力"一致。  
5. 所有模式基于相同路径结构（agent-presets/），便于后续操作和验证配置有效性；终端窗口显示的路径agent-presets/cordis/及文件夹（如skills/、preset.yml）可直接用于部署或修改。  

本条无可照做步骤  

适用场景：  
- 适用于技术团队快速理解DeepSeek哈希官网模式设计，指导AI系统配置和部署。  
- 作为参考指南处理相关配置文件，特别是用于后续制作和调试。  
- 快速部署时检查路径结构及配置文件位置，确保项目一致性。