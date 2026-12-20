# 工程审查依据与适用范围

版本 1 · 2026-12-19。规则 ID 与 engineering.py 输出一一对应。轴向长度、通光与机械半口径、矢高及间隙均用 mm，曲率用 mm⁻¹，波长用 µm，点列半径用 µm，畸变用 %。角度视场用度。空气物距仅指物面到首面顶点，不能替代齐焦距离或封装前端到样品的净空。

## 判定方法

- hard 对当前明确的物理模型成立，必须修正或改用正确的坐标和追迹模型。process 需结合厂家与具体装配，advice 为设计复查建议，unknown 表示缺少证据。每条保留面号与实测或计算量。screened 仅表示本层没有阻塞项。
- **domain、overlap** 对共轴顺序折射面，令 z(r)=cr²/[1+√(1−(1+k)c²r²)]+ΣA₂ᵢr²ⁱ，间隔 d(r)=t+z₂(r)−z₁(r)。实数域失败、实体中心厚度非正或共同通光半径内 d<0 为硬冲突。球面导数 cr/√(1−c²r²) 在固定 r 上随 c 单调，故只需比较中心和共同边界。偶次非球面另取 128 个径向步长，可能遗漏局部极小值。工程定型须额外解 d′=0 并携带机械外径、倒角、楔角和温漂复核。依据为矢高方程和 [1][4]。
- **frame、contact** 反射折返、坐标断点、倾斜偏心、非圆口径、特殊面或多配置须逐配置用全局坐标做实体包络和遮挡检查。接触、虚拟面、光阑共面不能仅凭零空气间隔判成实体冲突。前向普通结构的负间隔须检查顶点次序和是否有虚拟面。[1][3]
- **aperture、shop、mount** 同时看中心厚、最薄处和两面间共同径向范围，逐面交叉检查光束包络与有效孔径。口径外仍要给压圈、止口、隔圈、防反射消光和定心基准留空间。光阑位置影响入瞳与边场主光线，应联动检查镜筒、渐晕和相对照度。process.center_mm、edge_mm、air_mm 来自项目或供应商，未给定不填经验阈值。试优化将间隙不足作为残差，筛选再按实际尺寸复查。Optimax 的公差表限定于其优选材料和适用面速比，不能外推为全行业能力。[1][2][4]
- **asphere** 先通过球面弯曲、分片和光阑调节，再释放二次曲面与必要的低阶项。按有效口径和全口径分别评价矢高、最佳拟合球偏离、斜率、局部曲率与拐点。核实模压、抛光、车削材料适用性、刀具可达性与零位检测方案。平面与近半球面应单独核查检测基准和边缘崩口。[3][4]
- **bond** 共用面需相同界面形状，明确是否真实胶合或光胶。读取相同温度区间的 AGF ED 数据比较热膨胀差，单位 ppm/K。估算自由差应变 |Δα|·10⁻⁶·|ΔT|，不能由此推定许用强度。胶层厚度、固化收缩、口径、边缘应力、湿热、光谱透过和材料模量需一并确认。检查脱胶、胶体内聚破坏与玻璃断裂风险，大温差项目需热机耦合分析和试验。[5]
- **glass** 目录存在仅证明有折射率等计算数据。按供应商推荐清单、停产状态、熔次、口径、条纹、内透过和交期询价。替换时跟踪 n、V、相对部分色散和 dn/dT，重新优化并复算实际波段。不要静默将旧牌号改成同名新牌号。[6]
- **trace** 比对各视场、波长及瞳面采样的实追成功率、渐晕代码、照度与主光线。无光线到达像面为阻塞，有意渐晕需指定允许比例并按有效光线重算，禁止用极少幸存光线得到的 RMS 排名。试算缺光时不进入正常前沿。几何抽样不能证明整个连续瞳面完全通光。[1][3]
- **tolerance** 候选阶段逐参数正负扰动，固定像面，报告最坏 RMS 增量、扰动量和失追次数。默认曲率相对变化 0.001、间距变化 0.02 mm 是用于比较的数值实验。定型需用实际加工分布加入面形、楔差、偏心、倾斜、折射率与色散，明确调焦/调心补偿器、误差相关性和像质阈值后进行 Monte Carlo，报告良率置信区间。缺少这些输入时不承诺量产良率。[1][2][4]

## 资料索引

1. W. J. Smith, Modern Lens Design，原转录 PDFPAGE 24、59 与第 23 章 Tolerance Budgeting，另见第 3 章分片、分离胶合面和渐晕讨论。
2. M. Laikin, Lens Design, 3rd ed., 第 1 章，特别是 PDFPAGE 54 的楔差与磨边定位。
3. R. Liang, Optical Design for Biomedical Imaging，PDFPAGE 76、125 的非球面优化与显微物镜安装基准。
4. [Optimax 制造公差手册](https://www.optimaxsi.com/manufacturing-tolerance-chart)，参见 [有效口径](https://www.optimaxsi.com/manufacturing-tolerance-chart/clear-aperture)、[机械基准与中心厚](https://www.optimaxsi.com/manufacturing-tolerance-chart/mechanical-attributes-diameter-ct-and-sagoah)、[楔差](https://www.optimaxsi.com/manufacturing-tolerance-chart/wedge-lens) 与 [半径](https://www.optimaxsi.com/manufacturing-tolerance-chart/radius)。
5. Kaufman, Frayer, Malone & Light, Optical Engineering 63(4), 045101 (2024), [论文 DOI](https://doi.org/10.1117/1.OE.63.4.045101)，[公开技术报告](https://www.osti.gov/servlets/purl/2405121)。
6. [SCHOTT Optical Glass](https://www.schott.com/en-gb/products/optical-glass-p1000267/downloads) 的 Positive List 说明和批次玻璃数据。
