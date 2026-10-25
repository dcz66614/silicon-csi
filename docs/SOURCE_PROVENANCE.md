# Source Provenance

External sources are registered here before any code or design is reused.
`copied_code` must remain `NO` until a license audit approves copying.

| source_id | title | url | checked_date | purpose | license_status | copied_code | notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R01 | FonaTech/TCAD-Simulator | https://github.com/FonaTech/TCAD-Simulator | 2026-10-23 | 工艺工序抽象、网格状态与快照机制、配方结构与材料编码参考 | MIT | NO | 仅参考 Recipe 规范与工序抽象思路，不复制代码；避免单文件臃肿架构 |
| R02 | ALEX8642/wafer-rootcause | https://github.com/ALEX8642/wafer-rootcause | 2026-10-23 | 标签隔离规范、受控故障注入、跨种子敏感性检验与评测防泄漏 | MIT | NO | 借鉴 PublicCase 与 PrivateTruth 物理分目录及固定 seed 协议，不引入外部 MES 依赖 |
| R03 | ViennaTools/ViennaPS | https://github.com/ViennaTools/ViennaPS | 2026-10-23 | 表面形貌演化复杂度认知、二维工艺建模边界与科学诚实性约束 | GPL-3.0-only | NO | 现版本为 GPLv3（历史 < v4.3.0 曾为 MIT）；禁止引入 C++ 依赖、Monte Carlo 或复制代码以防传染 |
| P01 | Wafer Defect Root Cause Analysis with Partial Trajectory Regression | https://arxiv.org/abs/2507.20357 | 2026-10-23 | 多步变长工艺流程的缺陷溯源理论与工艺轨迹归因 | CC BY 4.0 | NO | 理论参考工序时序因果与轨迹归因概念；不使用其复杂回归模型，不挪用其实测指标 |
| P03 | Counterfactual-based Root Cause Analysis for Dynamical Systems | https://arxiv.org/abs/2406.08106 | 2026-10-23 | 动态系统中的反事实根因推断机制与成对重放验证 | arXiv.org perpetual non-exclusive | NO | 指导“修复候选异常并在相同随机扰动下重放”的反事实闭环验证，严格保持环境条件恒定 |
| R04 | PlanarProcess | https://github.com/ignamv/PlanarProcess | 2026-10-23 | 版图（Layout）到工艺（Process）再到截面（Cross-Section）映射概念 | GPL-3.0-only | NO | GPLv3 许可证；仅参考几何区段投影映射抽象，自主实现网格矩阵逻辑，不复制任何源码 |
| R05 | LithographySimulator | https://github.com/quarterwave0/LithographySimulator | 2026-10-23 | 光刻前向成像模型、误差源与现实光学仿真复杂度边界 | LGPL-2.1-only | NO | LGPL-2.1 许可证；MVP 严格采用确定性二值几何掩模开窗，不引入真实波动衍射与抗蚀剂动力学 |
| R06 | wafer-process-sim | https://github.com/GhostRuins/wafer-process-sim | 2026-10-23 | 合成数据生成、物理约束及 SPC/工艺仪表盘交互逻辑 | UNKNOWN | NO | 仓库及工程配置中无 LICENSE 文件（许可证 UNKNOWN），受默认著作权保护，严禁复制任何源码 |
| R07 | ViennaPS-HBM | https://github.com/haomingkoo/ViennaPS-HBM | 2026-10-23 | 高级 HBM 多道工序在二维截面上的连续演化与形貌测量对照 | Proprietary Source-Available | NO | 专有源码可用许可证（仅限个人非商业评估，禁止组织或分发使用）；严格设立防火墙，禁止任何复用 |
| P04 | ViennaPS: A flexible framework for semiconductor process simulation | https://doi.org/10.1016/j.softx.2025.102453 | 2026-10-23 | 工业级表面拓扑演化（Level Set / Ray Tracing）复杂度基准参考 | CC BY 4.0 | NO | 用于确立本项目二维网格列式假说的技术边界与免责声明，避免把玩具级模拟误导宣传为生产 TCAD |
| P05 | Inverse mask design for interference lithography using automatic differentiable wave propagation | https://arxiv.org/abs/2608.05488 | 2026-10-23 | 区分单工序掩模逆向设计与全流程故障反向溯源的本质差异 | CC BY 4.0 | NO | 划定技术边界，防止系统偏向复杂的自动微分光学逆问题，坚持全流程离散假设枚举与似然评估路线 |
| O01 | Streamlit Command Line Installation | https://docs.streamlit.io/get-started/installation/command-line | 2026-10-23 | 本地单机 Web UI 部署与命令行启动指引 | Apache-2.0 | NO | 官方文档指导本地单机 localhost 交互界面开发，零外部网络请求，零云端 API 依赖 |
| O02 | SciPy Multidimensional image processing (ndimage) | https://docs.scipy.org/doc/scipy/tutorial/ndimage.html | 2026-10-23 | 二维离散网格的形态学操作、连通域分析与几何度量辅助工具 | BSD-3-Clause | NO | 仅用于终态金属连通性检测与形态学度量计算，核心工艺演化由自主编写的二维矩阵规则执行 |
| P02 | Cross-Process Defect Attribution using Potential Loss Analysis | https://arxiv.org/abs/2508.00895 | 2026-10-23 | 跨工艺缺陷归因与潜在损失分析（PLA）方法理论 | CC BY 4.0 | NO | 论文理论参考；用于启发工序参数偏差与下游结构残差的量化关联，不套用其具体回归模型 |
| O03 | Process Simulation and Virtual Fab (TU Wien) | https://www.iue.tuwien.ac.at/activities/process-simulation-and-virtual-fab | 2026-10-23 | 真实 TCAD 在刻蚀、沉积、光刻方面的定位、物理限制与术语规范 | Academic / All Rights Reserved | NO | 官方研究网站概览；用于规范刻蚀选择比、沉积方向性、平坦化等专业术语，确立学术边界 |

---

## 对本项目的设计启示

### R01 (FonaTech/TCAD-Simulator)
1. **状态矩阵与材料编码：** 采用离散二维网格（`grid[z, x]`）与整数材料枚举（0=AIR, 1=SI, 2=OXIDE, 3=METAL, 4=RESIST）作为物理世界状态的核心表达，直观且便于矩阵运算。
2. **标准化工序流水线：** 将复杂制造抽象为确定性 Recipe 步骤序列（INIT、DEPOSIT、COAT、PATTERN、ETCH、STRIP、CMP），每步输出深拷贝快照支撑时间轴回放。
3. **架构解耦教训：** 吸取其单文件庞大脚本难以维护的教训，本项目严格拆分为 `core/`、`cases/`、`diagnostics/` 与 `ui/` 多层解耦架构。

### R02 (ALEX8642/wafer-rootcause)
1. **真值物理隔离机制：** 将公开观测（`data/cases/` 下的 `PublicCase`）与私有真实故障（`data/private/` 下的 `PrivateTruth`）分目录存储，在架构层面物理隔绝诊断器的标签泄漏。
2. **确定性异常注入：** 将故障定义为工序参数的临时覆写规范（`FaultSpec`），结合独立派生的伪随机子流（`SeedSequence`），确保任意案例均可精确重现。
3. **分层数据集评测协议：** 严格遵循开发集（DEV，种子 0–199）、验证集（VAL，种子 10_000–10_099）与测试盲测集（TEST，种子 20_000–20_099）的无偏评测规范，严禁对测试集反复微调。

### R03 (ViennaTools/ViennaPS)
1. **正视物理建模真实难度：** 深入认识到工业级表面演化基于隐式 Level Set 场和 Monte Carlo 粒子通量，确立本项目在 `MODEL_ASSUMPTIONS.md` 中的科学诚实定位。
2. **坚持列式几何近似：** MVP 锁定简单垂直列式离散操作（无保形沉积、理想 CMP 平坦化），满足标准 CPU 毫秒级求解，避免陷入高维偏微分方程的算力泥潭。
3. **严格防范许可证污染：** ViennaPS 当前版本为 GPLv3，本项目坚持 Clean-Room 自主编码，不引入任何 C++ 依赖或第三方代码片段，确保发布自由。

### P01 (arXiv:2507.20357)
1. **工艺时序因果链追踪：** 明确半导体最终缺陷往往由远早于终态检测的上游某道工序引发，单纯的终端静态图像分类无法实现根本原因溯源。
2. **工序局部轨迹归因思想：** 借鉴部分轨迹回归的核心概念，通过沿工艺时序向前追溯候选异常步骤，构建面向工序参数扰动的因果反向推断。
3. **针对性候选假设空间：** 指导诊断器在名义 Recipe 的关键节点系统化枚举可能偏离（如光刻偏移、过度刻蚀、欠沉积与颗粒阻挡），替代无先验的盲目搜索。

### P03 (arXiv:2406.08106)
1. **反事实重放优于单纯相关性：** 建立“假如修复该异常并重放工艺后系统是否恢复名义目标”的反事实闭环验证，避免仅凭似然得分高低做出虚假诊断。
2. **反事实解释的双重充分条件：** 严守因果逻辑——候选故障必须先能在正向模拟中拟合当前异常观测，且在撤销故障后能消除目标残差，两者同时满足方可视为根因成立。
3. **公共随机数（CRN）配对控制：** 反事实重放必须复用相同随机种子与未受控扰动，杜绝因重新抽样环境噪声造成的“假象修复”。

### R04 (PlanarProcess)
1. **几何投影概念借鉴：** 学习将平面掩模设计（x 轴开窗区间）转换为垂直截面几何材料变化的离散映射方法。
2. **二值遮蔽开窗机制：** 将光刻步骤简化为抗蚀剂在指定区间的阻挡与清除，确保算法在离散数组上保持确定的不变量。
3. **保持概念级借鉴：** 遵守 GPLv3 许可证边界，不借用其任何源码实现，纯自研二维几何列扫描算法。

### R05 (LithographySimulator)
1. **合理划定 MVP 复杂度边界：** 认识到严格物理光学（数值孔径 NA、相干度、部分相干成像及薄膜干涉）需要极高计算量，MVP 果断排除波动光学。
2. **离散几何扰动表征：** 将光刻缺陷纯粹量化为横向掩模平移（`mask_shift`），既直观反映对准误差，又可完全通过 CPU 毫秒级重放验证。
3. **无外部依赖纯净度：** 规避 LGPL-2.1 组件对打包与分发带来的潜在约束，前向模型完全基于标准 Python 与 NumPy。

### R06 (GhostRuins/wafer-process-sim)
1. **观测噪声模型设计：** 吸收其合成数据中对物理测量引入观测扰动（如固定概率材料标签翻转、高斯测高噪声）的方法，避免盲测过于平凡。
2. **工艺旅行单可视化：** 借鉴制造工单记录（Travel Log）与微观截面逐步推进的联动仪表盘，优化用户交互体验。
3. **严防无许可风险：** 鉴于该仓库许可证为 UNKNOWN（默认保留全部权利），严格禁止复制任何代码、文档或配置，仅吸收功能概念。

### R07 (ViennaPS-HBM)
1. **多道连续工艺编排：** 参考其三维深孔与微通孔（Via）制造工序链路，验证了本项目基准 Recipe（via_basic_v1：氧化→开窗→刻蚀→剥离→金属沉积→CMP）的代表性。
2. **微观结构度量指标：** 借鉴关键尺寸截面差、残留深度及平坦化终止平面的几何度量规范。
3. **排他性专有许可隔离：** 该仓库标注专有源码可用许可（禁止组织使用与分发），本项目设立绝对代码防火墙，零引用、零复制代码。

### P04 (SoftwareX ViennaPS Paper)
1. **建立工业与教学模型的明确分界：** 将学术界前沿的连续介质拓扑演化方法作为基准，在文档中详尽陈述列式简化模型的 10 大假设与局限性。
2. **强制合成数据水印：** 输出的所有截面渲染图与分析报告均强制标注“SYNTHETIC DATA / NOT A REAL MICROGRAPH”，坚守学术与工程伦理。
3. **不变量驱动验证：** 借鉴其严格的物理拓扑守恒思想，为本项目设计网格材料不变量、单调填充与不可刮穿基底 Si 的单元测试集。

### P05 (arXiv:2608.05488)
1. **技术范式明确区分：** 严密区分“单张掩模的逆向波前优化（Inverse Mask Design）”与“全工艺流程的离散根因诊断（Process RCA）”，避免概念漂移。
2. **坚持可解释生成枚举路线：** 放弃基于神经网络与自动微分的黑盒优化，采用透明的物理前向生成枚举、似然评分与反事实重放。
3. **类别平衡先验设计：** 纠正假设空间中候选参数数量不均对后验概率的偏差，按故障大类平摊先验权重，保证诊断公正性。

### O01 (Streamlit Docs)
1. **单机本地优先交互：** 确立基于本地 localhost 的交互界面，用户无需网络、无需注册、无需 API Key 即可完整运行所有功能。
2. **轻量工作台状态管理：** 利用 Streamlit 会话状态解耦案件浏览、主动探针查询与反事实对比三个阶段，降低复杂度。
3. **服务层数据屏障：** 前端页面仅通过 Application Service 访问受限公开数据，严格禁止 UI 视图层直接触碰私有真值存储。

### O02 (SciPy ndimage Docs)
1. **连通域拓扑检测：** 使用 `scipy.ndimage.label` 快速判定最终通孔金属层的连通性，准确检出断路（open）与过桥短路（bridge）缺陷。
2. **距离变换与轮廓度量：** 借助形态学梯度与距离变换工具计算两幅截面的几何偏差距离，为主动检测与反事实评估提供客观度量。
3. **辅助定位原则：** 明确 ndimage 仅作为只读度量与分析工具，前向工艺模拟状态变迁完全由确定性核心算子驱动。

### P02 (arXiv:2508.00895)
1. **跨工序潜在损失评估：** 借鉴潜在损失分析思想，量化评估单一上游工序偏差向后续工艺扩散并形成终态缺陷的因果影响。
2. **多指标联合目标函数：** 在似然与残差评估中综合考量二维图像似然项与离散测高测点误差，提升诊断稳健性。
3. **多阶段主动探针指引：** 为 V1.1 扩展基于动态规划/信息增益的主动测量探针推荐提供理论思路。

### O03 (TU Wien Process Simulation & Virtual Fab)
1. **行业规范术语校准：** 吸收真实微电子制造中关于薄膜沉积、干法刻蚀选择比、CMP 截断的专业规范表述。
2. **工程仿真免责边界：** 规范项目对外声明，明示模拟结果仅用于算法验证与教学，不构成任何真实洁净室工艺指导。
3. **微观逆向诊断聚焦：** 明确项目核心价值在于“微观截面逆向工程”而非全晶圆宏观良率预测，保持技术目标高度聚焦。

---

## 依赖库开源许可证审计（T24 / 发布候选）

按照项目书附录 B（研究与许可证记录声明）以及第 14、16.3 节的合规要求，对项目 `pyproject.toml` 及 `uv.lock` 锁定的直接运行时依赖与开发依赖进行了完整开源许可证审计。

### 1. 直接依赖许可证清单

| 依赖包名 | 类型 | 解析版本 | 声明许可证 | 许可证分类 | 传染性/Copyleft | 审计结论 |
| --- | --- | --- | --- | --- | --- | --- |
| `numpy` | runtime | 2.4.3 | BSD-3-Clause | 宽松型 (Permissive) | 无 | 合规，允许自由商业/学术二次分发 |
| `scipy` | runtime | 1.17.1 | BSD-3-Clause | 宽松型 (Permissive) | 无 | 合规，内部捆绑的 OpenBLAS/LAPACK 亦为 BSD 协议 |
| `pydantic` | runtime | 2.13.4 | MIT | 宽松型 (Permissive) | 无 | 合规，纯宽松开源组件 |
| `streamlit` | runtime | 1.66.1 | Apache-2.0 | 宽松型 (Permissive) | 无 | 合规，包含明确专利授权与免责条款 |
| `plotly` | runtime | 7.1.0 | MIT | 宽松型 (Permissive) | 无 | 合规，纯宽松开源组件 |
| `Pillow` | runtime | 12.3.0 | MIT-CMU / HPND | 宽松型 (Permissive) | 无 | 合规，历史 MIT 变体，无传染性 |
| `PyYAML` | runtime | 6.0.3 | MIT | 宽松型 (Permissive) | 无 | 合规，纯宽松开源组件 |
| `pytest` | dev | 9.1.1 | MIT | 宽松型 (Permissive) | 无 | 合规，仅用于开发测试阶段 |
| `ruff` | dev | 0.17.2 | MIT / Apache-2.0 | 宽松型 (Permissive) | 无 | 合规，仅用于开发代码规范检查 |

### 2. 许可证兼容性与 Clean-Room 审计结论

1. **零 Copyleft 污染：** 项目依赖树中**完全不存在** GPL-2.0、GPL-3.0、AGPL 或 LGPL 等具有源码传染性的许可证组件。所有运行时与开发环境组件均采用宽松型开源协议（BSD-3-Clause, MIT, Apache-2.0, HPND）。
2. **外部设计参考隔绝：**
   - R03 (ViennaTools/ViennaPS) 与 R04 (PlanarProcess) 虽然采用 GPLv3 许可证，但本项目仅吸收其论文及高阶几何概念设计，**未复制、未引用、未反编译、未动态链接任何代码片段**（`copied_code = NO`）。
   - R05 (LithographySimulator) 采用 LGPL-2.1 许可证，本项目未引入该库，光刻开窗逻辑由自主编写的二维矩阵列操作实现。
   - R07 (ViennaPS-HBM) 为专有源码可用许可，本项目已建立严格防火墙，零引用。
3. **主项目 LICENSE 状态：**
   - 仓库根目录保留有官方 `LICENSE` 声明文件。
   - 按照项目书第 14 节规定，开发阶段采用合规占位声明（Copyright 2026 Silicon CSI contributors），发布前可自由选择以 MIT 或 Apache-2.0 协议向社区开放，不存在任何外部许可证法务阻碍。
