# AI-Builder · 本地 AI 建筑工坊

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](https://www.python.org/)
[![Minecraft 1.12.2](https://img.shields.io/badge/Minecraft-Java%201.12.2-62B47A.svg)](https://www.minecraft.net/)

**用中文描述一座建筑，在本地生成可检查的方案预览，再把成品写入一个全新的 Minecraft Java 1.12.2 原版存档。**

AI-Builder 是一个面向 Windows 的本地优先创意建筑工具。它把“需求整理、约束校验、方块蓝图、等轴预览、审美诊断、安全写盘”串成可复现的流水线：网页工坊适合从自然语言或参考图出发完成一次完整设计；Blueprint DSL v1 则用受约束的积木脚本描述多模块建筑，适合精确控制造型，也适合让本地模型在编译器反馈下迭代。

![AI-Builder 展示例：赤枫礼拜堂·暮钟版的四向等轴预览](runtime/taste-check/twilight_navigation_views.png)

> 上图由仓库中的手写范例 `examples/dsl/twilight_belltower.mcdsl` 经确定性编译器生成。当前版本产出 **70×47×60、36,352 个非空方块、14 种原版材料**，包含主厅、钟塔与低矮通长侧廊；侧廊与主堂、钟塔之间的共享墙各开了一座带石砖拱框的尖拱门，主堂东侧观礼廊内有一座宽 2 格、升高 8 格、带 3 格顶层平台的原版石砖直跑楼梯，并由路线检查确认从主堂南门外可经侧廊走进钟塔、登上楼梯顶层平台。

## 两条使用路径

| 路径 | 输入 | 适合做什么 |
|---|---|---|
| **网页工坊** | 中文描述，可选参考图 | 整理需求卡、生成模板化建筑预览、查看材料估算、确认后写入新存档，并在存档库里取回或管理成品 |
| **Blueprint DSL v1** | `.mcdsl` 脚本，或本地模型生成的脚本 | 精确组合主厅、塔楼、屋顶、窗、门、装饰、室内直跑楼梯与陈设，可在贴合模块间开共享墙拱门并检查入口及楼梯顶层平台的可达性，输出蓝图、报告、预览、展板或新存档 |

## 主要能力

- **从想法到落地有明确关卡**：网页路径先生成并允许修改需求卡，再生成方案预览，只有再次确认才会施工；默认拒绝覆盖已有存档目录。
- **真正的方块蓝图与真实存档写入**：编译器输出逐格方块数据；写盘器生成 Minecraft Anvil 区域文件、`level.dat`，计算并保存天空光与方块光，可跨多个 512×512 区域写入。产物只包含 Minecraft Java 1.12.2 原版方块，不依赖任何额外加载器或扩展。
- **丰富的建筑语汇**：主厅人字顶/平顶、塔楼穹顶/平顶、外挑屋檐、屋脊、封檐板、圆盘玫瑰窗、普通与主次老虎窗；门窗外框、窗棂、尖拱、圆窗、扶壁、隅石、落地柱脚、多层腰线、壁柱、窗顶山花、山墙石带/外凸圆环/盲拱/顶饰；室内可布置直跑楼梯，以及书架、长椅、桌椅、吊灯、花槽、挂毯等陈设。
- **模块、入口与楼梯可达性**：模块之外的 `opening` 可在直接贴合的 `hall`/`tower` 共享墙上贯穿整段合并墙层，开凿带可选结构拱框的矩形或尖拱门洞；`hall`/`tower` 内的 `staircase` 声明会展开为带朝向元数据的原版楼梯踏步、实心完整方块支撑和顶层平台，并保留踏步、支撑、落脚位置与头顶净空，后续家具和另一座楼梯不能占用。`route` 从首个外部正门门外出发，以确定性的四向体素 BFS 检查能否到达所列模块的室内或楼梯的最上层平台；寻路要求宽 0.6、高 1.8 的玩家保持 2 格脚头净空，可上跳 1 格、下落至多 3 格。所有非空气方块按完整碰撞体处理，连续抬高的直跑楼梯可沿逐级抬升的可站脚位走到顶层平台，寻路器不读取楼梯形状或朝向元数据。旧脚本不写这些新声明时保持原行为；这是蓝图层面的净空/路径验证，不是游戏内实机行走或完整物理模拟。
- **可执行的柱体避让规则**：壁柱与扶壁会逐格避让同侧门窗、圆窗及其装饰轮廓并留出一格实墙；报告会给出保持材质与高度不变的安全间距/偏移建议，供模型或设计者重排。
- **多视角预览与展板**：支持 `front / right / back / left` 四个真实旋转视角、带材料统计的展板，以及一次渲染四视图并合成的 2×2 对照板。
- **本地模型实验闭环**：本地文本模型按 brief 写 DSL；编译失败时回喂带行号和修复提示的中文诊断，成功后继续做路径对齐、柱体避让等客观检查。达到次数上限会诚实降级到安全保底模板，而不是把保底伪装成模型成功。
- **纯原版材料，跨版本写清边界**：公开版只使用 Minecraft Java 1.12.2 原版材料；多版本支持按目标版本独立适配，材料、方块语义与验收范围见 [迭代计划单](docs/ITERATION_PLAN.md)。模型权重、Minecraft 本体与运行时二进制不随本仓库分发。
- **本地优先**：网页只监听 `127.0.0.1:8765`，文本模型默认监听 `127.0.0.1:8080`，视觉模型默认监听 `127.0.0.1:8081`；不包含遥测或把设计自动上传到云端的逻辑。

## 画面预览

| 网页工坊 · 暗色主题 | 真实游戏内 · 风格化室内 |
|---|---|
| ![暗色主题下的 AI-Builder 首页](docs/screenshots/theme-dark-desktop.png) | ![真实游戏内实拍：星穹圣殿中殿、成排长椅、花槽与真实灯光](docs/screenshots/real-game-interior.png) |
| **Blueprint DSL · 山墙浮雕展板** | **Blueprint DSL · 星港双塔图书馆（纯原版渲染预览）** |
| ![赤枫礼拜堂山墙浮雕与展示板](runtime/taste-check/gable_relief_example_showcase.png) | ![由石英、海晶石、暗海晶石、丛林木与青色玻璃重建的星港双塔图书馆](docs/screenshots/dsl-starlight-library-vanilla.png) |

更多对照图、不同阶段的历史截图和实测数据见 [开发日志](CHANGELOG.md) 与 [文档目录](docs/)。

## 快速开始

### 环境要求

- Windows 10/11 + PowerShell
- Python **3.12**（本仓库在 Python 3.12.14 上验证）
- Node.js 22 + npm（仅用于安装 `tools/mcdata` 的方块注册数据依赖）
- 可选：NVIDIA 显卡与 CUDA 环境，用于运行本地文本/视觉模型
- 可选：Minecraft Java 1.12.2 原版（写存档后进游戏参观；无需安装额外加载器或扩展）

### 1. 克隆与安装

```powershell
git clone https://github.com/Badqf/AI-Builder.git
Set-Location AI-Builder

# Python 虚拟环境与依赖
py -3.12 -m venv tools\.venv
& '.\tools\.venv\Scripts\python.exe' -m pip install -r tools\requirements.txt

# 方块注册数据所需的 Node 依赖
npm --prefix tools\mcdata ci
```

如果本机的 SSH 访问 GitHub 使用 443 端口，也可以克隆：

```powershell
git clone ssh://git@ssh.github.com:443/Badqf/AI-Builder.git
```

仓库**不包含**数 GB 的 GGUF 模型、`llama.cpp` 二进制、Python 虚拟环境、Node 依赖目录、生成日志或任何真实 Minecraft 存档。仅编译 DSL、生成预览/展板/报告、运行测试都不需要启动模型。

### 2. 启动网页工坊（可选）

```powershell
& '.\start-web.ps1'          # 启动并打开浏览器
& '.\start-web.ps1' -NoBrowser # 只启动服务
& '.\stop-web.ps1'            # 停止网页服务并释放显存
```

也可以双击 `启动AI建筑工坊.cmd` / `停止AI建筑工坊.cmd`。使用参考图前另行启动视觉服务；只输入文字不需要它：

```powershell
& '.\start-vision.ps1'
& '.\stop-vision.ps1'
```

`start-web.ps1` 在需要时会调用 `start-model.ps1` 启动文本模型。关闭浏览器标签不会停止后台服务，不再使用时请运行停止脚本。进 Minecraft 前建议先停工坊与视觉服务，避免 8 GB 显存档位下显存争用。

### 3. 补齐本地模型（仅本地 AI 功能需要）

启动脚本默认查找以下文件，请从模型/运行时各自官方发布页获取并遵守其许可证，再按同名路径放置：

| 默认路径 | 用途 | 默认端口 |
|---|---|---|
| `models\Ornith-1.5-9B-Q5_K_M.gguf` | 纯文本主理解模型，整理需求与实验性写 DSL | 8080 |
| `models\Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf` | 参考图视觉模型 | 8081 |
| `models\mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf` | 视觉模型多模态投影文件 | 8081 |
| `runtime\llama.cpp\llama-server.exe` | 本地推理服务运行时 | — |

当前启动脚本按 NVIDIA CUDA 环境编写，并假定匹配的 CUDA 运行库可用；CPU、AMD 或其他后端需要自行调整 `start-model.ps1` / `start-vision.ps1` 中的可执行文件与 `--n-gpu-layers` 等参数。

## 使用 Blueprint DSL v1

Blueprint DSL 是声明式的受约束建筑语言：编译器解析并校验脚本，再确定性地展开为方块蓝图，**不执行脚本里的任意代码**。当前 WP1.1 支持室内直跑 `staircase`、共享墙 `opening` 与入口/模块/楼梯 `route` 可达性校验。完整语法、数值范围、错误码与报告字段见 [Blueprint DSL v1 规范](docs/DSL_V1_SPEC.md)。

下面是一份可直接编译的完整示例 `examples/dsl/oak_chapel.mcdsl`：

```text
# 白橡小礼堂 —— 暖砂岩、深橡木屋面和金色玫瑰窗的哥特式小教堂
script "白橡小礼堂" version 1

palette {
    ground = grass
    path = stone
    wall = smooth_sandstone
    trim = stone_bricks
    accent = gold_block
    floor = planks_oak
    roof = planks_dark_oak
    glass = glass_blue
    rose = glass_red
    lamp = glowstone
    furniture = planks_dark_oak
    bookshelf = bookshelf
    cloth = wool_red
    plant = leaves_oak
}

site 40 x 54 {
    ground = ground
    path from (20, 0, 53) to (20, 0, 46) width 3 material path
}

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

### 只编译，不写存档

```powershell
# 打印摘要
& '.\tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\oak_chapel.mcdsl

# 编译当前带共享墙拱门的三模块展示例，并生成预览、展板与 JSON 报告
& '.\tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\twilight_belltower.mcdsl `
  --preview runtime\taste-check\twilight_navigation.png `
  --showcase runtime\taste-check\twilight_navigation_showcase.png `
  --report runtime\taste-check\twilight_navigation_report.json
```

`--view right|back|left` 可切换真实旋转后的视角；`--showcase` 生成带材料统计的展示板；`--json` 把完整报告打印到标准输出。成功摘要还会列出楼梯的位置、朝向、级数、宽度、平台长度、方块数与上层落脚点，以及共享墙开口的模块对、墙层范围、跨度、宽高、净空结果和每条路线的入口、目标类型与步数。编译失败或可达性检查未通过时返回退出码 `2`，不写产物。

### 生成四向等轴预览板

```powershell
& '.\tools\.venv\Scripts\python.exe' tools\render_view_board.py examples\dsl\twilight_belltower.mcdsl `
  --out-dir runtime\taste-check --stem twilight_navigation
```

该命令只编译一次，从四个真实旋转后的视角分别渲染，再合成 1760×1560 的 2×2 对照板，同时保留四张独立视角图。

### 室内直跑楼梯

在 `hall` 或 `tower` 模块内声明一座原版楼梯：

```text
staircase gallery_stair at 55 22 facing south rise 8 material stair width 2 landing 3
```

`at x z` 是最低一级踏步所在的水平格（绝对世界坐标）；玩家从行进方向反侧相邻一格的室内地面 `y+1` 起脚。`facing` 指向楼上，`rise` 为 1–16 级，`material` 必须引用 `palette` 中的楼梯角色（如 `stair = stairs_stone_brick`），只接受原版 1.12.2 的 14 种完整楼梯方块。可选的 `width` 为 1–3，沿行进方向向右展开；`landing` 为 1–8，指定最高踏步之后同高度的平台深度，缺省分别为 1 和 3。每一级踏步与顶层平台下方的空间用模块 `floor` 角色填满实心完整方块（`tower` 未声明 `floor` 时回退到墙材）；最低踏步直接位于室内地面 `y+1` 上方，其余各级从 `y+1` 起支撑到该方块下一格。登梯接近位置、各级踏步上方与平台上方须连续留空。编译器先校验越界、目标已有方块、实体重叠或净空被占用；楼梯落位后，家具和其他楼梯还会自动避开其已保留的实体与通行净空。模块报告中的 `staircases` 列出每座楼梯的 `id`、朝向、踏步与平台坐标、上层脚位与 `block_count`。整份脚本最多 8 座楼梯，超出预算会以 `DSL060` 拒绝编译。

没有主入口或不需要上楼时可以完全不写 `staircase`。写 `route` 时可把楼梯名作为目标，例如 `route procession from entrance to chapel gallery belltower gallery_stair`；寻路器会验证能否沿室内地面找到最低踏步的接近面，并沿朝上的直跑楼梯走到顶层平台。踏步方块的朝向元数据、碰撞与净空规则见[规范第 6.3、8、11 节](docs/DSL_V1_SPEC.md)。

### 共享墙拱门与入口可达性

在顶层（模块花括号之外）声明共享墙开口和想验证的路线：

```text
opening gallery_chapel from gallery to chapel center 30 width 5 height 6 arch trim trim
opening gallery_tower from gallery to belltower center 39 width 3 height 6 arch trim trim
route procession from entrance to chapel gallery belltower gallery_stair
```

`from`/`to` 的模块必须网格外边界直接贴合且切向有重叠；`center` 是沿切向的世界坐标，`width` 为 3–9 的奇数，`arch` 顶部逐层收成尖拱，`trim` 只框合并墙层的最外两侧。编译器先完成所有模块、门窗、装饰和家具，再清空门洞；它不会自动绕开已有窗或柱，所以应把洞选在实墙段。`route` 的目标可以是模块的室内净空盒（不是任意占地格），也可以是 `staircase` 的顶层落脚面；任一目标不可达都会以 `DSL044` 拒绝编译。完整语义、限制与报告示例见 [规范第 8 节](docs/DSL_V1_SPEC.md)。

### 实验性本地模型生成

```powershell
& '.\tools\.venv\Scripts\python.exe' tools\dsl_generate.py `
  --brief '设计赤枫礼拜堂：单厅小教堂，约28宽34深，暖砂岩墙与深色橡木人字顶，金色点缀，南侧拱门，北东西拱窗，室内长椅与吊灯' `
  --out runtime\taste-check\generation_demo.json `
  --script-out runtime\taste-check\generation_demo.mcdsl
```

生成器把编译诊断与客观几何/柱体避让建议回喂给本地模型，最多尝试指定次数；结果区分 `compiled`、`compiled_with_notes` 与诚实降级 `fallback`。它是实验能力，不代表稳定的真实生成通过率。

### 写入全新的 Minecraft 存档

```powershell
& '.\tools\.venv\Scripts\python.exe' tools\dsl_compile.py examples\dsl\oak_chapel.mcdsl `
  --world '<存档根目录>\DSL-白橡小礼堂-精装' `
  --world-name 'DSL-白橡小礼堂-精装'
```

`--world` 必须指向一个**不存在的新目录**；已存在目录默认拒绝写入。`--overwrite-world` 是显式危险选项，可能覆盖旧存档，使用前请备份。当前只写入原版 1.12.2 材料，无需安装额外加载器或扩展。写入真实游戏目录前建议先用临时目录验证。

### 确定性审美诊断（未校准）

```powershell
& '.\tools\.venv\Scripts\python.exe' tools\taste_score.py examples\dsl\oak_chapel.mcdsl
```

`taste_score.py` 只读取蓝图与编译报告，测量比例、节奏、尺度、装饰、色彩、统一、场地、室内八个维度，输出风格标签与可执行提示。它**不提供总分，不用于给候选排序**，也不是经过用户偏好校准的审美结论。

## 项目结构

```text
AI-Builder/
├─ tools/                    # 编译器、DSL 生成器、预览渲染、写盘器、审美诊断、网页后端与测试
│  ├─ blueprint_dsl.py       # 约束式蓝图编译器核心
│  ├─ dsl_navigation.py      # 共享墙开口几何、楼梯/入口/上层平台净空复核与四向体素 BFS 可达性
│  ├─ dsl_compile.py         # DSL 编译/预览/报告/写盘 CLI
│  ├─ dsl_generate.py        # 本地模型生成与有限修复实验
│  ├─ render_preview.py      # 等轴预览与展板
│  ├─ render_view_board.py   # 四向等轴对照板
│  ├─ world_writer.py        # Anvil 区域/光照/level.dat 写入
│  ├─ taste_score.py         # 未校准的确定性审美诊断
│  ├─ web_app.py             # 本地网页后端
│  └─ test_*.py              # 13 个测试模块
├─ web/                      # 亮/暗主题前端
├─ examples/dsl/             # 白橡小礼堂、星港双塔图书馆、赤枫礼拜堂·暮钟版
├─ docs/                     # DSL 规范、迭代计划、审美规划与截图
├─ runtime/taste-check/      # 文档引用的真实生成对照图与报告（其余 runtime 产物不入库）
├─ start-*.ps1 / stop-*.ps1  # 本地模型、视觉服务与网页服务控制脚本
├─ CHANGELOG.md              # 完整开发日志、历史实测与验证记录
└─ LICENSE                   # MIT
```

`.gitignore` 排除了 `models/`、`builds/`、`tools/.venv/`、`tools/mcdata/node_modules/`、缓存与 `runtime/` 中除文档证据外的全部本地产物。

## 测试

测试只使用 Python 标准库 `unittest`，不调用真实模型、不写真实游戏存档：

```powershell
$env:PYTHONPATH = (Resolve-Path '.\tools').Path
& '.\tools\.venv\Scripts\python.exe' -X utf8 -m unittest discover -s tools -p 'test_*.py'
```

当前快照在 Python 3.12.14 下 **13 个测试模块、248 项全部通过**，覆盖 DSL 语法与诊断、装饰几何、柱体留缝与重排建议、室内直跑楼梯与上层可达性、共享墙开口与可达性、模型生成反馈闭环、多视角渲染、需求修订、存档库、审美诊断与验证、纯原版材料目录、Anvil 多区域写入和天光/方块光回归。

## 已知边界

- 这是**受约束的建筑生成器**，不是任意建筑设计器。外观、室内和地下墓室来自参数化模板与确定性积木规则，不是逐件定制的家具模型。
- 网页工坊默认仍走原有模板化施工路径；Blueprint DSL 的本地模型自动生成目前是独立命令行实验，尚未接入网页自动出图。塔楼内部除可选直跑楼梯外，普通家具陈设尚未实现。
- DSL v1 目前不包含 `room`、`corridor`、`crypt`、`courtyard`、旋转楼梯或自由楼梯间等更细粒度的室内/地下积木，也没有循环、变量、条件、通用旋转/镜像或全建筑所有房间/楼层的通用连通性验收。`staircase` 只支持直线向上的单跑楼梯：无转弯、无下行、无楼梯井镂空或自动生成护栏，踏步为带真实朝向元数据的原版楼梯方块，平台与支撑为完整方块。`route` 只从首个外部正门检查到显式列出的模块室内净空盒或楼梯顶层脚位；BFS 以确定性的单列玩家脚位检查脚头净空，允许同层四向移动、上跳 1 格或下落 1–3 格，把所有非空气方块（包括楼梯、家具、玻璃、树叶、楼板和支撑）按完整碰撞体处理，不读取楼梯形状或朝向来限制通行，也不模拟特殊方块碰撞、实体宽度扫掠、运动弧线或怪物；结果不等同于实机行走验收。
- 本地模型生成是有限次尝试的实验闭环，存在失败降级，不能据此推断稳定通过率或审美能力。
- 审美诊断是未校准的启发式尺子，风格分桶只分组不排序，不应当作质量裁决。
- 当前真实游戏内实拍与实机验收只覆盖经典精装范例与历史模板成品；较新的 DSL 预览、室内直跑楼梯、山墙浮雕、壁柱与模型生成样本主要完成了编译、出图与自动化测试，不应视为全部经过游戏内或独立视觉模型验收。
- 当前公开版只支持 Minecraft Java 1.12.2 原版材料与对应的 Anvil 存档格式；星港双塔图书馆已改为纯原版材料并完成编译、出图与自动化回归，未把这一版重新写入游戏验收。其他游戏版本/加载器属于后续独立适配目标，不在当前公开版能力内。
- 启动脚本以 Windows PowerShell 与 NVIDIA CUDA 为默认目标；其他平台/显卡需要自行适配。仓库不附带模型权重、`llama.cpp`、Minecraft 本体或运行时二进制，其许可证由各自作者决定。

## 文档

- [Blueprint DSL v1 规范](docs/DSL_V1_SPEC.md)：语法、几何规则、错误码、报告字段与验证记录
- [迭代计划单](docs/ITERATION_PLAN.md)：已完成迭代、技术债、发布与后续路线
- [审美规划稿](docs/TASTE_PLAN.md)：确定性诊断与校准边界
- [Blueprint DSL 规划稿](docs/BLUEPRINT_DSL_PLAN.md)：设计动机与演进
- [完整开发日志与实测记录](CHANGELOG.md)：逐轮功能、历史截图、生成样本与回归数据

## 许可证

本项目采用 [MIT License](LICENSE)，Copyright (c) 2026 Badqf。你可以自由使用、修改、分发与再许可，但须保留版权声明与许可声明。第三方模型、运行时与 Minecraft 不包含在本仓库中，不适用本项目的 MIT 许可。

## 反馈

欢迎通过 GitHub Issues 报告可复现的问题、提交预览对照或提出改进建议。提交大型改动前建议先开 issue 说明目标与设计边界。
