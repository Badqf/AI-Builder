# Blueprint DSL v1 规范（含精装装饰、多组立面窗与金饰收边语法）

> 状态：**已实现、可独立运行**，2026-12-23 多组立面窗与金饰收边版（同一体量可有多组不同立面的 `windows`；普通老虎窗山尖随屋顶木色、仅 `crown` 中央主窗用强调色金顶；沿用圆窗、主次老虎窗、非对称双体量、多道腰线、贴墙壁柱、窗顶山花、扶壁/壁柱整根避让门窗、`gable` 山墙浮雕、红玻璃圆盘玫瑰、锚定墙顶的菱形顶饰，以及可选低矮通长第三 `hall` 侧殿）；另有不写存档的本地模型生成实验（`tools/dsl_generate.py`，已在单厅与一主一从 brief 上真实编译出带墙面/山墙浮雕的版本，提示与范例已教学圆盘玫瑰、可选侧殿与多组立面窗，但尚未验证最新提示的真实生成或多体量自动生成），尚未接入网页工坊。  
> 适用范围：当前仓库的 `tools/blueprint_dsl.py`、`tools/dsl_parser.py`、`tools/dsl_materials.py`、`tools/dsl_core.py` 与 `tools/dsl_compile.py`。  
> 原始路线图见 [BLUEPRINT_DSL_PLAN.md](BLUEPRINT_DSL_PLAN.md)；本文记录**已经落地的语法与边界**，不把规划中的能力写成现状。

## 1. 这一版是什么

Blueprint DSL 是一个面向人和模型的**受约束建筑脚本语言**。模型或人写“积木命令”，本地编译器做词法/语法解析、材料与几何校验，再确定性地展开成体素 `Blueprint`、编译报告、预览与 Minecraft 1.12.2 新存档。

- 脚本是数据，不是程序：编译器不执行脚本文本，不支持 `import`、函数、变量、表达式、循环、条件、脚本递归或任意方块坐标列表。
- 同一脚本、同一编译器版本得到相同的方块结果；没有随机装饰。
- 生成的蓝图使用既有 `render_preview.py` 渲染等轴预览/展板；`render_view_board.py` 可一次编译并输出正面/右侧/反面/左侧四帧及 2×2 四向等轴对照板；使用 `world_writer.py` 写入新存档并计算真实天光、方块光。
- **尚未接入网页工坊**。网页里的需求卡→方案→模板施工路径保持原样；DSL 目前是命令行实验功能。命令行实验生成器 `dsl_generate.py` 已能让本地 9B 按文字 brief 写单厅或“一主一从”的厅+塔脚本，把编译诊断和客观路径几何审查回喂并有限修复；它是实验闭环，不是稳定的自动建筑生成，也不修改本规范的语法、预算或几何能力。

### 1.1 当前已实现的积木

| 层 | 已实现 | 说明 |
| --- | --- | --- |
| 场地 | `site` 的 `ground` 与 `path` | 整片平地 + 最多 4 条横/纵直路，均在 `y=0` |
| 建筑模块 | `module hall`、`module tower` | 只能落地 `at y=0`，不重叠、不出场地；没有旋转/镜像、房间、连廊、楼梯、地下、庭院或花园模块 |
| 围护 | `walls`、`windows`、`door`、`roof`、`oculi` | 墙厚 1–2、勒脚、成组直窗、居中门、厅与塔的圆形侧窗、厅的人字/平顶、塔的穹顶/平顶 |
| 精装线脚 | `cornice`、`quoins`/`quoin_base`、`stringcourse`、窗 `trim`/`mullions`/`arch`/`hood`、门 `arch` | 环绕檐口、逐层交错隅石、可选的落地隅石柱脚、可选的多道外凸腰线、外凸石框、窗棂、逐层内收的尖拱、窗顶三层收分山花；厅与塔均可用 |
| 外立面节奏 | `buttresses`、`pilasters` | 沿所选外墙等距放置外扶壁或贴墙壁柱；扶壁可设宽度、高度、材料与柱帽，壁柱可设宽度、高度、柱础与柱帽；厅与塔均可用；任何一格碰到同侧门窗的柱体整根跳过 |
| 屋顶装饰 | 人字顶 `ridge`/`eaves`/`rose`/`bargeboard`/`dormers`/`crown`；穹顶 `finial`/`ribs`/`eaves` | 金色或自选屋脊、外挑屋檐、墙体色山墙三角面、圆形红玻璃玫瑰窗（红玻璃圆盘、屋面同色单格中心点与外圈，无十字金条）、对比色封檐板、双坡成排凸出老虎窗（普通山尖随屋顶木色，仅 `crown` 放大抬高的中间主窗用强调色金顶）、穹顶十字肋、外挑檐口与顶饰 |
| 山墙浮雕 | `gable bands … [ring …] [arches …] [finial …]` | 仅 `hall` 的带 `rose` 人字顶可用：两端山墙脚双石带、玫瑰半径 5 外环、两座尖拱盲拱/端（共 4 座）与屋脊下菱形顶饰；可选组合、固定顺序；顶饰锚定在最高仍有实体山墙面的层 |
| 厅内装饰 | `bookshelves`、`tables`、`benches`、`chandeliers`、`planters`、`tapestries` | 只属于 `hall`；由编译器根据房间净空自动摆位并检查冲突 |
| 塔楼 | `walls`、`windows`、`oculi`、`door`、`roof`、`buttresses`、`stringcourse`、`pilasters` | 只支持正方形塔身；塔内家具/陈设命令尚未实现 |

### 1.2 两个精装示例（已写入新存档并在真实游戏加载）

| 示例 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [oak_chapel.mcdsl](../examples/dsl/oak_chapel.mcdsl) | 1 个 `hall`：深色橡木陡人字顶、金脊、出檐、红宝石玫瑰窗、石砖檐口/隅石/扶壁金帽、蓝玻璃尖拱窗棂、尖拱石门，内有书架、4 排长椅、3 盏吊灯、花槽、挂毯 | 40×30×54 | 18,241 | 仅原版 1.12.2 材料 |
| [starlight_library.mcdsl](../examples/dsl/starlight_library.mcdsl) | `hall` 铜绿陡人字顶+玫瑰窗+扶壁 + 两座带三层尖拱长窗、深色石扶壁金冠、十字金肋穹顶与金顶饰的 `tower` | 88×43×72 | 45,458 | 含模组方块：方解石、樱花木板、深板岩砖、氧化铜等，需要带异天庄模组的 Forge 1.12.2 |

两座精装版已真实写入本地 Forge 1.12.2 的独立新存档 `DSL-白橡小礼堂-精装`、`DSL-星港双塔图书馆-精装`，均在世界列表中进入并实拍；外观实拍见 [白橡小礼堂](../docs/screenshots/dsl-oak-chapel-v2-ingame.png)、[星港双塔图书馆](../docs/screenshots/dsl-starlight-library-v2-ingame.png)。旧存档、实拍以及当时的小礼堂截图属于玫瑰窗圆盘化之前的版本；现行源码重编后两例非空方块数仍为 18,241 / 45,458，但红玻璃各由 32 增至 56，金块分别由 157 / 592 降至 91 / 526（玫瑰圆盘用红玻璃替换了金十字）。旧的 `DSL-白橡小礼堂`、`DSL-星港双塔图书馆` 存档仍保留，未被覆盖。这是历史版本外观加载与渲染层面的实测，不等同于对每一间房、每一处陈设或可通行性做了自动验收，也不代表当前重编产物已在游戏内复验。

### 1.3 历史阶段：圆窗、主次老虎窗与非对称双体量

| 示例 / 真实生成 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [generation_trial11.mcdsl](../runtime/taste-check/generation_trial11.mcdsl)（本地 `ornith-1.5-9b` 真实生成，2 次尝试后 `compiled`） | “晚钟圣堂”：34×16×40 主厅 + 西南侧 16×32×16 钟塔；主厅东西两幅巨拱窗、北墙三扇蓝圆窗、南玫瑰窗与尖拱门、三只老虎窗（中间放大抬高）、金封檐板与腰线、扶壁和完整室内；塔身南/西三层尖拱窗，东/北高处红色小圆窗，金肋穹顶金顶饰 | 72×45×66 | 32,377 | 仅原版 1.12.2 材料，13 种 |

`generation_trial11` 的预览、编译报告与生成记录分别见 [预览](../runtime/taste-check/generation_trial11.png)、[编译报告](../runtime/taste-check/generation_trial11_compile.json)、[生成记录](../runtime/taste-check/generation_trial11.json)。它是历史对照：旧版 `twilight_belltower.mcdsl` 当时为 60×43×58、25,487 个非空方块，后来依次升级为下方 1.4 的墙面浮雕版、1.5 的山墙浮雕版、1.6 的圆盘玫瑰侧殿版与 1.7 的多组立面窗金饰收边版，现行数据以 1.7 为准。`generation_trial11` 只编译、出图，**未写入游戏存档，也未做游戏内实机验收**。

### 1.4 历史阶段：墙面浮雕、柱体避让与落地隅石柱脚（多道腰线、壁柱、窗顶山花、整根跳过冲突柱、`quoin_base`）

| 示例 / 真实生成 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [twilight_belltower.mcdsl](../examples/dsl/twilight_belltower.mcdsl)（手写范例，历史阶段数值；现行版见 1.7） | 主厅抬到 18 格墙高、钟塔 34 格墙高：两体量均有两道腰线（石砖 4 层 + 金块 13 层），四角隅石启用 `quoin_base trim` 形成外挑落地柱脚；主厅南立面只在拱门两侧落 2 根带金帽的石壁柱（`every 12 offset 8` 的 2 个候选柱位均在实墙，跳过 0 根）、东西四扇巨窗的金色尖拱山花、6 根扶壁；钟塔四面 8 根通高壁柱、南/西三扇叠窗每层的金色山花；保留蓝/红圆窗、主次老虎窗、玫瑰窗与主厅室内陈设；当时在两端人字山墙加 `gable bands trim ring trim arches trim finial accent`：双石带、玫瑰石环、4 座尖拱盲拱与金色菱形顶饰 | 60×47×58 | 27,192 | 仅原版 1.12.2 材料，13 种 |
| [generation_trial13.mcdsl](../runtime/taste-check/generation_trial13.mcdsl)（本地 `ornith-1.5-9b` 真实生成，同一 brief，第 2 次尝试后 `compiled`） | “晚钟圣堂”：32×20×40 主厅 + 西南侧 16×36×16 钟塔；主厅石/金双腰线、南立面 5 根金帽石壁柱、东西四扇巨窗带金色尖拱山花、4 根扶壁、三只主次老虎窗与玫瑰窗；钟塔双腰线、四面 8 根通高壁柱、南/西各一扇三层叠窗每层各一道金山花（共 6 道）、红圆窗与金肋穹顶；主厅仍有书架、长椅、吊灯、花槽与挂毯 | 60×51×66 | 33,066 | 仅原版 1.12.2 材料，13 种 |

上一轮启用 `quoin_base` 后的 [对照预览](../runtime/taste-check/generation_trial19.png)、[展板](../runtime/taste-check/generation_trial19_showcase.png) 与 [完整报告](../runtime/taste-check/generation_trial19_report.json) 可对照“落地隅石柱脚—勒脚—腰线—壁柱/窗山花—檐口”的层次（较早的墙面浮雕基线报告仍保留为 [wall_relief_example_report.json](../runtime/taste-check/wall_relief_example_report.json)，其蓝图不含 `quoin_base`，为 26,954 个非空方块）。真实生成 `generation_trial13` 的 [预览](../runtime/taste-check/generation_trial13.png)、[展板](../runtime/taste-check/generation_trial13_showcase.png)、[脚本](../runtime/taste-check/generation_trial13.mcdsl)、[编译报告](../runtime/taste-check/generation_trial13_compile.json)、[生成记录](../runtime/taste-check/generation_trial13.json) 与 [审美诊断](../runtime/taste-check/generation_trial13_taste.json) 均已保留。此前 `generation_trial12` 的 3 次尝试因模型把圆窗放进腰线层而编译失败并降级保底，记录留在同目录作负样本；提示强化为固定安全层号后才得到 trial13。以上产物都只编译、预览与测量，**未写入游戏存档，也未做游戏内实机验收或独立视觉模型评审**；单样本成功不代表稳定通过率或网页工坊已接入。

**落地隅石柱脚 `quoin_base`（上一轮墙面细节）**：`walls` 的 `quoins <结构角色>` 后新增可选 `quoin_base <结构角色>`，必须与 `quoins` 同处一行并紧跟其后；它只作为隅石处理的显式 opt-in，不能单独出现。启用后，四角最低墙层（`y+1`）由单格角柱扩展为 2×2 的落地柱脚：角格染为 `quoin_base` 角色，另外三个格向相邻两面各外挑 1 格，与同一角落的柱础/扶壁脚对齐，形成清楚的外凸基座；向上各层仍按原规则交错长短隅石，短层只占角柱，不向外延伸。由于外凸 1 格，四个角落都需要场地余量，即使只在某侧没有墙饰也按四面计算；余量不足报 `DSL030`。旧脚本不写 `quoin_base` 时几何与方块数完全不变。报告在 `specs.walls` 新增 `quoin_base_role`（未用为 `null`），在每个模块的 `ornaments` 新增 `quoin_base` 布尔值。手写 `twilight_belltower.mcdsl` 两体量均已启用 `quoin_base trim`，该轮重编为 60×47×58、26,998 个非空方块、13 种原版材料；本轮加入山墙浮雕后为 27,192 个非空方块。这只是手写示例编译，不是新的真实模型生成结果。

### 1.5 上一轮：山墙浮雕（`gable bands / ring / arches / finial`）

| 示例 / 真实生成 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [twilight_belltower.mcdsl](../examples/dsl/twilight_belltower.mcdsl)（手写范例，上一轮历史数值；现行版见 1.7） | 在已有玫瑰窗的两端人字山墙加 `gable bands trim ring trim arches trim finial accent`：山墙脚两道石带（下道外凸、上道齐墙）、玫瑰半径 5 外凸石环、两侧尖拱盲拱共 4 座、屋脊下金色菱形顶饰；原有双腰线、壁柱、窗山花、落地隅石柱脚、圆窗、主次老虎窗与主厅室内陈设保持 | 60×47×58 | 27,192 | 仅原版 1.12.2 材料，13 种（金块 1,235） |
| [generation_trial20.mcdsl](../runtime/taste-check/generation_trial20.mcdsl)（本地 `ornith-1.5-9b` 真实生成，第 2 次尝试采用柱位重排建议后 `compiled`） | “暮色暖砂岩礼拜堂”：主堂 `32×18×40` 人字顶高 16，红玫瑰窗与自主写出的 `gable bands trim ring trim arches trim finial accent`，同时有金色屋脊/封檐板/窗山花、主次老虎窗、石砖与金块双腰线、2 根壁柱、6 根扶壁、3 扇蓝圆窗、6 只老虎窗与完整室内；偏置钟塔 `14×34×14` 高 34，有双腰线、四面 8 根通高壁柱、6 个叠层窗山花、2 扇红圆窗与金肋穹顶 | 64×47×60 | 30,682 | 仅原版 1.12.2 材料，13 种（金块 1,379） |

当时升级范例的山墙浮雕[预览](../runtime/taste-check/gable_relief_example.png)、[展板](../runtime/taste-check/gable_relief_example_showcase.png) 与 [完整编译报告](../runtime/taste-check/gable_relief_example.json) 可对照两端三角山墙的层次：玫瑰外圈是灰色石环，两侧是对称的外凸尖拱盲拱，脚下有两道水平石带，屋脊下是金色菱形顶饰；这些历史图片中的玫瑰仍是旧版金十字样式，现行圆盘样式见 1.6。真实生成 `generation_trial20` 的 [预览](../runtime/taste-check/generation_trial20.png)、[展板](../runtime/taste-check/generation_trial20_showcase.png)、[脚本](../runtime/taste-check/generation_trial20.mcdsl)、[编译报告](../runtime/taste-check/generation_trial20_compile.json)、[生成记录](../runtime/taste-check/generation_trial20.json) 与 [未校准审美诊断](../runtime/taste-check/generation_trial20_report.json) 均已保留。trial20 第 1 次约 21.79 秒编译通过，但留缝审查报 `GEN_PILLAR_CLEARANCE`，并给出主堂壁柱 `every 12 offset 9`、扶壁 `every 12 offset 13` 等安全参数；第 2 次约 16.98 秒采用建议后 `status=compiled`、无诊断、无审查意见、`fallback_used=false`。它自主写出了完整山墙浮雕，主堂 2 根壁柱/6 根扶壁、钟塔 8 根壁柱全部零跳过；钟塔没有 `gable`，报告 `specs.gable=null`。以上产物都只编译、预览与测量，**未写入游戏存档，也未做游戏内实机验收或独立视觉模型评审**；单样本成功不代表稳定通过率或网页工坊已接入。

### 1.6 上一轮：圆盘玫瑰、金饰降噪与低矮通长侧殿（历史快照）

| 示例 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [twilight_belltower.mcdsl](../examples/dsl/twilight_belltower.mcdsl)（手写范例，现行版） | `hall` 主堂 `32×18×40`（顶 y=37）+ `tower` 钟塔 `14×34×14`（顶 y=46）+ 第三模块 `hall` 侧殿 `14×10×40`（顶 y=16）；总场地 70×60 | 70×47×60 | 36,339 | 仅原版 1.12.2 材料，13 种 |

1.6 版（上一轮，历史）在 1.5 的手写山墙浮雕范例上做了四处调整，当时同步更新了测试与范例提示：

- **玫瑰窗圆盘化**：`rose` 改为连续的红色玻璃圆盘，半径 3 内仅正中心一格使用屋面同色作花心，`9 < dx²+dy² ≤ 16` 的外圈同样使用屋面材料作暗边；不再用 `ridge`/强调色绘制十字。`ridge accent` 仍是独立的金色屋脊。旧白橡/星港/示例脚本无需改语法即可重编，但可见红玻璃面增多、金块与装饰面占比相应变化；未校准审美评分规则未改，基线期望已按新几何同步。
- **金饰降噪与深色线脚**：主堂 `roof gable … height 19 ridge accent … eaves 3 … bargeboard trim`；外墙 `stringcourse trim at 4` + `stringcourse roof at 13`；钟塔 `stringcourse trim at 4` + `stringcourse roof at 13`、三层窗山花改为 `hood trim`。金色集中在屋脊、主堂东西巨窗山花与顶饰，深色木腰线和深色塔窗山花与浅石带形成明暗层次。主堂 `gable bands trim ring trim arches trim finial accent` 保留。
- **菱形顶饰锚定墙顶**：`gable … finial` 的四个收分宽度层改为锚定在最高仍有实体山墙面的层 `top_k`（自 `H-1` 向下寻找可用墙面），不再固定于绝对层 `15..18`。低屋顶旧测试几何不变；高 19、跨 32、深出檐 3 的主堂把顶饰放在实际山墙尖上，避免挂到纯屋面帽层或悬空。
- **低矮通长侧殿**：第三个模块 `module hall gallery at (18, 0, 10) size (14, 10, 40)`，与主厅共用 x 区间边界贴合，不重叠。`walls` 用砂岩主材、石砖勒脚/檐口/隅石；`windows` 仅 `south north`，`every 6 width 3 height 4 glass_blue trim trim mullions arch`；`roof gable material roof height 6 axis x eaves 0`，没有 `ridge`、玫瑰、山墙浮雕、老虎窗、柱或室内陈设。报告第三模块 `kind=hall, roof=gable, top_y=16`，`specs.roof.axis="x", height=6, eaves=0, accent_role=null`，`specs.gable=null`，`ornaments.gable_relief=false, rose=false, pilasters=0, buttresses=0, oculi=0, stringcourses=0`，`decor` 全为 0。其低矮剪影从钟塔延伸到主厅侧后，把原先两体量之间的空洞读成有意侧廊；塔后仍露出的极细草地缝被视为自然背景，不再用抬高侧殿屋顶硬遮。

1.6 版编译报告（历史快照；1.7 的现行数字见下方 1.7）：`materials` 为深色橡木木板 18,638、平滑砂岩 6,449、石砖 5,194、草方块 2,134、橡木木板 2,036、蓝色染色玻璃 1,080、金块 514、书架 144、红色染色玻璃 108、石头 30、红色羊毛 6、萤石 3、橡树树叶 3。主堂 `ornaments`：`buttresses=6, buttresses_skipped=0, window_hoods=4, oculi=3, pilasters=2, pilasters_skipped=0, stringcourses=2, stringcourse_levels=[4,13], gable_relief=true, gable_bands=2, gable_rose_frame=true, gable_arches=4, gable_finial=true, quoin_base=true, dormers=6, dormer_crown=true, rose=true, bargeboard=true`，内饰 `bookshelves_columns=36, benches_rows=4, chandeliers=3, planters=3, tapestries=2, tables=0`。钟塔 `ornaments`：`oculi=2, ribs=true, window_hoods=6, stringcourses=2, stringcourse_levels=[4,13], pilasters=8, pilasters_skipped=0, quoin_base=true`；`specs.oculi.sides=[east,north], role=rose, at=22`；`specs.windows.hood_role=trim`；无室内陈设。最终产物见 [预览](../runtime/taste-check/twilight_revision_final.png)、[展板](../runtime/taste-check/twilight_revision_final_showcase.png) 与 [完整编译报告](../runtime/taste-check/twilight_revision_final.json)。

设计取舍：本轮用独立子代理 `gpt-6-luna` 仅看预览图、不看脚本，对 A–F 六组候选做定性比较。它先指出金饰仍偏抢、塔厅之间露草地，后在 B/D/E 中推荐 D（低矮通长侧殿）为比例主次最稳、暖而克制；最终采用 D。该复评只是设计参考，不是校准后的 VLM 分数。本轮没有调用本地生成模型，未写入游戏存档，也未做游戏内验收；`gallery` 是普通 `hall` 的第三模块用法，不需要新关键字。生成器系统提示与范例消息现已说明“规模较大、强调侧廊/纵深或允许更丰富轮廓时可加一个低矮通长侧殿，小 brief 或明确只要单厅时不加”，但还没有用真实模型验证三模块自动生成或通过率。

### 1.7 最新：多组立面窗与金饰收边

| 示例 | 结构 | 蓝图尺寸 | 非空方块 | 材料 |
| --- | --- | --- | --- | --- |
| [twilight_belltower.mcdsl](../examples/dsl/twilight_belltower.mcdsl)（手写范例，现行版） | `hall` 主堂 `32×18×40`（顶 y=37）+ `tower` 钟塔 `14×34×14`（顶 y=46）+ 第三模块 `hall` 侧殿 `14×10×40`（顶 y=16）；总场地 70×60 | 70×47×60 | 36,392 | 仅原版 1.12.2 材料，13 种 |

- **多组立面窗**：同一 `hall` 或 `tower` 可以写多条 `windows`，每组只负责自己列出的朝向，并可独立设置 `every`、`width`、`height`、`material`、`tiers`/`tier_spacing`、`trim`、`mullions`、`arch` 或 `hood`。同一朝向（`north`/`south`/`east`/`west`）最多分配给一条 `windows` 行；跨组重复同一朝向报 `DSL012`，`oculi` 仍只能放在未被任何 `windows` 行占用的朝向，否则同样报 `DSL012`。单行多朝向和旧脚本行为不变；每组窗独立检查自身宽度、间距、框饰与墙段限制。报告在每个模块的 `ornaments` 新增 `window_groups`（声明的 `windows` 行数，未声明为 0）；`specs.windows` 保留首组以兼容旧下游，新增 `specs.windows_groups` 按源码声明顺序列出全部组的规范化对象（字段与单组 `windows` 相同，并带该组的 `sides`）。侧殿本轮新增 `windows along west every 11 width 3 height 5 material glass trim trim arch`：西端山墙中央排一列 3 宽 5 高的蓝玻璃尖拱窗，石框外凸但不再加竖棂，让玻璃在窄立面上读得更清楚；原有 `windows along south north every 6 width 3 height 4 material glass_blue trim trim mullions arch` 保持。侧殿现在 `ornaments.window_groups=2`、`window_trim=true`、`window_arches=true`，`window_hoods=0`，其余玫瑰/山墙/老虎窗/柱体/腰线/室内陈设仍为 0 或 `false`。
- **普通老虎窗山尖随屋顶木色**：`dormers material <dormer_roof> …` 的普通老虎窗不再默认用强调色画最高山尖，最高一格改用 `material` 指定的老虎窗屋顶角色（与屋脊 `ridge` 无关）；`dormers 3 … crown` 只在两坡中央放大抬高的主窗保留强调色金顶。这样平屋顶式重复的金尖消失，仅主窗成为屋顶焦点；其他老虎窗墙身、石框、蓝玻璃与水平小檐大小不变。该着色变化会降低未校准诊断的装饰面占比：历史 `generation_trial9.mcdsl` 用现行编译器重编后仍为 19,464 个非空方块（上游 1.6 同步后的旧基线 `0.450`），现行 `test_taste_score` 基线为 `0.430`，密度项 `1.0`、诊断分 `1.0`；评分规则本身未改，模型运行与历史报告中的旧数字保持为历史读数。生成器提示同步说明普通山尖随屋顶木色、只有 `crown` 主窗为强调色金顶，并新增多组窗分区写法与冲突约束。
- **现行范例数据**：`materials` 为深色橡木木板 18,666、平滑砂岩 6,288、石砖 5,304、草方块 2,134、橡木木板 2,036、蓝色染色玻璃 1,184、金块 486、书架 144、红色染色玻璃 108、石头 30、红色羊毛 6、萤石 3、橡树树叶 3。与 1.6 的 36,339 相比，新增西窗玻璃、石框与少量普通老虎窗重染共增加 53 个非空方块；金块从 514 降至 486（普通老虎窗山尖由金改木，新增西窗石框不耗金，主窗、屋脊、山花与顶饰仍保留金色）。主堂与钟楼其他计数沿用 1.6；侧殿见上。预览见 [背面](../runtime/taste-check/twilight_wall_finish_back.png)、[展板](../runtime/taste-check/twilight_wall_finish_showcase.png) 与 [完整编译报告](../runtime/taste-check/twilight_wall_finish_report.json)。本轮只重编手写范例、查看预览与运行自动化回归，未调用本地生成模型、未写入游戏存档、未做游戏内或独立 VLM 验收。

## 2. 词法与书写规则

- 源文件使用 UTF-8（可带 BOM），推荐扩展名 `.mcdsl`。
- 一行一条语句或一个块的起止；空行忽略；`#` 到行尾是注释（字符串内的 `#` 不是注释）。
- 关键字和固定标识符按规范小写书写；材料名**区分大小写**，必须是 `tools/palette.py` 中 `BLOCKS` 已有的名字（原版材料及本机模组注册表提取的 `MOD_CUBES`）。
- 字符串用双引号包围，只支持转义 `\"` 与 `\\`；不支持跨行字符串。
- 数字是十进制整数；负数可以词法识别，但只有明确允许负值的语义位置才可能合法（当前各坐标范围最终都受场地/世界范围校验）。
- `{` 必须位于块头那一行的末尾；`}` 必须独占一行；一行只能开始一个块；`palette`、`site`、`module` 内部不能再嵌套任意块（`palette`/`site` 禁止嵌套，`module` 内只接受下一节的积木命令）。
- 没有分号、续行符、变量、算术表达式、通配符或省略号。坐标按 `(x, y, z)` 书写，关键字与标点可有一个或多个空格。
- **可选装饰参数的先后顺序是语法的一部分**。例如 `walls` 依次是 `plinth…`、`cornice…`、`quoins…`；`windows` 依次是 `tiers…`、`trim…`、`mullions`、`arch`；人字顶的 `bargeboard`/`dormers` 必须写在经典屋顶选项（含 `rose`）之后，`crown` 写在 `dormers` 子句末尾。请直接参照 1.2、1.3 的可编译示例；轮廓增强的可编译演示另见 [generation_trial9.mcdsl](../runtime/taste-check/generation_trial9.mcdsl)。

顶层骨架（`palette`、`site`、各 `module` 的先后次序可互换，但 `script` 必须是第一行且只能出现一次）：

```text
script "脚本标题" version 1

palette {
    wall = smooth_sandstone
    trim = stone_bricks
    accent = gold_block
    roof = planks_dark_oak
    glass = glass_blue
    rose = glass_red
    ...
}

site 40 x 54 {
    ground = ground
    path from (20, 0, 53) to (20, 0, 46) width 3 material path
}

module hall chapel at (5, 0, 6) size (32, 12, 40) {
    ...
}
```

- `script`：`version` 当前只能为 `1`；标题去除首尾空白后为 1–64 字符。
- `palette`：必须恰好一个且非空。
- `site`：必须恰好一个。
- `module`：至少一个；模块名在脚本内唯一，最长 32 字符。

## 3. 调色板：语义角色与材料类别

`palette` 把固定的**用途角色**映射到具体材料名：`角色 = 材料名`。角色名是积木接口的一部分，不能自造；同一角色不能重复声明；材料写错不会猜测替换。

| 角色 | 类别 | 允许的材料 |
| --- | --- | --- |
| `ground`、`path`、`wall`、`trim`、`accent`、`floor`、`roof` | `structural` 结构/实心建筑块 | 白名单内不透明完整方块及模组完整立方体/柱状材料；不含玻璃、植物、光源、粉类重力方块等 |
| `glass` | `glass` 玻璃类 | `palette.BLOCKS` 中玻璃类（如 `glass`、`glass_blue`、`glass_cyan` 等染色玻璃） |
| `rose`（可选） | `glass` 玻璃类 | 专供人字顶 `rose` 玫瑰窗使用；可为红色染色玻璃等。不声明该角色仍可编译，只是不能使用 `rose` 装饰 |
| `lamp` | `light` 光源类 | `sea_lantern`、`glowstone`、`lit_redstone_lamp` |
| `furniture`、`bookshelf` | `furniture` 家具类 | 结构类可用材料，外加 `bookshelf` |
| `cloth` | `cloth` 布料/软装类 | 羊毛、地毯、硬化粘土、混凝土等布料色块 |
| `plant` | `plant` 植物类 | 树叶、树苗、花、蘑菇、草/蕨、南瓜、西瓜、睡莲等 |

规则：

1. 未知角色报 `DSL012`；未知材料报 `DSL020`（并尽量给出相近材料提示）；材料存在但类别与角色不符报 `DSL021`。
2. 命令通过角色引用材料。`site.ground`、`path.material`、墙、勒脚、檐口、隅石、腰线、屋顶、屋脊/顶饰/穹顶肋、封檐板、老虎窗的小屋顶、扶壁与柱帽、壁柱与柱础/柱帽、窗框、窗顶山花、圆窗窗框、尖拱门框等要求 `structural`；窗、玫瑰窗、圆窗玻璃与老虎窗玻璃要求 `glass`；吊灯要求 `light`；书架/桌子/长椅要求 `furniture`；花槽要求 `plant`；挂毯要求 `cloth`。引用未定义角色报 `DSL013`。
3. 并非每个角色都必须出现：只声明脚本实际用到的角色即可。但每个 `hall` 必须声明 `floor`（作为室内地面）；塔楼在没有 `floor` 时以墙材铺底。
4. 模组材料只在装有对应模组的游戏环境中正常显示；例如星港示例的屋顶/墙材需要异天庄。只用原版材料时生成物为原版方块。

## 4. 场地 `site`

```text
site <宽> x <深> {
    ground = <角色>
    path from (<x>, 0, <z>) to (<x>, 0, <z>) width <奇数> material <角色>
}
```

- `宽`、`深` 为正整数；默认预算下均不得超过 **96**。坐标原点在场地西北角，x 向东增长、z 向南增长。
- `ground` 必须且只能声明一次，角色须为 `structural`。编译器把整个 `宽×深` 的 `y=0` 层填为该材料。
- `path` 可省略，默认最多 **4** 条；`material` 须为 `structural`，`width` 必须是 **1–9 的奇数**，居中向两侧各扩展 `(width-1)/2` 格。
- 路径只能沿 x 或 z 轴水平/垂直直线铺设，起终点不能相同，两个端点的 y 都必须为 0；路径会覆盖经过处的 `ground`。铺开后的矩形必须完全在场地内，否则 `DSL030`。

## 5. 模块通用规则

```text
module hall|tower <名称> at (<x>, <y>, <z>) size (<宽>, <高>, <深>) {
    <该类型允许的积木命令>
}
```

- 当前只支持 `hall` 与 `tower` 两种模块类型；`at` 的 y 必须为 0。
- `size` 的三项均为正整数，含义为外轮廓的宽（x）、墙身高度（y）、深（z）。屋顶、出檐、檐口、隅石、窗框、扶壁等会在此基础上向外或向上扩展。
- 默认预算下：`hall` 宽 12–64、深 12–64、墙高 6–24；`tower` 宽=深且为 8–24 的正方形、墙高 10–48。
- 所有模块（含屋顶、出檐与装饰外挑）必须位于场地/世界高度范围内；各模块的平面占地不得重叠（`DSL040`）。屋顶在水平面内按同一占地检查；当前没有连接端口，不能靠重叠拼接。
- **装饰外挑的场地余量**：檐口、腰线、落地隅石柱脚（`quoin_base`，四角均外挑）、实际落下的壁柱（含柱础/柱帽）、窗框、窗顶山花、圆窗窗框、尖拱门框、实际落下的扶壁各向墙外突出 1 格；人字顶 `eaves N` 沿垂直于屋脊的两侧各外挑 N 格，穹顶 `eaves N` 向四周外挑 N 格（N=0–3）。这些外挑与屋顶最高点一起参与 `DSL030`/`DSL060` 边界校验。被整根跳过的壁柱/扶壁不产生任何方块，也不要求它所在方向的额外余量。山墙浮雕 `gable` 中实际生成的下道石带、玫瑰外环、盲拱与顶饰各向外凸出 1 格并参与 `DSL030`/`DSL060` 边界检查；上道石带齐墙不外凸。老虎窗（包括 `crown` 放大后的中间一只）整体位于主屋顶轮廓以内，不增加额外场地余量。因此使用装饰后，模块需离场地边缘足够远，或扩大 `site`。
- 一个模块内除可重复的列表命令（如多条 `buttresses`、多个朝向的 `planters`/`tapestries`）外，同名命令只能出现一次，重复报 `DSL011`。

## 6. `hall` 命令

### 6.1 必需

| 命令 | 参数与范围 | 说明 |
| --- | --- | --- |
| `walls` | `walls material <structural> thickness <1|2> [plinth <structural> plinth_height <0–6>] [cornice <structural> [cornice_height <1–4>]] [quoins <structural> [quoin_base <structural>]]` | 外墙与厚度；可选勒脚、环绕檐口、交错隅石及其可选的落地柱脚。`plinth_height` 不带 `plinth`、`cornice_height` 不带 `cornice` 都是 `DSL001`。`plinth_height ≤ 墙高-2`；同时有基座与檐口时二者高度之和须 `≤ 墙高-1`，至少保留 1 层墙身，否则 `DSL012`。`quoin_base` 只能紧跟在 `quoins` 后，不能单独使用；缺角色或顺序错误为 `DSL001`，非结构角色为 `DSL021`。 |
| `roof` | 人字顶：`roof gable material <structural> height <1–32> [ridge <structural>] [axis x|z] [eaves <0–3>] [rose <glass>] [bargeboard <structural>] [dormers <1–3> material <structural> glass <glass> [crown]]`；平顶：`roof flat material <structural> [trim <structural>]` | 见 6.4。`hall` 不支持 `dome`。`crown` 只能跟在一只 `dormers` 子句末尾。 |

缺少 `walls` 或 `roof` 报 `DSL010`；`hall` 不能使用塔楼的 `dome` 屋顶。`walls` 的色彩自下而上为：勒脚（`plinth` 角色）→ 墙身（`material`）→ 顶部檐口（`cornice` 角色，占最高 `cornice_height` 层，默认 1 层）。`cornice` 在四面最顶层墙位形成外挑 1 格的闭合石环；`quoins` 在四角从墙身底部到顶部交替使用长/短隅石，长层向相邻两面各伸出 1 格，短层只占角柱。`quoins <role> quoin_base <base>` 额外把四角最低墙层做成 2×2 外挑柱脚（角格用 `quoin_base`，其余三格外挑 1 格），仅 `quoin_base` 存在时外挑；不加时最低层保持贴墙角柱。默认只声明所需角色；厅必须声明 `floor`。

### 6.2 可选开口

| 命令 | 参数与范围 | 说明 |
| --- | --- | --- |
| `windows` | `windows along <side>... every <2–24> width <1–7> height <1–16> material <glass> [tiers <1–6> [tier_spacing <height+1–32>]] [trim <structural>] [mullions] [arch] [hood <structural>]` | `along` 后可写一个或多个朝向（`north south east west`），不得重复。`every` 是沿墙的窗间距。`tiers` 可做多层窗带；省略 `tier_spacing` 且层数>1 时默认为 `height+1`；只写 `tier_spacing` 不带 `tiers` 是错误。`hood` 是可选窗顶山花，须写在 `trim` 之后，详见 6.2。`windows` 可按立面分组重复声明；每个朝向最多归入其中一组，详见 6.2 的“多组立面窗”。 |
| `oculi` | `oculi along <side>... every <4–24> size <3|5> at <墙层号> material <glass> trim <structural>` | 在所选墙面成排开圆形侧窗：`size 5` 玻璃半径 2 格（外直径 5），`size 3` 玻璃半径 1 格（外直径 3）；`trim` 是必需的外圈窗框角色。`at` 为圆心墙层号，详见 6.2。 |
| `door` | `door <north|south|east|west> center width <3–7> height <3–24> material <structural> [arch]` | 居中门洞与门框；门高必须不超过墙高减 1，门宽必须能放进对应墙段（`width ≤ 墙长-6`），否则 `DSL050`。 |

**窗的装饰与拱形**

- `trim <structural>`：在每扇窗的左右两侧、窗台下方与窗楣上方生成外凸 1 格的结构石框，同时覆盖外墙面与凸出块；需要窗间距至少 `width+2`，多层带框窗还需 `tier_spacing ≥ height+2`，否则 `DSL050`。普通无框窗仍沿用原规则。
- `mullions`：在每层窗洞中央加一根竖向石棂（覆盖外墙面并外凸 1 格）；必须先写 `trim` 角色，否则 `DSL001`；窗宽至少 3，否则 `DSL012`。
- `arch`：窗顶若干行逐层向中心内收形成尖拱轮廓；窗宽必须是 **≥3 的奇数**，拱升高 `rise=(width-1)//2`，且 `height ≥ rise+2`，否则 `DSL012`。`trim`、`mullions`、`arch` 可组合；框与窗楣会跟随尖拱顶部收窄。
- `hood <structural>`：在每扇窗（多层窗的每一层）窗楣高度起再叠 3 层逐级收窄的三角山花。必须先写 `trim`，否则 `DSL001`；窗宽须为 ≥3 的奇数，否则 `DSL012`。山花本身不要求 `arch`，但常与 `arch` 组合；它会在每层窗的上方额外占 3 个墙层，规则见下方“窗顶山花 `hood`”。

**多组立面窗（厅与塔均可用）**

- `windows` 不再限于每个模块一行：可以声明多条，例如 `windows along north every 8 width 3 height 6 …` 与 `windows along east west every 10 width 1 height 3 …`，分别做主立面高窗和侧立面细窗。每条按自己的参数独立排布与校验；各组所覆盖的朝向必须互不相交。任一朝向出现在第二条 `windows` 中即报 `DSL012`，不尝试合并或覆盖；`oculi` 只可放在没有被任何 `windows` 行选中的朝向，否则仍报 `DSL012`。同一条 `windows` 内重复朝向也仍报 `DSL012`；单组多朝向的旧脚本及旧报告 `specs.windows` 保持原义。
- 解耦只改立面：每组占用所属墙面的窗区，不影响其他组的窗型、柱体避让、室内陈设或预算规则。柱体 `pilasters`/`buttresses` 会针对该朝向所属窗组的完整 footprint 留缝并整根跳过；腰线、山花与圆窗的既有避让规则照旧。
- 报告：每个模块的 `ornaments.window_groups` 是实际声明的 `windows` 行数（未声明为 0，单行仍为 1）；`specs.windows` 始终是首组的规范化对象（未声明为 `null`），`specs.windows_groups` 是全部组的列表，按源码顺序排列，每项带该组自己的 `sides` 以及 `spacing`、`width`、`height`、`role`、`trim_role`、`mullions`、`arch`、`hood_role` 等与单组同名的字段。`ornaments.window_trim`/`window_arches` 等布尔或累计计数在所有组上汇总，`window_hoods` 是各组各层生成的山花总数。旧字段保持兼容，schema 仍为 `/1`。

**圆形侧窗 `oculi`（厅与塔均可用）**

- `along` 可写一个或多个朝向（不得重复）；编译器按 `every` 为间距计算每面墙可容纳的圆窗数量，再把整排圆窗居中排布。`every` 至少为 `size + 3`，否则 `DSL050`；圆窗之间不会重叠。墙长不足以放下至少一扇带框圆窗时报 `DSL050`。
- `size 5`：在墙面与墙厚内刻出半径 2 的玻璃圆盘，并在墙面外侧加半径 3 的 `trim` 圆环；圆环比墙面外凸 1 格，因此比普通窗框多占 1 格外部空间。`size 3`：玻璃半径 1，外圈 `trim` 半径 2，同样外凸 1 格。玻璃盘贯穿实际墙厚（墙厚 1 或 2）；圆外仍保留原墙材。圆环外沿到墙边缘须留至少 1 格完整墙材，放不下报 `DSL050`。
- 圆心 `at` 的实际高度为 `y + at`。玻璃上下缘与 `trim` 圆环上下缘都必须留在墙身净层内，不可压到勒脚或檐口，否则报 `DSL050`；圆窗所占总层不得包含 `stringcourse` 腰线层，同一朝向不得同时使用 `oculi` 与 `windows`（无论是否错开；多条 `windows` 中任意一组占用该朝向即冲突），与同朝向门的门扇/门楣范围冲突同样报 `DSL012`。`oculi` 是独立命令，不依赖 `windows`，也不受 `windows` 的 `trim/mullions/arch` 选项影响。
- 圆窗与直窗可以分布在不同朝向：例如东西墙用巨幅尖拱窗、北墙用一排蓝圆窗、南墙留玫瑰窗与门；钟塔可在南/西用多层细长拱窗、在东/北高处用红玻璃圆窗。报告会统计 `ornaments.oculi` 并记录规范化 `specs.oculi`。

**门的尖拱**

- `arch`：门洞顶部逐层内收成尖拱，材料角色作为门框；在两侧与顶部增加外凸 1 格、逐层收分的石质门套，并在拱顶上方加水平封帽。门宽必须是 **≥3 的奇数**，`rise=(width-1)//2`，`height ≥ rise+2`，否则 `DSL012`；无 `arch` 时仍是原矩形居中门洞。

### 6.3 可选室内陈设

以下命令都只属于 `hall`。它们使用角色指定材料类别；编译器按房间净空自动排布，放不下/被占用/与门窗冲突时报 `DSL042`（并尽量说明减少数量或换一侧），不会静默丢弃。

| 命令 | 参数与范围 | 排布含义 |
| --- | --- | --- |
| `bookshelves` | `bookshelves along <side> height <1–32> material <furniture>` | 沿指定实心墙面放书架列；高度不得超过墙高减 1；可分别对多侧各写一条，但同一侧需避开该侧门窗。 |
| `tables` | `tables count <1–12> material <furniture>` | 自动找可用室内桌位摆放；最多一条。 |
| `benches` | `benches rows <1–8> length <3–48> material <furniture>` | 成排阶梯式长椅；最多一条，行数×长度与边界陈设不能冲突。 |
| `chandeliers` | `chandeliers count <1–8> material <light>` | 沿顶棚中线均匀布置的吊灯；最多一条。 |
| `planters` | `planters along <side> count <1–12> material <plant>` | 沿指定侧内墙摆放的花槽；可多条。 |
| `tapestries` | `tapestries along <side> count <1–10> material <cloth>` | 沿指定侧实心墙面悬挂的挂毯；可多条。 |

### 6.4 屋顶与外墙装饰（厅）

**人字顶 `gable`**

- `height <1–32>`：相对墙顶的抬升层数；不写 `axis` 时按宽深自动选轴（深≥宽沿 z，否则沿 x）。设屋顶跨度为 `span`，允许的最大高度为 `(span+1)//2 + eaves`，超限报 `DSL050`；没有出檐时即旧规则 `floor((span+1)/2)`。
- `ridge <structural>`：最高一层屋脊改用该角色，仅控制屋脊着色，不再参与玫瑰窗的边环或花心。未写时屋脊仍用屋面材料。
- `eaves <0–3>`：每升高一层向内收的步长少收一格，形成外挑屋檐；檐口外圈保持屋面材料，出檐下仍会在 `DSL030` 检查场地余量。
- 山墙两端重涂：除最外层屋面边缘/出檐外，屋顶两端面内部改用**墙体的主材料**（`walls material` 的角色），形成真正的三角形砖石山墙，而不是整座实心阶梯屋顶；最高屋脊层保持屋面/屋脊色。
- `rose <glass>`：在两端山墙中央嵌半径 4 格的**圆盘玫瑰窗**。半径 3 内（`dx²+dy²≤9`）连续使用 `rose` 玻璃角色，仅正中心一格 `dx=dy=0` 用屋面角色作花心；外圈 `9<dx²+dy²≤16` 用屋面角色作暗边，不再绘制十字金条，也不取 `ridge` 角色。需要 `height ≥ 10` 且圆窗在实体山墙三角面范围内，否则 `DSL050`。白橡示例用 `glass_red` 为 `rose` 角色；金色屋脊由独立的 `ridge accent` 控制。
- `bargeboard <structural>`：给两端山墙的斜屋面边缘加对比色封檐板，从第二层屋面起沿每层最外两格着色至倒数第二层；屋脊与檐口/侧面屋边保持原色。它只改颜色、不改主屋顶轮廓，可和 `eaves`、`rose`、`dormers` 同时使用。
- `dormers <1–3> material <structural> glass <glass> [crown]`：在人字屋顶**两个坡面**各布置该数量的凸出老虎窗（总数 = 2 × 声明数），沿屋脊方向在两端各留 3 格后均匀分布。每只为宽 5 格的阶梯山墙小窗：底层石墙（主墙 `material` 角色）带两侧墙墩，中部三格宽玻璃窗；向上逐层收成 7→5→3→1 格的小山墙顶，底层小檐比窗台宽 1 格，最高一格使用 `dormers material` 指定的老虎窗屋顶角色（随屋顶木色，不再默认用 `ridge`/强调色镶金）。窗洞贯穿前墙形成玻璃立面，尖顶会从远侧屋脊后露出，形成成排剪影。要求 gable `height ≥ 8`，且沿屋脊长度足够、相邻中心距至少 7 格，否则 `DSL050`。`bargeboard` 与 `dormers` 可任意先后写在经典屋顶参数之后。
- `crown`：只能紧跟在 `dormers` 子句末尾，且必须声明 **3 只**老虎窗（每坡各 3，共 6 只）；两坡的**中间一只**被放大并抬高，两侧各一只保持普通尺寸，形成“主—从—从”的屋顶节奏。普通窗自下而上共 7 层：5 格宽墙身、中间 3 格宽 2 层高玻璃、宽 7 格的小檐与逐层收分的山墙顶，进深 7 格；`crown` 中间窗自下而上共 9 层：7 格宽墙身、中间 5 格宽 3 层高玻璃（两侧各留 1 格墙墩）、宽 9 格且向外多挑 1 格的小檐与逐层收分的山墙顶，进深 9 格；普通两翼的山尖最高格仍用老虎窗屋顶角色，只有 `crown` 主窗的最高格用屋脊 `ridge` 角色（若未声明 `ridge`，回落为老虎窗屋顶角色；范例 `ridge accent` 时即金色主顶）。其山墙顶比普通窗高 2 层，两坡的中间窗都生效。`crown` 与 `dormers 2` 等数量不匹配报 `DSL012`；gable `height < 10` 报 `DSL050`；放大后若两坡相邻老虎窗中心距不足 8 格报 `DSL050`。普通 `dormers` 的间距规则不变；`crown` 不改变主屋顶轮廓与场地余量。
- `oculi` 是独立的厅/塔命令，不写在 `roof` 行内；屋顶的 `rose` 仍是山墙中央的大玫瑰窗，而 `oculi` 是墙面成排的圆形侧窗，二者可同时存在。

**穹顶 `dome`（塔）**

- `height <4–20>`：穹顶相对墙顶的高度；底层为外挑的方形檐盘，中间层逐层收成圆形截面，顶部中心放 `finial`（若声明）或屋面材料的顶饰块。
- `ribs <structural>`：从第二层起在穹顶中心 x/z 两条中线上用该角色着色，形成十字铜肋。
- `eaves <0–3>`：穹顶底层盘向四周外挑，并影响穹顶轮廓半径与场地余量。
- `finial` 与 `ribs` 都要求 `structural`；不声明时仍可编译，仅无相应装饰。

**外扶壁 `buttresses`（厅与塔均可用）**

```text
buttresses along <side>... every <3–16> offset <0–24> material <structural> width <1–3> height <3–32> [cap <structural>]
```

- `along` 后跟一个或多个朝向（不得重复），可写多条 `buttresses` 命令，例如分别给侧墙与山墙设置不同高度。
- 编译器在每一面上以 `offset` 为起始格（从该面的北/西端起算的沿墙坐标）、以 `every` 为步距，依次取宽度 `width` 的候选柱位，直到 `位置+width` 超过该墙面长度。每个候选是一根完整的竖向石柱：同侧 `windows`（含窗台、窗框、窗棂、窗楣、`hood` 山花）、`oculi`（含外凸石环）或 `door`（含门框、门楣）的 footprint 会先各向外扩 1 格留缝；若候选柱的任何一格与留缝区相交（包括直接重叠或仅紧贴门窗轮廓），就**整根跳过**，不绘制任何墙面或外凸方块，不会留下半截柱、紧贴窗框的粗边或柱脚。保留的柱位位于模块轮廓外 1 格，从墙身底部到 `height` 层；若声明 `cap`，柱顶最高一格改用该角色作为柱帽。
- `height` 必须 `≤` 该模块墙高，否则 `DSL050`；一条命令的候选柱位在所有所选面上合计必须至少有一个在几何上放得下，否则 `DSL050`（缩小 `offset`/宽度/间距，或换更长的墙面）。候选柱位放得下但全部被门窗挡住时不报错：该命令实际落下 0 根并记录跳过数。
- 只有实际落下的扶壁才向所选墙外凸出 1 格并参与 `DSL030` 的场地余量检查；全部跳过时无需额外余量。

**外墙腰线 `stringcourse`（厅与塔均可，多层）**

```text
stringcourse <structural> at <1–32>
```

- 这是 `hall` 或 `tower` 内独立的一行命令，不是 `walls` 的后缀参数；`at` 是自墙底起算的 1 起始墙层号，实际方块高度为 `y + at`。
- `stringcourse` 可重复声明多条，每条可使用不同的结构材料角色和不同 `at`；同一模块内层号不得重复，否则 `DSL012`。编译器按声明顺序绘制并记录层号顺序（不自动排序）。
- 每条命令在四面外墙的该层最外圈改为腰线角色，并沿四周向外各凸出 1 格形成水平石带；墙厚为 2 时只染外圈，内层保持墙身色。腰线在门窗、圆窗、窗顶山花及门框/圆窗石环所占的同层格位处断开，不覆盖玻璃、门扇或洞口装饰，也不会悬空跨过开口。腰线先于壁柱、扶壁绘制，实际落下的柱体会在自身所占的墙列上覆盖腰线颜色，这是确定的绘制顺序。全部避让/覆盖规则均基于同一份开口 footprint，不会出现柱体切门或腰线遮窗。
- `at` 必须落在墙身净层内：超过墙高报 `DSL050`；落在勒脚（`1..plinth_height`）或檐口（`h-cornice_height+1..h`）范围内报 `DSL012`。没有檐口时上限为 `h`。腰线外挑 1 格，贴场地边缘时会触发 `DSL030`。
- 任何圆窗（含外框）占据的墙层都不得包含任一道腰线层，否则 `DSL012`；例如 5×5 圆窗 `at 9` 占 6..12 层，腰线可放在 4、13 等不重叠层。旧脚本不写此命令时完全保持原行为；塔楼同样支持多条腰线。

**贴墙壁柱 `pilasters`（厅与塔均可，可多条）**

```text
pilasters along <side>... every <3–16> offset <0–24> material <structural> width <1–3> height <3–32> [base <structural>] [cap <structural>]
```

- 独立命令行，可写多条；`along` 后一个或多个不重复朝向，`every`/`offset`/`width`/`height` 与扶壁相同的范围。`offset` 从该面的北/西端起算（局部坐标 0 为墙角第一列）；编译器从 `offset` 开始每隔 `every` 取一个宽 `width` 的候选柱位，只要 `起点+width ≤ 墙长` 就参与判定。
- **整根避让与留缝**：对每个候选壁柱，检查它 `y+1..y+height` 所跨的每个墙列与每个墙层；同侧 `windows`（含窗台、窗框、窗棂、窗楣、`hood` 山花）、`oculi`（含外凸石环）或 `door`（含门框、门楣）的 footprint 先各向外扩 1 格，只要候选柱任意一格落在该留缝区内（直接相交或紧贴门窗轮廓），就整根跳过——既不染该列墙面，也不放置外凸方块，因此不会把拱门切成不规则门洞、给窗框镶错色竖条、在窗边形成粗框或留下孤立柱础。柱位只碰到窗顶山花、门楣封帽或紧贴其外沿也会跳过；与门窗至少隔 1 格实墙的柱位照常落下。例如南门宽 7 时，位于门洞/门框及其左右留缝列上的中心柱整根消失，而位于实墙段且留足间隙的两侧柱保留完整柱础与柱帽。
- 未被跳过的壁柱从墙底上一层 `y+1` 连续到 `y+height`（共 `height` 层）。`height > 墙高` 报 `DSL050`；一条命令的候选柱位在所有所选面上合计必须至少有一个几何上放得下，否则 `DSL050`。候选放得下但全部被门窗挡住时不报错：该命令实际落下 0 根并记录跳过数。
- 每根实际落下的壁柱在每个所跨墙列上做两件事：把最外层墙面改染为壁柱角色，并在轮廓外 1 格放置同角色凸出方块。墙厚 2 时只染最外层墙面体素，内层保持墙身色。可选 `base` 把最底层 `y+1` 改为柱础角色，`cap` 把最高层 `y+height` 改为柱帽角色；未声明时对应层用壁柱角色。
- 实际落下的壁柱外凸 1 格参与 `DSL030` 场地边界检查，全部跳过时该方向不因壁柱增加余量。壁柱在腰线之后、门窗/圆窗之前绘制：因为冲突候选已整根跳过，实际落下的壁柱不会与开口相交或紧贴；它会在自身墙列上覆盖该处腰线颜色。不同 `pilasters` 命令之间、或 `pilasters` 与 `buttresses` 在实墙段相互重叠时仍按声明/绘制顺序由后绘者覆盖，这是装饰叠放而非门窗碰撞。报告 `ornaments.pilasters` 统计实际落下的**柱数**（每根宽 2 的柱子计 1，不按方块列数计），`ornaments.pilasters_skipped` 统计整根跳过的候选柱数；`specs.pilasters` 保留原始声明以便审计。`ornaments.pilaster_layouts`（以及扶壁对应的 `buttress_layouts`）逐组报告 `sides`、`spacing`、`offset`、`width`、`height`、`placed`、`skipped` 与 `suggestions`；有跳过时，`suggestions` 给出至多 2 组保持朝向、宽度、高度和材质不变即可零跳过落柱的安全 `{spacing, offset, placed}`，按“间距改动最小、偏移改动最小、保留柱数更多”排序，供生成器把可执行的重排参数回喂给模型；无跳过时为空列表。

**窗顶山花 `hood`（厅与塔的 `windows` 均可用）**

- 语法为 `windows … material <glass> [tiers …] trim <structural> [mullions] [arch] hood <structural>`。`hood` 必须在 `trim` 之后且无 `trim` 报 `DSL001`；窗宽必须是 ≥3 的奇数（3、5、7），否则 `DSL012`。它不要求同时写 `arch`，可与 `trim`/`mullions`/`arch` 组合。
- 山花位于每层窗楣高度起连续 3 个墙层（`row=0,1,2`，高度 `tier_base + height + row`）。设窗左列 `start`、中心 `center=start+width//2`、`base_half=width//2+1`；第 0 行半宽 `base_half`（宽 `width+2`），第 1 行半宽 `(base_half+1)//2`，第 2 行（顶点）半宽 0（宽 1）。因此 `width 3` 三行为宽 5/3/1，`width 5` 为 7/5/1，`width 7` 为 9/5/1。
- 每个山花方块同时覆盖最外层墙面和其外凸 1 格，材料为 `hood` 角色；第 0 行与 `trim` 在窗楣高度 `tier_base+height` 的横向石框重合，由后绘的 `hood` 覆盖该处外表面与凸出块。山花外凸 1 格参与 `DSL030`。
- 多层窗带中每一层都生成一个山花，且相邻层必须留出间隙：带 `hood` 时要求 `tier_spacing ≥ height+4`（3 行山花加至少 1 行空隙），否则 `DSL050`。无 `hood` 的带框多层窗仍只需 `tier_spacing ≥ height+2`。
- 山花顶点必须留在檐口以下：`apex = base + (tiers-1)*tier_spacing + height + 2`，要求 `apex ≤ y + 墙高 - 檐口高度`（无檐口时檐口高度为 0），否则 `DSL050`。报告 `ornaments.window_hoods` 统计实际生成的山花数（每扇窗每层各计 1），`specs.windows.hood_role` 记录角色（未声明为 `null`）。

**山墙浮雕 `gable`（仅主厅人字顶，且须已有 `rose`）**

```text
gable bands <structural> [ring <structural>] [arches <structural>] [finial <structural>]
```

- 独立命令行，写在 `hall` 内，每个主厅至多一次（重复报 `DSL011`）；四个角色都必须是结构角色（否则 `DSL021`）。`bands` 必填，`ring`、`arches`、`finial` 可按此固定顺序任意省略；缺 `bands`、角色缺失或顺序错误报 `DSL001`。它不替代 `rose` 或 `bargeboard`，只装饰已有 `roof gable … rose <玻璃角色>` 的两端山墙；非人字顶或未声明 `rose` 的主厅报 `DSL050`；塔楼内写 `gable` 报 `DSL002`（不支持的命令）。旧脚本不写 `gable` 时行为与方块数不变。
- 设屋顶抬升高度为 `H`、人字顶跨度为 `span`、中心列为 `cx = start + span // 2`、玫瑰中心所在层为 `kc = max(5, round(0.38 * H))`。**要求 `H ≥ 15`**，否则 `DSL050`。浮雕只落在两端实体山墙面上，以屋顶跨度两端对齐；任意一块所需墙面越出实体山墙轮廓都报 `DSL050`，不会悄悄裁掉一段。
- `bands <结构角色>`：在两端山墙脚各生成两道水平石带，层号 `k=1`（下道）与 `k=2`（上道），横贯每层实体山墙的内表面范围，但主动让开玫瑰圆域——未启用 `ring` 时保护半径 4（`dx²+dy²≤16`），启用 `ring` 时保护半径 5（`≤25`）。下道 `k=1` 同时重染外表面并向外凸出 1 格，上道 `k=2` 只重染山墙表面、保持齐墙不凸出，形成上下叠级的脚线。底边若没有可用墙面报 `DSL050`。
- `ring <结构角色>`：在两端玫瑰窗外圈增加半径 5 的外凸石环，只补 `16 < dx²+dy² ≤ 25` 的环带（内圈半径 4 的原玫瑰窗保持原样），每格重染并外凸 1 格。环带最外沿必须完整落在实体山墙内，且每层 `kc-5..kc+5` 都在可用层内；高度或宽度不足报 `DSL050` 并提示增大宽度/高度。
- `arches <结构角色>`：在两端玫瑰左右各建一座外凸尖拱盲拱，两端共 **4 座**，每格同时重染山墙外表面并外凸 1 格。根据第 6 层左右翼可用墙面宽度决定统一拱宽 `W = min(5, 右翼宽, 左翼宽)`；`W < 3`（主厅跨度不足 27 格时常见）报 `DSL050`，可增大宽度或去掉 `arches`。每座盲拱从相对玫瑰中心的第 6 列起向外排布：`k=3` 为横贯 `W` 列的石脚；`k=4..6` 为左右两条竖框（中间保留实体山墙，不是透空窗）；拱顶收分规则为 `W=3`：`k=7` 居中 1 格；`W=4`：`k=7` 居中 2 格；`W=5`：`k=7` 在拱宽的第 2、4 列各 1 格，`k=8` 再于中央 1 格收尖。左右翼对称，所有盲拱格都须留在实体山墙内。
- `finial <结构角色>`：在屋脊正下方嵌入外凸 1 格的菱形顶饰，逐层按可用山墙宽度居中。偶跨 `span` 的期望宽度自上而下为 `2 / 4 / 6 / 4`，奇跨为 `1 / 3 / 5 / 3`。四个收分层锚定在最高仍有实体山墙面的层 `top_k`（自 `H-1` 向下寻找可用墙面），占 `top_k-3..top_k`，不再固定于绝对层 `15..18`。当某层实体山墙比期望窄时，只把该层宽度截短为可用墙面宽并保持居中，不左右偏移；若没有任何可用墙面或居中后越界报 `DSL050`。窄顶的实际宽度因此可能小于期望值（例如跨度 30、高 16 的测试屋顶呈 `2/4/4/2`，跨度 31、高 15 呈 `1/3/5/3`）；高 19、跨 32、出檐 3 的现行主堂把顶饰放在实际山墙尖上，不挂到纯屋面帽层或悬空。
- `bands`、`ring`、`arches`、`finial` 的所有外凸格都参与 `DSL030`/`DSL060` 场地余量；整体没有外凸的 `gable`（仅 `bands` 且没有其他凸出装饰）仍只重染既有山墙面。编译顺序为山墙底色与玫瑰 → 石带 → 盲拱 → 玫瑰外环 → 菱形顶饰。报告在每个 `hall` 的 `ornaments` 记录 `gable_relief`（是否启用，布尔）、`gable_bands`（启用即 2，否则 0）、`gable_rose_frame`（是否启用 `ring`）、`gable_arches`（启用即 4，否则 0）与 `gable_finial`（是否启用）；`specs.gable` 为 `{"bands_role", "ring_role", "arches_role", "finial_role"}`（未用选项为 `null`，未声明整条命令时为 `null`）；塔楼报告无 `specs.gable`。

示例（节选，完整脚本见 [twilight_belltower.mcdsl](../examples/dsl/twilight_belltower.mcdsl)）：

```text
roof gable material roof height 19 ridge accent axis z eaves 3 rose rose bargeboard trim dormers 3 material roof glass glass crown
gable bands trim ring trim arches trim finial accent
```

示例（精装白橡小礼堂，节选）：

```text
module hall chapel at (5, 0, 6) size (32, 12, 40) {
    walls material wall thickness 2 plinth trim plinth_height 3 cornice trim cornice_height 2 quoins trim
    windows along north east west every 9 width 3 height 6 material glass trim trim mullions arch
    door south center width 7 height 11 material trim arch
    roof gable material roof height 17 ridge accent axis z eaves 1 rose rose
    buttresses along west east north every 9 offset 10 material trim width 1 height 10 cap accent

    bookshelves along east height 4 material bookshelf
    benches rows 4 length 11 material furniture
    chandeliers count 3 material lamp
    planters along west count 3 material plant
    tapestries along north count 2 material cloth
}
```

## 7. `tower` 命令

`tower` 接受下列命令；`walls`、`windows`、`oculi`、`door`、`roof` 各至多一次，`buttresses`、`stringcourse`、`pilasters` 可多条。在塔内写家具/吊灯等会报 `DSL002`。

| 命令 | 参数与范围 |
| --- | --- |
| `walls` | 同 `hall`：`walls material <structural> thickness <1|2> [plinth <structural> plinth_height <0–6>] [cornice <structural> [cornice_height <1–4>]] [quoins <structural> [quoin_base <structural>]]`；同样支持环绕檐口、隅石、可选的落地隅石柱脚与高度校验 |
| `windows` | 同 `hall`，可用 `tiers`/`tier_spacing` 做多层窗带，并支持 `trim`、`mullions`、`arch`、`hood`（窗顶山花） |
| `oculi` | 同 `hall`：`oculi along <side>... every <4–24> size <3|5> at <墙层号> material <glass> trim <structural>`；塔身四面都可布置圆窗，校验与排布规则相同 |
| `door` | 同 `hall`，支持 `arch` 尖拱门 |
| `roof` | 穹顶：`roof dome material <structural> height <4–20> [finial <structural>] [ribs <structural>] [eaves <0–3>]`；平顶：`roof flat material <structural> [trim <structural>]`。塔不支持 `gable`，也不接受人字顶的 `ridge`/`axis`/`rose`/`bargeboard`/`dormers` 或穹顶的 `ridge` 等错配参数。 |
| `buttresses` | 同 `hall`：`buttresses along <side>... every <3–16> offset <0–24> material <structural> width <1–3> height <3–32> [cap <structural>]`；`height ≤` 塔墙高 |
| `stringcourse` | 同 `hall`，可多条：`stringcourse <structural> at <1–32>`；各层位于墙身净层且层号不重复，腰线与圆窗所占层不得重叠 |
| `pilasters` | 同 `hall`，可多条：`pilasters along <side>... every <3–16> offset <0–24> material <structural> width <1–3> height <3–32> [base <structural>] [cap <structural>]`；`height ≤` 塔墙高，四面均可布置 |

缺少 `walls` 或 `roof` 报 `DSL010`；非正方形塔身报 `DSL012`。塔楼没有 `room`、室内陈设或旋转参数。经典两例中的塔用 `windows … tiers 3 tier_spacing 8 trim trim mullions arch`、`roof dome material roof height 10 finial accent ribs accent eaves 1`、`buttresses along north east west every 9 offset 3 material trim width 1 height 24 cap accent`；墙面浮雕版范例与 `generation_trial13` 的塔楼另用 `stringcourse trim at 4`、`stringcourse accent at 13`、`pilasters along north south east west …` 与 `windows … arch hood accent`，南/西三层细长拱窗与东/北高处红色圆窗分区搭配。

## 8. 预算（默认 T1 小/中型档）

预算定义在 `dsl_core.DSLBudgets`，可编程传入更小值用于测试；命令行当前使用默认值。超限统一为 `DSL060`（部分尺寸/世界高度检查在模块校验阶段给出）。

| 项目 | 默认上限 |
| --- | --- |
| 脚本字符数 | 65,536 |
| 语句数量（含块头、块内命令；不含 `}`） | 600 |
| 场地宽、深 | 各 96 |
| 模块数量 | 8 |
| 路径数量 | 4 |
| 最终非空方块数 | 60,000 |
| `hall` 宽、深、墙高 | 64、64、24 |
| `tower` 宽/深、墙高 | 24、48 |
| 世界允许最高 y | 255 |

这是对编译器输出规模的限制，不是对写盘器/渲染器大型密集场景的性能承诺。当前蓝图仍是密集存储；T2 及以上分块蓝图、流式渲染与更大预算属于后续路线。精装两例分别 18,241 与 45,458 个非空方块；当前手写三模块范例 36,392（1.6 版历史值 36,339）、上一轮手写双体量历史数值 27,192、最新真实生成对照 `generation_trial20` 30,682，均在默认 60,000 预算内。

## 9. 诊断码与错误报告

`compile_script` / `compile_file` 遇到非法输入抛出 `DSLCompileError`，其 `diagnostics` 是 `Diagnostic(code, message, line=None, column=None, hint=None)` 列表。`Diagnostic.format()` 输出类似 `DSL012 第 17 行：…（提示）`。`validate_script(source)` 返回诊断列表而不抛异常；空列表表示在给定预算内可编译。

| 代码 | 含义 |
| --- | --- |
| `DSL001` | 语法/词法错误：非法字符、未闭合字符串/块、缺参数、多余内容、参数顺序或错配关键字（如 `mullions` 无 `trim`、`hood` 无 `trim`、`cornice_height` 无 `cornice`、`tier_spacing` 无 `tiers`）等 |
| `DSL002` | 未知顶层声明、未知模块类型/命令、该模块类型不支持的屋顶或积木命令 |
| `DSL003` | 不支持的 DSL 版本 |
| `DSL010` | 缺少必需内容：`palette`/`site`/模块、`ground`、`walls`、`roof`、无可用模块等 |
| `DSL011` | 重复声明或声明位置错误：重复角色/模块名/单例命令、`script` 不在第一行等 |
| `DSL012` | 参数值/范围/朝向/尺寸不合法，未知角色，角色名错误，或装饰组合不合法（如非正方形塔、`at y≠0`、`mullions` 时窗宽<3、`arch` 窗/门不是≥3 的奇数或相对高度不足、`hood` 窗宽不是≥3 的奇数、基座+檐口占满墙高、腰线层重复或落在勒脚/檐口内、圆窗与同朝向直窗/门或任一道腰线层重叠、不同 `windows` 行重复声明同一朝向、`oculi` 与任一组 `windows` 争用同一朝向、`crown` 不配 3 只老虎窗等） |
| `DSL013` | 引用了未在 `palette` 定义的角色；或 `hall` 缺少 `floor` |
| `DSL020` | `palette` 使用未知材料名 |
| `DSL021` | 材料存在但类别不适用于该角色（如把玻璃用作 `wall`、把非玻璃用于 `rose`） |
| `DSL030` | 路径铺开范围、模块占地、屋顶/出檐或装饰外挑越出 `site` |
| `DSL040` | 模块平面占地重叠 |
| `DSL042` | 室内陈设无法排布：超出室内、位置被占用、墙面没有足够连续空位、长椅/桌子/吊灯放不下或冲突 |
| `DSL050` | 门窗、圆窗、屋顶或装饰尺寸放不进对应墙段/跨度：门高/宽、窗组总高、带框窗间距或层距、带山花多层窗 `tier_spacing < 窗高+4`、山花顶点超过檐口下可用层、腰线层超过墙高、圆窗 `every < size+3` 或圆窗/窗框碰到墙边、勒脚或檐口、扶壁或壁柱过高/一根也放不下、人字顶高度超过跨度+出檐上限、玫瑰窗高度<10 或半径越出山墙实体、`crown` 时人字顶低于 10 或放大后间距不足、`gable` 浮雕用于非人字顶或未声明 `rose` 的人字顶、屋顶高度 `<15`、半径 5 石环越出实体山墙、`arches` 可用翼宽 `<3`（主厅跨度不足 27 格时常见）或菱形顶饰无可用墙面等 |
| `DSL060` | 超过预算或高度限制：脚本/语句/模块/路径/非空方块数、场地或模块尺寸、顶部高度等 |

实现约定：解析器先建立全部语法诊断；语义阶段尽量汇总多个问题，而不是遇到第一个就停。命令行遇任何诊断向 stderr 打印并返回退出码 `2`，不写任何产物；只有编译完全成功才可能进入预览/写盘。

## 10. 编译报告与公共 API

```python
from blueprint_dsl import compile_script, compile_file, validate_script

result = compile_file("examples/dsl/oak_chapel.mcdsl")
result.blueprint   # 确定性体素 Blueprint（x_min=z_min=y_min=0）
result.report      # 可序列化为 JSON 的编译报告
result.ast         # 解析后的 ScriptAST
result.diagnostics # 成功时为空列表
```

- `compile_script(source, budgets=None) -> CompileResult`
- `compile_file(path, budgets=None) -> CompileResult`（以 UTF-8-sig 读取；读不到文件报 `DSL001`）
- `validate_script(source, budgets=None) -> list[Diagnostic]`
- 编译器本身不执行脚本、不写磁盘；报告写入、渲染和写盘由调用方/CLI 负责。

报告 `schema` 为 `mc-builder.blueprint-dsl-report/1`，主要字段：

```json
{
  "schema": "mc-builder.blueprint-dsl-report/1",
  "dsl_version": 1,
  "script": {"name": "白橡小礼堂"},
  "blueprint": {"size": [40, 30, 54], "y_min": 0, "non_air": 18241, "bounds": [0, 0, 0, 39, 29, 53]},
  "site": {"width": 40, "depth": 54, "ground": "ground", "paths": [{"from": [20, 0, 53], "to": [20, 0, 46], "width": 3, "material": "path"}]},
  "palette": {"wall": {"material": "smooth_sandstone", "display": "平滑砂岩", "category": "structural"}, "rose": {"material": "glass_red", "display": "红色染色玻璃", "category": "glass"}},
  "modules": [{"id": "chapel", "kind": "hall", "at": [5, 0, 6], "size": [32, 12, 40], "roof": "gable", "roof_axis": "z", "top_y": 29, "interior": {"x": [7, 34], "y": [1, 12], "z": [8, 43]}, "decor": {"bookshelves_columns": 24, "tables": 0, "benches_rows": 4, "chandeliers": 3, "planters": 3, "tapestries": 2}, "ornaments": {"buttresses": 11, "cornice_height": 2, "quoins": true, "window_trim": true, "window_arches": true, "door_arch": true, "roof_eaves": 1, "rose": true}}],
  "materials": [{"name": "planks_dark_oak", "display": "深色橡木木板", "count": 11660}, {"name": "stone_bricks", "display": "石砖", "count": 2146}]
}
```

上例节选自白橡小礼堂精装版的真实报告，省略了 `budgets`、完整 `palette` 与其余材料条目。每个模块的 `ornaments` 统计：`buttresses` 为实际落下的扶壁总根数，`cornice_height` 为檐口高度（未用为 0），`quoins`、`window_trim`、`window_arches`、`door_arch`、`rose` 为布尔值，`roof_eaves` 为出檐格数；穹顶使用 `ribs` 标记十字肋。轮廓增强版新增 `bargeboard`（是否给山墙封檐）、`dormers`（双坡老虎窗实际总数，未用为 0）、`stringcourse`（是否至少设一道腰线）与旧的单层字段 `stringcourse_level`（首道腰线墙层号，未用为 `0`）；圆窗/主次老虎窗版新增 `oculi`（实际圆窗总扇数，未用为 0）与 `dormer_crown`（双坡中间老虎窗是否被放大抬高）。墙面浮雕版新增 `stringcourses`（腰线条数，未用为 0）、`stringcourse_levels`（按声明顺序的墙层号列表，未用为 `[]`）、`pilasters`（实际落下的壁柱根数，未用为 0）与 `window_hoods`（实际生成的山花个数，每扇窗每层各计 1，未用为 0）。柱体避让版再新增 `buttresses_skipped` 与 `pilasters_skipped`（因落入同侧门窗/圆窗/门洞 footprint 向外扩 1 格后的留缝区而整根跳过的候选柱数，未用或全部安全时为 0）；这两个计数不计入 `buttresses`/`pilasters` 实际根数。留缝与精确重排版还新增 `buttress_layouts` 与 `pilaster_layouts`：每个声明组一个对象，含 `sides`、`spacing`、`offset`、`width`、`height`、`placed`、`skipped` 与 `suggestions`；`suggestions` 是由 `{spacing, offset, placed}` 组成的至多 2 项列表，所有建议都保持该组朝向、宽度、高度与材质不变且可零跳过落柱，按改动最小与保留柱数优先排序，无需重排时为空列表。隅石柱脚版再新增 `quoin_base`（是否启用了四角落地柱脚，未用为 `false`）；对应角色记在 `specs.walls.quoin_base_role`。山墙浮雕版再新增 `gable_relief`（是否声明 `gable`，未用为 `false`）、`gable_bands`（启用时 2，否则 0）、`gable_rose_frame`（是否启用 `ring`）、`gable_arches`（启用时 4，否则 0）与 `gable_finial`（是否启用顶饰）；对应角色记在 `specs.gable`。多组立面窗与金饰收边版再新增 `window_groups`（声明的 `windows` 组数，未声明为 0；单组为 1）；`specs.windows` 仍为首组兼容对象，另增 `specs.windows_groups` 保存全部组及各自 `sides`。方块着色上，普通老虎窗最高山尖由旧的强调色/屋脊色改为 `dormers material` 的屋顶角色，只有 `crown` 主窗最高山尖继续使用 `ridge` 角色（范例中为 `accent` 金顶）；此变化不增删方块，但会改变装饰面与金饰占比，历史 trial9 的未校准装饰面占比基线随之由 `0.450` 更新为 `0.430`（密度项与诊断分仍 `1.0`，评分规则未改）。它们都是向后兼容的新增键；较早的墙面浮雕基线完整报告见 [wall_relief_example_report.json](../runtime/taste-check/wall_relief_example_report.json)（主厅 2 根壁柱/跳过 0、4 根扶壁/跳过 0，钟塔 8 根壁柱/跳过 0，蓝图 26,954 非空方块），启用 `quoin_base` 后的上一轮手写示例报告见 [generation_trial19_report.json](../runtime/taste-check/generation_trial19_report.json)（主厅 6 根扶壁、2 根壁柱，钟塔 8 根壁柱，两模块均 `quoin_base: true`，蓝图 26,998 非空方块），真实生成对照见 [generation_trial13_compile.json](../runtime/taste-check/generation_trial13_compile.json)（历史，修复前编译器）与后续修复试验记录；更早的对照见 [generation_trial9_compile.json](../runtime/taste-check/generation_trial9_compile.json) 与 [generation_trial11_compile.json](../runtime/taste-check/generation_trial11_compile.json)；上一轮真实生成对照见 [generation_trial18_compile.json](../runtime/taste-check/generation_trial18_compile.json)（主厅 6 根扶壁与 2 根壁柱、钟塔 8 根壁柱全部零跳过，蓝图 64×47×60、31,416 非空方块、13 种材料）；本轮最新手写示例报告见 [gable_relief_example.json](../runtime/taste-check/gable_relief_example.json)（主厅 `gable_relief: true, gable_bands: 2, gable_rose_frame: true, gable_arches: 4, gable_finial: true`，钟塔 `specs.gable: null`，蓝图 60×47×58、27,192 非空方块、13 种材料），最新真实生成对照见 [generation_trial20_compile.json](../runtime/taste-check/generation_trial20_compile.json)（64×47×60、30,682 非空方块、13 种材料；主堂 2 根壁柱/6 根扶壁、钟塔 8 根壁柱均零跳过）。`materials` 同时覆盖原版与模组材料，按数量降序排列。

### 10.1 可选的 `specs` 增量（schema 仍为 `/1`）

为审美诊断，精装版编译器在每个 `hall` / `tower` 模块上额外输出 `specs`。这是**新增的可选字段**：顶层 `schema` 保持 `mc-builder.blueprint-dsl-report/1`，旧报告没有该字段仍可被下游读取；`specs` 只记录规范化后实际采用的设计参数，不含源码行号，也不改变生成的蓝图。

- `walls`：`role`、`thickness`、`plinth_role` / `plinth_height`、`cornice_role` / `cornice_height`、`quoin_role`、`quoin_base_role`（落地隅石柱脚角色，未启用为 `null`），旧的 `stringcourse_role` / `stringcourse_level`（首道腰线的角色与层号，未声明时均为 `null`），以及 `stringcourses`（按声明顺序的 `{"role", "level"}` 列表，未声明为 `[]`）。
- `windows_groups`：按源码声明顺序列出实际采用的全部 `windows` 组（未声明为 `[]`），每个元素结构与上方单组 `windows` 相同并含自己的 `sides`；`specs.windows` 始终等于首组以兼容旧下游。`ornaments.window_groups` 记录组数（未声明为 0）。
- `windows`：实际采用的 `sides`、`spacing`、`width`、`height`、`tiers`、`tier_spacing`，以及 `role`、`trim_role`、`mullions`、`arch`、`hood_role`（窗顶山花结构角色，未声明为 `null`）；这是首组兼容对象，全部组见 `windows_groups`。
- `door`：`side`、`width`、`height`、`role`、`arch`。
- `oculi`：未声明时为 `null`；声明时为 `sides`（规范化朝向列表）、`spacing`、`size`、`at`、`role`、`trim_role`、`count`（实际落下的圆窗总数）。
- `roof`：`kind`、`role`、`height`、`accent_role`、`axis`、`eaves`、`rose_role`、`ribs_role`、`bargeboard_role`、`dormers`、`dormer_role`、`dormer_glass_role`、`dormer_crown`；人字顶 `axis` 为屋脊方向，穹顶 `axis` / `rose_role` / 轮廓增强字段为 `null`、0 或 `false`，十字肋颜色取 `ribs_role`。
- `gable`（仅 `hall`）：未声明 `gable` 浮雕时为 `null`；声明时为 `{"bands_role", "ring_role", "arches_role", "finial_role"}`，后三项未用为 `null`。`tower` 的 `specs` 不含此键。
- `buttresses`：按声明顺序的组列表，每组包含 `sides`、`spacing`、`offset`、`role`、`width`、`height`、`cap_role`；未声明时为空列表。这是脚本的原始声明，不因整根跳过而删改；实际落下的根数看 `ornaments.buttresses`，跳过的候选数看 `ornaments.buttresses_skipped`。
- `pilasters`（`specs` 顶层字段）：按声明顺序的组列表，每组包含 `sides`、`spacing`、`offset`、`role`、`width`、`height`、`base_role`、`cap_role`（未声明柱础/柱帽为 `null`）；未声明时为空列表。同样保留原始声明，实际落下的根数看 `ornaments.pilasters`，跳过的候选数看 `ornaments.pilasters_skipped`。注意它在 `specs.pilasters`，不在 `specs.walls` 内。
- `interior`（仅 `hall`）：`bookshelves`、`tables`、`benches`、`chandeliers`、`planters`、`tapestries`，记录实际行数/数量/长度与角色，未启用为 `null`。

`tools\taste_score.py` 是这些数据的第一个消费者：它按 hall 报告的室内范围与 tower 的墙厚推导内腔并封住门洞，统计真实外露建筑面，输出比例、节奏、尺度、装饰、色彩、统一、场地、室内 8 项诊断。该工具不参与编译或写盘，也不修改蓝图；v0 未校准，不提供总分或候选排序。报告格式、限制与运行方式见 [README](../README.md)。

## 11. 命令行

在克隆的项目根目录下运行：

```powershell
# 只编译并打印摘要（不写任何文件）
& 'tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\oak_chapel.mcdsl

# 编译 + 写报告 + 等轴预览 + 展板；不写存档
& 'tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\starlight_library.mcdsl `
  --report runtime\dsl-check\v2\starlight_report.json `
  --preview runtime\dsl-check\v2\starlight_preview.png `
  --showcase runtime\dsl-check\v2\starlight_showcase.png

# 额外写入一个全新的 1.12.2 存档目录（必须是不存在的新目录）
& 'tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\oak_chapel.mcdsl `
  --world '<存档根目录>\DSL-白橡小礼堂-精装' `
  --world-name 'DSL-白橡小礼堂-精装'
```

参数：

- `script`：`.mcdsl` 路径（必填）。
- `--report <JSON>`：保存完整确定性报告。
- `--preview <PNG>`：等轴预览；`--showcase <PNG>`：带材料统计的展板。`--view front|right|back|left` 选择观察方向，默认 `front`（从 `(+x,+z)` 看）；`right/back/left` 通过绕 Y 轴旋转真实体素后重新绘制对应外表面，`back` 是真正的 `180°` 反面视角而非镜像翻转。
- `--json`：把报告 JSON 打印到 stdout（此时不打印人类摘要；错误仍到 stderr）。
- `--world <DIR>`：调用 `world_writer.write_world(..., chunk_bounds="auto", margin_chunks=...)` 写入新存档。`--world-name` 可覆盖显示名，默认 `DSL-<脚本标题>`；`--margin-chunks` 默认 1；`--overwrite-world` 是显式危险开关，默认拒绝已存在目录。网页工坊不会调用该 CLI 覆盖功能。
- 退出码：`0` 成功；`2` 编译诊断或写盘失败。写盘失败不会留下半成品目录。

## 12. 当前未实现 / 下一步

以下仍只是 [路线图](BLUEPRINT_DSL_PLAN.md) 的方向，**不在当前精装版 v1 能力内**：

- `room`、`corridor`、`stair`、`crypt`、`courtyard`、`garden`、`fountain`、`bridge` 等结构积木，以及 `wing` 自由侧翼；
- 循环、变量、表达式、条件、模块旋转/镜像/端口连接、内嵌功能房间；
- 任意家具、楼梯/地下室深度、自由曲面或自定义纹样的门窗/玫瑰窗母题、更多屋顶样式（当前厅只有 gable/flat，塔只有 dome/flat）；精装装饰是固定的参数化母题，不是任意体素雕塑或导入模型；
- 通用连通性/可达性、逐房间照明充足率、属性测试/模糊测试、随机脚本生成；
- 更大的 T2/T3 预算、分块蓝图、流式写盘、瓦片/LOD 预览与任务取消；
- DSL 实验开关、Web 需求卡到 DSL 的闭环；本地模型生成目前只做到命令行实验（编译诊断回喂、路径对齐/连通审查、最多 3 次、诚实保底），提示与范例已覆盖单厅与一主一从的厅+塔，并加入墙面浮雕语法、圆窗/腰线安全层号公式、山墙浮雕 `gable bands/ring/arches/finial` 教学，以及圆盘玫瑰与可选的第三个低矮通长侧殿；但尚未做多 brief 通过率、风格/规模/配色符合性硬约束、真实模型三体量以上自动生成或写入存档。

因此，当前可以准确表述为：**Blueprint DSL v1 精装版（受约束的 hall/tower 积木、参数化装饰、墙面浮雕与山墙浮雕、圆盘玫瑰与锚定墙顶的顶饰、柱体留缝避让与可执行重排反馈、多组立面窗与普通老虎窗金饰收边、确定性编译器、诊断、CLI、预览/展板与四向等轴对照板、新存档写入）已实现并通过真实游戏加载验证；它不是完整的 M1–M5。** 本地 9B 先在单厅 brief 上写出可编译的赤枫礼拜堂（`generation_trial5.json`），在“一主一从、主次老虎窗、圆窗与尖拱窗分区”的 brief 上经 2 次尝试写出晚钟圣堂（`generation_trial11.json`）；墙面浮雕版在 `generation_trial13` 暴露出柱体撞门问题，修复后 `generation_trial16` 两次尝试得到无审查意见的方案；加入留缝与精确重排参数后，`generation_trial18` 在“晚钟圣堂” brief 上 2 次尝试即 `status=compiled`、无诊断、无审查意见、`fallback_used=false`，主厅与钟塔所有壁柱/扶壁均零跳过。加入山墙浮雕语法、范例与提示后，本地 `ornith-1.5-9b` 在“暖砂岩人字顶主堂、红玫瑰窗、金色菱形顶饰与两侧尖拱盲拱、偏置金肋穹顶钟塔”的新 brief 上经 2 次尝试得到 `generation_trial20`：`status=compiled`、无诊断、无审查意见、`fallback_used=false`，自主写出 `gable bands trim ring trim arches trim finial accent`，主堂 2 根壁柱/6 根扶壁与钟塔 8 根壁柱均零跳过；新例只编译出图，不是稳定通过率或已接入网页的自动生成；网页仍走原模板路径。上一轮手写范例升级为“主堂 + 钟塔 + 低矮通长侧殿”三模块，金饰降噪并把玫瑰改为红玻璃圆盘、顶饰锚定实际墙顶；其后在同一三模块范例上为侧殿西端增加独立 `windows` 组、让普通老虎窗山尖改用屋顶木色而只在 `crown` 主窗保留金顶；本轮新增四向预览板工具与两项合成回归，并验证全部 213 项测试。这几轮都只重编手写范例、检查预览并运行自动化回归，没有重新调用本地模型，因此三模块自动生成仍未实测。

## 13. 验证摘要（2026-12-23 多组立面窗、金饰收边与四向预览板版）

- 四向等轴预览板（最新）：新增 `tools/render_view_board.py`，一次编译同一蓝图后调用 `render_preview(view=front|right|back|left)` 输出四张真实旋转渲染帧，再用 `compose_view_board()` 合成 1760×1560 RGB 展板。`tools\test_render_views.py` **5 项全部通过**：保留原先真实背面显现、四向像素互异/非法视角拒绝、`dsl_compile --view back` 三项；新增合成回归验证四张方向帧按 2×2 卡片居中嵌入、四角色块位置与卡片底色正确，缺帧/未知键被 `ValueError` 拒绝，以及默认标题“脚本名 · 四向等轴预览”和尺寸副标题。逐个运行全部 **12 个**测试模块共 **213 项全部通过**（DSL 72、展示层 6、生成器 21、模组支持 5、渲染视角 5、需求修订 46、存档库 9、风格分桶 9、审美评分 18、审美验证 8、多区域写盘 9、天光写盘 5）。当前范例输出在 `runtime\taste-check\twilight_wall_finish_views.png`（1760×1560）及同目录 `twilight_wall_finish_front.png`（1546×1112）、`twilight_wall_finish_right.png`（1546×1191）、`twilight_wall_finish_back.png`（1546×1087）、`twilight_wall_finish_left.png`（1546×1087）。四帧取自同一份 **70×47×60、36,392 非空方块** 最终范例，未改建筑几何、生成器或存档，未调用本地生成模型，未做游戏内验收。
- 多组立面窗与金饰收边（上一轮）：`tools\test_blueprint_dsl.py` **72 项通过**，`WindowGroupTests` 新增 3 项，验证主厅北向高窗组与东西窄窗组各自落位并互不串扰、钟塔两组不同高度的窗组、跨组重复立面及多组 `windows` 与同侧 `oculi` 冲突均报 `DSL012`，同时验证未声明 `windows` 的朝向仍可单独使用 `oculi`。老虎窗测试改为断言普通小老虎窗最高山尖用屋顶角色 `roof`、不取强调色，只有 `crown` 中央放大窗最高格使用 `accent`。手写范例断言同步为 **70×47×60、36,392 个非空方块、13 种原版材料**（深色橡木木板 18,666、平滑砂岩 6,288、石砖 5,304、草方块 2,134、橡木木板 2,036、蓝玻璃 1,184、金块 486、书架 144、红玻璃 108、石头 30、红羊毛 6、萤石 3、橡树叶 3），并核对报告 `gallery.ornaments.window_groups=2` 与 `specs.windows_groups` 的两组内容（首组南北向 `width=3,height=4,mullions=true`，次组西向 `spacing=11,width=3,height=5,mullions=false,arch=true`）。`tools\test_dsl_generate.py` **21 项通过**，新增提示断言确认多组窗按立面分区、同朝向最多一组、窄立面可省窗棂，以及普通老虎窗山尖随屋顶木色、仅 `crown` 窗用强调色金顶；参考范例消息可编译并含三模块及侧殿两组窗。`tools\test_taste_score.py` **18 项通过**，评分规则未改，仅把历史 `generation_trial9` 的装饰面占比基线从 1.6 的 `0.450` 同步为 `0.430`（密度项与诊断分仍 `1.0`）。当时在项目 `tools` 目录用 `.\.venv\Scripts\python.exe` 逐个运行全部 **12 个**测试模块，共 **211 项全部通过**（渲染视角当时为 3 项）。现行手写范例编译产物在 `runtime\taste-check\twilight_wall_finish_report.json`，预览与展板为同目录 `twilight_wall_finish_back.png`、`twilight_wall_finish_showcase.png`；当时未调用本地生成模型、未写游戏存档、未做游戏内或独立视觉模型验收。
- 四向预览（上一轮，历史快照）：`render_preview.py` 的 `IsoRenderer`、`render_transparent`、`render_preview`、`render_showcase` 新增 `view="front|right|back|left"`；`dsl_compile.py` 与独立渲染入口新增同名 `--view` 参数。`right/back/left` 分别用 `numpy.rot90` 绕 Y 轴旋转体素 `90°/180°/270°`，可见面剔除、深度排序与投影都在旋转后的真实网格上重新计算。新增 `tools\test_render_views.py` **3 项全部通过**：红色背面方块在前视被石层遮住、后视真实显现；四个方向像素输出互不相同、非法视角抛 `ValueError`；CLI `--view back --preview --showcase` 成功生成两张图。项目虚拟环境逐个运行全部 **12 个**模块共 **208 项全部通过**（在 205 项基础上新增渲染视角 3 项）。`runtime\taste-check\twilight_revision_final_{front,right,back,left}.png` 与 `twilight_revision_final_views.png` 为同一蓝图四向实绘；本轮只新增观察方式，不修改蓝图几何、生成器或存档。
- 上一轮手写范例与回归：`tools\test_blueprint_dsl.py` **69 项通过**，在既有玫瑰/山墙测试中扩充圆盘玫瑰与锚点断言：半径 3 内全部为红玻璃、仅圆心一格为屋面花心、半径 4 外圈全部为屋面暗边且不取 `ridge`；验证 `ridge` 只影响最高屋脊，高低屋顶的 `gable finial` 均锚定实际可用墙顶 `top_k` 且外凸；示例断言更新为三模块 `twilight_belltower` **70×47×60、36,339 个非空方块、13 种原版材料**，主厅与侧殿仍零跳过，报告新增侧殿全零装饰数据。`tools\test_dsl_generate.py` **21 项通过**，新增提示回归确认可选低矮通长侧殿的语法、定位与不强加约束，参考范例消息可编译并含 `hall/tower/hall`。`tools\test_taste_score.py` **18 项通过**，评分规则未改，仅同步圆盘玫瑰与侧殿改变了几何基线：白橡装饰面占比 0.418、玻璃 0.029、金饰 0.043；星港未校准装饰综合项 0.937、装饰面占比 0.475、密度项 0.874；历史 trial9 的装饰面占比 0.450、启发密度项 1.0、诊断分 1.0。
- 上一轮全量项目回归（历史；后续总数见上方最新条目）：在 `D:\MC-Builder\AI-Builder\tools` 用项目虚拟环境 `.\.venv\Scripts\python.exe` 逐个运行全部 **11 个** `test_*.py` 模块，**205 项全部通过**：`test_blueprint_dsl` 69、`test_display` 6、`test_dsl_generate` 21、`test_mod_support` 5、`test_requirements_revision` 46、`test_save_manager` 9、`test_taste_bucket` 9、`test_taste_score` 18、`test_taste_validation` 8、`test_world_writer_regions` 9、`test_world_writer` 5。
- 上一轮手写范例实测：`runtime\taste-check\twilight_revision_final.json`、`twilight_revision_final.png`、`twilight_revision_final_showcase.png`。主堂 `32×18×40` 顶 y=37、钟塔 `14×34×14` 顶 y=46、低矮侧殿 `14×10×40` 顶 y=16；主堂保留 6 根扶壁/2 根壁柱（均零跳过）、4 个窗山花、3 个圆窗、6 只主次老虎窗、双腰线、完整山墙浮雕与室内陈设，金块由 1,235 降至 514，红玻璃由 56 增至 108。侧殿仅有低人字顶、小尖拱窗与砂岩线脚，无柱、无室内陈设、无玫瑰/山墙浮雕。已人工核对预览与展板，并把 A–F 候选交独立子代理仅看预览作定性比较，最终采用 D；这是设计参考，不是校准后的 VLM 分数或游戏内验收。本轮没有调用本地生成模型，也没有写入游戏存档。
- 山墙浮雕回归（上一轮，历史）：`tools\test_blueprint_dsl.py` 当时 **69 项通过**，新增 `GableReliefTests` 3 项。偶跨 30、高 16 的测试厅验证：`ring` 只在 `16<dx²+dy²≤25` 补外环并外凸；两端各两座盲拱共 4 座，竖框层保留内侧山墙，拱顶逐格外凸；`bands` 下道外凸、上道齐墙并在玫瑰圆域让开；`finial` 按可用墙面居中收边为宽 2/4/4/2。奇跨 31、高 15 的轴测测试厅验证 5 格宽尖拱的 `k=7` 两侧肩格与 `k=8` 中央尖顶，以及奇跨菱形顶饰宽 1/3/5/3。第三项验证报告字段 `gable_relief/gable_bands/gable_rose_frame/gable_arches/gable_finial` 与 `specs.gable` 四角色（仅 `bands` 时其余为 `null`），重复 `gable` 为 `DSL011`，窄墙/低屋顶/无玫瑰/错误屋顶为 `DSL050`，非结构角色为 `DSL021`，外凸越界为 `DSL030` 且内移 1 格后通过。当时示例为 `twilight_belltower` **60×47×58、27,192 非空方块、13 种材料**，主厅完整山墙浮雕五项报告为 `true/2/true/4/true`，`specs.gable` 为 `{"bands_role":"trim","ring_role":"trim","arches_role":"trim","finial_role":"accent"}`，钟塔 `specs.gable=null`。
- 全量项目回归（上一轮，历史）：全部 **11 个** `test_*.py` 模块当时 **204 项全部通过**：`test_blueprint_dsl` 69、`test_display` 6、`test_dsl_generate` 20、`test_mod_support` 5、`test_requirements_revision` 46、`test_save_manager` 9、`test_taste_bucket` 9、`test_taste_score` 18、`test_taste_validation` 8、`test_world_writer_regions` 9、`test_world_writer` 5。当时 trial9 基线期望为装饰面占比 0.465、启发密度项 0.927、诊断分 0.964；本轮圆盘玫瑰与侧殿改变几何后才更新为上方数值。
- 生成器提示回归（上一轮，历史）：`tools\test_dsl_generate.py` 当时 **20 项通过**。新增回归确认系统提示教会 `gable bands <结构角色> [ring …] [arches …] [finial …]` 的固定顺序、仅结构角色、只用于带 `rose` 的人字顶、`height≥15`、`ring` 外环不越实体山墙、`arches` 跨度门槛 27 与窄墙去掉 `arches` 的写法，并要求带玫瑰的人字顶范例使用山墙浮雕；参考范例消息可直接编译且报告五个 gable 字段。更早的回归继续覆盖 `pilasters`/`buttresses` 留缝与整根跳过、精确重排建议 `every 8 offset 9`（保留 8 根、跳过 0）、安全保底模板 `buttresses along west east every 9 offset 8` 实际零跳过、故意冲突间距只回喂 1 次即采用建议、`quoin_base` 紧跟 `quoins` 且安全模板可编译，以及旧有 oculi/crown、圆窗/腰线安全层号、单厅不得照抄塔楼与交替范例消息测试。
- 山墙浮雕手写范例（上一轮，历史）：`runtime\taste-check\gable_relief_example.json` 是完整编译报告，另见 `gable_relief_example.png` 与 `gable_relief_example_showcase.png`。蓝图 **60×47×58、27,192 个非空方块、13 种原版材料**（较更早一轮 26,998 增加 194，金块 1,194→1,235）。主厅 `30×18×36`、钟塔 `14×34×14` 原有双腰线/壁柱/窗山花/室内陈设保持；主厅当时新增山墙浮雕五项报告 `true/2/true/4/true`，钟塔无 `gable`。已人工查看预览与展板，确认两端山墙层次与对称尖拱盲拱；未做游戏内验收。
- 山墙浮雕真实生成试验（上一轮，历史）：本地 `ornith-1.5-9b` 在全新“暖砂岩人字顶主堂、红玫瑰窗、金色菱形顶饰与两侧尖拱盲拱、偏置金肋穹顶钟塔”brief 上生成 `generation_trial20`，产物在 `runtime\taste-check\generation_trial20.json`、`.log`、`.mcdsl`、`.png`、`_showcase.png`、`_compile.json` 与未校准审美 `_report.json`。第 1 次约 21.79 秒编译通过，但留缝审查报 `GEN_PILLAR_CLEARANCE`，给出主堂壁柱 `every 12 offset 9`、扶壁 `every 12 offset 13` 等可执行建议；第 2 次约 16.98 秒采用建议后 `status=compiled`、`attempts_used=2`、`fallback_used=false`、无诊断/无审查意见。蓝图 **64×47×60、30,682 非空方块、13 种原版材料**（金块 1,379），主堂 `32×18×40` 自主写出 `gable bands trim ring trim arches trim finial accent`，报告 2 道石带、玫瑰外环、4 座尖拱盲拱与金色顶饰；主堂 2 根壁柱/6 根扶壁、钟塔 `14×34×14` 8 根壁柱均零跳过，钟塔 `specs.gable=null`，另有 6 个叠层窗山花、2 扇红圆窗与金肋穹顶。该试验只编译、出图与测量，未写游戏存档，未做游戏内或独立视觉模型验收，也不构成多 brief 稳定通过率证据。
- 上一轮落地隅石柱脚版覆盖（历史，现由下方最新条目取代）：`tools\test_blueprint_dsl.py` **66 项通过**（上一轮总数，现为 69）。`WallReliefTests` 的 8 项覆盖多条腰线的声明顺序/材料/外凸 1 格与报告兼容字段、厅壁柱的柱础柱帽/仅染外墙面/不泄漏到其他朝向/每根计 1、塔楼多腰线与四向壁柱、窗顶山花的三层收分（宽 3 时 5/3/1）与外凸 1 格、非法语法和放不下的诊断，以及壁柱外凸越出场地 `DSL030`。柱体避让版把冲突测试改为表驱动：南侧拱门中央柱被整根跳过（只落 2 根、跳过 1 根，门心各层无壁柱方块，两侧柱础与金帽完整）、三个壁柱候选都碰带山花的窗时全部跳过（落 0、跳过 3）、圆窗两侧的 2 根保留而压环的 1 根跳过、扶壁碰到窗时只跳过冲突的 3 根（落 0、跳过 3）、塔楼窗跳过 1 根；另验证部分跳过时 `specs` 保留原始声明、全部跳过仍编译成功且不为未落下的柱要求场地余量。柱体留缝版把避让规则收紧为 footprint 向外扩 1 格留缝，并验证 `pilaster_layouts`/`buttress_layouts` 的 `placed/skipped/suggestions`：不安全组给出零跳过安全参数（如 `every 16 offset 7` 保留 2 根、`every 16 offset 15` 保留 1 根），安全组 `suggestions=[]`；原表驱动用例继续验证拱门中心柱、带山花窗、圆窗石环、扶壁与塔窗的整根跳过、部分/全部跳过的报告与场地余量。落地隅石柱脚新增 2 项：验证 24×10×24 测试厅四角最低层 2×2 外挑柱脚（16 个柱脚格为 `quoin_base` 角色、第二层无投影且恢复贴墙角柱、内伸隅石臂保持 `quoins` 角色）及报告字段；验证不写 `quoin_base` 时旧 `quoins` 四角无投影、不改变角格角色，缺 `quoins`/顺序错误/缺角色为 `DSL001`，非结构角色为 `DSL021`，贴场地边为 `DSL030` 且内移 1 格后通过。示例断言更新为 `twilight_belltower` 编译 60×47×58、26,998 非空方块、13 种材料，主厅 6 根扶壁/2 根壁柱（各跳过 0 根）/2 道腰线/4 个窗山花，塔楼 8 根壁柱（跳过 0 根）/2 道腰线/6 个叠层窗山花，两体量 `ornaments.quoin_base=true`、`specs.walls.quoin_base_role="trim"`。
- 上一轮全量项目回归（历史记录，本轮已更新为上方 204 项）：在 `D:\MC-Builder\AI-Builder\tools` 用项目虚拟环境 `.\.venv\Scripts\python.exe` 逐个运行全部 **11 个** `test_*.py` 模块，**200 项全部通过**：`test_blueprint_dsl` 66、`test_display` 6、`test_dsl_generate` 19、`test_mod_support` 5、`test_requirements_revision` 46、`test_save_manager` 9、`test_taste_bucket` 9、`test_taste_score` 18、`test_taste_validation` 8、`test_world_writer_regions` 9、`test_world_writer` 5。其中 `test_taste_score` 的 trial9 基线期望仍为上一轮“腰线在门窗处断开”后的装饰面占比 0.465、启发密度项 0.927、诊断分 0.964；评分规则未改，上一轮 `quoin_base` 是 opt-in，不改变旧基线。
- 上一轮生成器提示回归（历史记录，本轮已更新为上方 20 项）：`tools\test_dsl_generate.py` **19 项通过**。系统提示现在告知模型：`pilasters`/`buttresses` 碰到或紧贴同侧门窗、圆窗、门框/窗饰及其留缝区时编译器会整根跳过并计入报告，安全柱保留；如果审查反馈给出“保持宽度、高度与材质不变，把 every/offset 改为某值即可保留 N 根、跳过 0 根”的建议，下一版应直接采用。测试断言不安全 fixture 的反馈包含具体朝向与 `every 8 offset 9`（保留 8 根、跳过 0 根）；fallback 的 `buttresses along west east every 9 offset 8` 实测 8 根全部落下、跳过 0，故意换成冲突间距时只回喂 1 次就成功采用安全 fallback（`attempts_used=1`、`fallback_used=false`、无诊断），报告为 `buttresses=0, buttresses_skipped=8`。新增回归确认提示包含“隅石柱脚 `quoin_base <结构角色>`”的语法、紧跟 `quoins` 且不可单独/换行/前置的约束，并验证安全保底模板使用 `quoins trim quoin_base trim` 后可编译且报告 `ornaments.quoins=true`、`ornaments.quoin_base=true`。旧有 oculi/crown、圆窗/腰线安全层号、单厅不得照抄塔楼与交替范例消息测试保持通过。
- 真实产物与修复对照：经典两例白橡小礼堂 **40×30×54、18,241 非空方块、13 种材料**、星港双塔图书馆 **88×43×72、45,458 非空方块、13 种材料**，已在真实 Forge 1.12.2 加载并实拍（报告、预览、展板在 `runtime\dsl-check\v2\`）。手写 `twilight_belltower` 启用 `quoin_base trim` 后、加入山墙浮雕前为 **60×47×58、26,998 非空方块、13 种材料**，该轮报告在 `runtime\taste-check\generation_trial19_report.json`；本轮加山墙浮雕后为 **27,192 个非空方块**（较上一轮 +194），最新报告在 `runtime\taste-check\gable_relief_example.json`；较早保存的 `runtime\taste-check\wall_relief_example_report.json` 为 26,954 个非空方块、主厅 4 根扶壁，是扶壁布局调整前的历史基线（当前同源脚本仅去掉两条 `quoin_base trim` 时为 26,976 个非空方块，故上一轮实际增量 +22）。`generation_trial13` 是修复前的历史生成（60×51×66、33,066 非空方块、13 种材料），当时主厅 5 根壁柱/6 根扶壁中有柱体覆盖门框或压在窗上；用修复后的编译器原样重编同一份 `generation_trial13.mcdsl`，产物为 `runtime\taste-check\generation_trial13_fixed.png` 与 `generation_trial13_fixed_compile.json`：主厅扶壁 **4 根落下、跳过 2**，壁柱 **4 根落下、跳过 1**（原来贯穿门洞的中央柱整根消失，门框与拱门连续），钟塔 8 根壁柱、跳过 0；蓝图变为 **60×51×66、33,016 非空方块、13 种材料**。随后在同一“晚钟圣堂” brief 上重跑真实本地 `ornith-1.5-9b` 得到 `generation_trial16.json`：第 1 次编译通过但客观路径审查报 `GEN_PATH_GAP`（路径距入口 6 格），回喂后第 2 次编译通过且无诊断/无审查意见，`status=compiled`、`attempts_used=2`、`fallback_used=false`。trial16 蓝图 **60×47×64、27,314 非空方块、13 种原版材料**，主厅 `30×18×36` 位于 `(22,0,10)`：2 根壁柱/跳过 0、4 根扶壁/跳过 0、2 道腰线（4、13 层）、4 个窗顶山花、3 扇圆窗、6 只老虎窗（中间放大）、32 列书架/4 排长椅/3 盏吊灯/3 个花槽/2 幅挂毯；钟塔 `14×34×14` 位于 `(4,0,30)`：8 根通高壁柱/跳过 0、2 道腰线、6 个叠层窗山花、2 扇红圆窗与金肋穹顶。其预览、展板、编译报告与未校准诊断分别在 `runtime\taste-check\generation_trial16.png`、`_showcase.png`、`_compile.json`、`_taste.json`；这次模型本身就选了安全柱位，因此跳过数为 0，整根避让的真实触发证据是上一条 trial13 重编与自动化测试。
- 留缝与精确重排真实试验（2026-12-23）：`generation_trial17` 使用泛化的“调整 offset/every”反馈，同一“晚钟圣堂” brief 连续 4 次尝试均无法收敛到零跳过，最终 `compiled_with_notes`、`fallback_used=false`，主堂只有 1 根壁柱、4 根扶壁，说明只报“会跳过”不足以指导模型。编译器新增 `pilaster_layouts`/`buttress_layouts` 的精确建议后，`generation_trial18` 第 1 次编译通过但审查给出安全参数（主堂壁柱 `every 12 offset 9` 保留 2 根；扶壁 `every 12 offset 13` 保留 6 根或 `offset 1` 保留 8 根），第 2 次约 20.26 秒编译通过且无诊断、无审查意见，`status=compiled`、`attempts_used=2`、`fallback_used=false`。trial18 蓝图 **64×47×60、31,416 非空方块、13 种原版材料**：主堂 `32×20×40` 有 6 根扶壁/跳过 0、2 根壁柱/跳过 0、双腰线（4/13）、4 个窗顶山花、3 扇圆窗、6 只主次老虎窗；钟塔 `14×34×14` 有 8 根通高壁柱/跳过 0、双腰线、6 个叠层窗山花与 2 扇红圆窗；预览、展板、报告、脚本与生成记录在 `runtime\taste-check\generation_trial18*`。入口特写已人工查看，拱门、橙色门扇与连续石框完整，无窗饰/壁柱穿门、切框或粗框残留。该试验只编译出图，未写存档，也未做游戏内或独立视觉模型验收。
- 落地隅石柱脚试验（2026-12-23）：用更新后的编译器重编手写 `twilight_belltower.mcdsl`，产物为 `runtime\taste-check\generation_trial19.png`、`generation_trial19_showcase.png`、`generation_trial19_report.json` 与 `generation_trial19_compile.json`。蓝图 **60×47×58、26,998 个非空方块、13 种原版材料**；主厅 `30×18×36` 与钟塔 `14×34×14` 的 `ornaments.quoin_base` 均为 `true`、`specs.walls.quoin_base_role="trim"`。主厅 6 根扶壁/2 根壁柱（均跳过 0）、4 个窗山花、2 道腰线，钟塔 8 根通高壁柱（跳过 0）、6 个叠层窗山花、2 道腰线，室内陈设保持。对照只去掉两条 `quoin_base trim` 的同源脚本，非空方块 26,976→26,998（**+22**：主厅新增 10 格、钟塔新增 12 格；其余外挑脚位与已有同材质扶壁或墙体重合，只重染为柱脚角色，因此不增加方块数）。较早保存的 `wall_relief_example_report.json` 为 26,954、主厅 4 根扶壁，是扶壁布局调整前的历史基线，不用于本轮增量比较。已查看预览与展板确认各墙角底部形成外挑基座。该试验是手写示例重编，不是新的真实模型生成，未写入游戏存档，也未做游戏内验收。
- 实验工具与边界：`taste_score.py` 仍只输出未校准诊断（`calibrated=false`、`ranking_eligible=false`、`total=null`），风格桶仅分组不排序；生成器仍为有限次尝试的实验闭环。`generation_trial13_taste.json`（历史产物）测得装饰母题 19 类、装饰面占比 0.486、金饰点缀面占比 0.130、玻璃占比 0.027，未校准 `ornamentation` 为 0.91；`generation_trial16_taste.json` 为 19 类、装饰面占比 0.531、金饰点缀面占比 0.145、玻璃占比 0.034，未校准 `ornamentation` 为 0.798，并提示扶壁/窗间距模数不一致、饰面偏多与配色独立材料偏多。两次是不同的生成设计，诊断仅用于定位，不能当质量裁决或跨版本排名。真实单厅、双体量与墙面浮雕生成试验都只编译出图、不写存档，详见 README 与 [审美规划稿](TASTE_PLAN.md)；网页集成、完整多模块生成、塔内陈设与稳定通过率仍属未实现。
