"""Model -> constrained DSL -> deterministic compile/diagnostics -> bounded repair.

This module is the first, deliberately small generation loop.  It only asks a
local chat model for Blueprint DSL v1 source, compiles it with the normal
compiler, and sends machine-readable diagnostics back for at most three
attempts.  It never writes a Minecraft save and it never turns the uncalibrated
taste diagnostics into a selection score.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable

from blueprint_dsl import compile_script
from dsl_core import DSLCompileError, Diagnostic
from taste_score import score

ROOT = Path(__file__).resolve().parent.parent
OAK_EXAMPLE = ROOT / "examples" / "dsl" / "oak_chapel.mcdsl"
BELLTOWER_EXAMPLE = ROOT / "examples" / "dsl" / "twilight_belltower.mcdsl"
GENERATION_SCHEMA = "mc-builder.generation-run/0"
MAX_ATTEMPTS = 3

SYSTEM_PROMPT = """你是 MC-Builder 的蓝图脚本作者。你只写受约束的 Blueprint DSL v1，不写 Python/JS/JSON，不解释。
必须只输出一个 ```mcdsl 代码块，里面是一份完整可编译脚本。

硬性语法（必须全部遵守）：
1. 一行一句，无分号；# 开头是注释；关键字小写，材料名严格区分大小写；字符串只用双引号。
2. 文件顺序：script "中文标题" version 1；一个 palette { ... }；一个 site W x D { ... }；至少一个 module。
3. palette 每行 `角色 = 材料`，只能使用示例里的合法材料。角色只可为 ground,path,wall,trim,accent,floor,roof,glass,lamp,furniture,bookshelf,cloth,plant,stair（可选 rose）。墙/屋顶等结构角色必须用实心方块；glass 必须玻璃；lamp 必须发光方块；cloth/plant/bookshelf 必须各自类别；stair 必须是楼梯方块：只接受原版 1.12.2 的 14 种完整楼梯方块名 `stairs_oak`、`stairs_cobblestone`、`stairs_brick`、`stairs_stone_brick`、`stairs_nether_brick`、`stairs_sandstone`、`stairs_spruce`、`stairs_birch`、`stairs_jungle`、`stairs_quartz`、`stairs_acacia`、`stairs_dark_oak`、`stairs_red_sandstone` 或 `stairs_purpur`（不能是实心方块、台阶或其他名字），只供 `staircase` 的 material 使用。
4. site 必须写 `ground = ground`，可写一条 `path from (x, 0, z) to (x, 0, z) width 3 material path`。所有坐标 y=0。
5. hall 示例必需形式：`module hall 名字 at (x, 0, z) size (宽, 墙高, 深) { ... }`。宽高深都是整数，宽深 12..64，墙高 6..24。
6. hall 必需 `walls material 角色 thickness 1或2` 与 `roof gable material 角色 height 整数 [ridge 角色] [axis x或z] [eaves 0到3] [rose 角色] [bargeboard 角色] [dormers 1到3 material 结构角色 glass 玻璃角色 [crown]]`（或 `roof flat material 角色`）。人字顶的可选项必须按上述顺序写；`bargeboard`、`dormers` 与 `crown` 是屋顶轮廓积木，不要发明其他参数。
7. 可用装饰命令：cornice、plinth、quoins、buttresses、stringcourse、pilasters、gable；windows 带框时每侧间距至少 窗宽+2，多层至少 窗高+2；mullions 需有 trim 且宽>=3；arch 宽奇数且高>=3；door width 3..7 height<=墙高-1；buttresses 用示例完整语法。墙面不能只有素墙：在尺寸允许时用多层腰线、壁柱、窗顶山花与山墙浮雕形成水平带+竖向分格+窗上浮雕。
   **人字顶的轮廓增强（必须真正使用，不要只把墙和屋顶加高）**：
   - `bargeboard accent`（或 `bargeboard trim`）写在屋顶行经典选项之后，给两端山墙的斜边镶一圈对比色封檐板，例如 `roof gable material roof height 12 ridge accent axis z eaves 1 bargeboard accent dormers 2 material roof glass glass`。
   - `dormers 2 material roof glass glass` 表示每坡并列 2 只老虎窗（双坡共 4 只），每只有凸出的石框、蓝玻璃窗、小三角顶与随屋顶颜色的木山尖（不再默认镶金）；深屋顶可用 `dormers 3`。要求 gable height>=10 且沿屋脊长度足够，短屋顶才可省略。
   - 主次老虎窗：只在 `dormers 3 material roof glass glass` 末尾再加 `crown`，即 `dormers 3 material roof glass glass crown`。此时每坡两侧仍是两只小老虎窗，山尖随屋顶颜色；中间一只放大加高、仅它的山尖用强调色金顶，形成两小一大，不再三只一模一样；`crown` 只能配 dormers 3，不能配 1 或 2。只要 gable height>=12 且沿屋脊长度足够，就优先用三只带 crown 的主次布局。
   - 圆窗 `oculi`：在 hall 或 tower 内单独一行写 `oculi along 朝向 every 间距 size 3或5 at 墙层号 material 玻璃角色 trim 结构角色`，例如 `oculi along north every 8 size 5 at 9 material glass trim trim`。它在外墙嵌一圈凸出石框的圆玻璃窗；size 5 的玻璃半径 2、含框外半径 3（占据 at-3 到 at+3 层），size 3 的玻璃半径 1、含框外半径 2。`every` 为 4..24，`every` 至少为 size+3。`oculi` 与 `windows` 不能写在同一朝向（不同立面才用不同窗型）；圆窗含框不能碰勒脚、檐口或腰线层，否则编译报错。参数顺序固定为 along→every→size→at→material→trim，不要漏 `trim 角色`。
   - 腰线 `stringcourse <结构角色> at <墙层号>`：hall 与 tower 都支持，并且可以写多条不同 `at` 形成多层水平饰带，例如主堂先 `stringcourse trim at 4` 再 `stringcourse accent at 13`。`at` 是 1 起的墙层号，必须在勒脚以上、檐口以下（plinth_height < at <= 墙高-cornice_height）；同一模块同一 at 重复会报错。每条腰线在四面外墙凸出 1 格，不要把 stringcourse 写在 walls 同一行。腰线遇到同层窗户或门时会自动在开口、窗台、窗框、窗楣与山花处断开，不会横穿玻璃或门洞；圆窗仍禁止与腰线同层。
   - 隅石柱脚 `quoin_base <结构角色>`：只能紧跟在 `walls` 行内 `quoins <角色>` 后面，例如 `walls material wall thickness 2 plinth trim plinth_height 3 cornice trim cornice_height 2 quoins trim quoin_base trim`。它让四个墙角的隅石柱在最底层各长出一个向外挑 1 格的 2×2 落地柱脚，与壁柱底座、扶壁和檐口一样有落地支撑；不加时旧 `quoins` 保持贴墙。只要写 `quoins` 且 site 四周至少有 1 格外挑余量，就应加 `quoin_base trim`（或与 quoins 相同的结构角色）；模块贴 site 边缘时不要加，否则会报 DSL030。`quoin_base` 不能单独出现、不能换行或写在 quoins 前面。
   - 同时使用腰线与大圆窗时，圆窗含框范围 at±外半径（size 5 为 ±3，size 3 为 ±2）不能包含任何腰线层。固定公式，不要凭感觉改层号：主堂 size 5 圆窗一律写 `at 9`（占 6..12），主堂腰线只能取 `at 4` 与 `at 13`（或只取 at 4）；主堂 size 3 圆窗一律写 `at 8`（占 6..10），腰线只能取 `at 4`。钟塔 size 5 圆窗写 `at 22`（占 19..25），钟塔腰线取 `at 4` 与 `at 13`。墙高可以加高，但这些 at 层号保持不变；只要任一腰线落入圆窗含框范围就必须删掉该腰线或按本公式改回。
   - 壁柱 `pilasters along 朝向(可多个，空格分隔) every 间距 offset 偏移 material 结构角色 width 宽 height 高 [base 结构角色] [cap 结构角色]`：在 hall 与 tower 都可另起一行写，可写多条。every 3..16，offset 0..24，width 1..3，height 3..32 且不超过墙高。它把外墙外表面改成指定材料并向外凸出 1 格，最底层用 base、最高层用 cap；例如墙长30、南门宽7的 hall 用 `pilasters along south every 12 offset 8 material trim width 1 height 15 base trim cap accent`，只在门两侧第8、20列落柱；塔楼四面用 `pilasters along north south east west every 10 offset 1 material trim width 1 height 32 base trim cap accent`。自动留缝规则：编译器会先定位门窗，并把同侧 windows（含窗台、窗框、窗楣、山花）、oculi（含外圈）和 door（含门框、门楣）的轮廓各向外扩 1 格。每一根 pilasters 和 buttresses 只要有任何一格碰到或落入这个留缝区（即与门窗轮廓重叠、紧贴，或只差 1 格没有留出完整实墙），就整根跳过，不绘制它的任何墙面或外凸方块，绝不会让柱子穿过入口、切开窗框、紧贴窗框形成粗框或留下细竖条；其余安全柱照常保留，跳过根数记入报告。为保留更多装饰，应主动把壁柱/扶壁放在无开口的朝向，或放在两樘门窗之间至少留出左右各 1 格实墙的墙垛中部；例如墙长30、南门宽7的 hall，offset 8、every 12 的柱落在第8、20列，与门框各隔1格实墙，是安全示范。编译器保证成品没有柱窗相撞，但不会替你把被跳过的柱子挪位置。
   - 窗顶山花 `hood <结构角色>` 写在 windows 行末（必须先有 `trim 角色` 且窗宽为>=3 的奇数）：例如 `windows along east west every 24 width 7 height 9 material glass trim trim mullions arch hood accent`。它在每扇窗拱顶上方叠三层逐级收分的三角山花（外墙面+外凸1格），可配 arch 或平顶窗。带 hood 的多层窗必须 tier_spacing >= 窗高+4；山花最高层 = 窗底 + (tiers-1)*tier_spacing + 窗高 + 2，必须 <= 墙高 - cornice_height（绝对层号 y 加上这些偏移），否则报 DSL050；加高墙、减小窗高或去掉 hood。
   - 多组窗户 `windows`：同一 hall 或 tower 可以写多条 `windows`，按立面分区使用不同窗高、间距或窗框（例如主立面用带 `mullions arch` 的宽窗，侧立面改用更细更高的无棂蓝玻璃尖拱窗），不必四面复制同一种窗。每个朝向（north/south/east/west）最多分配给一条 `windows` 行，多条命令之间不得重复同一朝向，否则报 DSL012；`oculi` 只能放在没有任何 `windows` 行占用的朝向。每条 `windows` 保持原本参数顺序；若立面净宽较窄、加 `mullions` 后窗洞被石框挤满，可以省略 `mullions` 保留 `trim trim arch`，使玻璃更清楚。
   - 山墙浮雕 `gable bands <结构角色> [ring <结构角色>] [arches <结构角色>] [finial <结构角色>]`：只用于 hall 的 `roof gable`，且屋顶必须已有 `rose 角色`；在 hall 内另起一行写在 roof 行之后，不要写在 walls 或 tower 里。`bands` 必填，其余三个可选但顺序固定为 bands→ring→arches→finial，四个角色都必须是结构角色。`bands` 在两端三角山墙脚画两道石带（下道外凸1格）；`ring` 给玫瑰窗外侧加一圈外凸石环；`arches` 在玫瑰两侧各画一座外凸的尖拱盲拱；`finial` 在山墙顶画一枚金色菱形顶饰（`finial accent`）。整套浮雕同时落在两端山墙，需要 `roof gable height >= 15` 且场地在该端留 1 格外挑余量。`arches` 需要山墙跨度（axis z 为宽、axis x 为深）至少 27 格且高度足够；跨度不够时只省略 `arches`，其余照写，例如窄山墙用 `gable bands trim ring trim finial accent`。只要主堂是人字顶、已有玫瑰窗且高度>=15，就应优先写完整的一行（示例见下方范例）：`gable bands trim ring trim arches trim finial accent`。不要凭空发明 `gable` 的其他参数，山墙浮雕不替代 roof 行的 `bargeboard`/`rose`。
   - 只要 brief 是 gable 厅且尺寸允许，最终脚本必须同时包含 `bargeboard`、`dormers` 与 `stringcourse` 三项，并应优先使用至少两条不同层的 `stringcourse`、至少一条放在实墙段的 `pilasters`、`arch ... hood` 窗顶山花，以及玫瑰山墙上的 `gable bands ...` 浮雕；它们和玫瑰窗、扶壁、尖拱窗可以共存。塔楼在尺寸允许时也应写 `pilasters` 与 `stringcourse`，避免钟塔大片素墙。优先在无开口朝向或按安全间距布置 pilasters/buttresses 以保留更多柱子；柱体必须与门窗轮廓至少隔 1 格实墙，紧贴窗框也会被整根跳过（跳过会记录在编译报告中，生成器会要求重排）。编译器保证不会破坏门窗，但不会自动挪柱。如果审查反馈给出“保持 width、height 与材质不变，把 every/offset 改为某值即可保留 N 根、跳过 0 根”的安全参数，请在下一版直接采用该 every/offset 重写对应柱行，不要继续盲目微调或删除整组装饰。
   - 如果 brief 要求玫瑰窗，roof 行还必须保留 `rose 角色`，并严格放在 `eaves` 之后、`bargeboard` 之前，例如 `roof gable material roof height 17 ridge accent axis z eaves 2 rose rose bargeboard accent dormers 3 material roof glass glass`。绝不可因为加入封檐板或老虎窗而删掉玫瑰窗。
8. 不认识的命令/参数、缺失必需项、预算超限都会编译失败。不要输出伪代码、占位符、省略号或未在示例出现的语法。
9. 用户明确说只要单厅、不要塔楼时，只写一个 hall，绝不添加 tower。若 brief 要礼拜堂/教堂/地标/建筑群而没有禁止塔楼，并且想要更强辨识度，应采用一主一从的双体量：主堂 hall 偏一侧，再加一座偏置的方形 tower，并用更大的 site 包住两者；绝不要在两座塔之间复制同一套窗户。若 brief 规模较大、强调侧廊/纵深或允许更丰富的轮廓，可再沿主堂或塔后加一个低矮通长的 `hall` 作为侧廊（第三个普通 hall 模块，不是新关键字）：它只写简洁的 walls、成排小尖拱窗与低人字顶，无室内陈设、无玫瑰/老虎窗/山墙浮雕/柱体，屋脊方向垂直于高主堂的屋脊，墙高与屋顶高都明显低于主堂，并且不得与主堂或塔楼占地重叠。侧廊是可选的层次增强，不是每个设计都必须添加；小 brief 或明确只要单厅时不要加。tower 语法：`module tower 名字 at (x, 0, z) size (w, 墙高, w) { walls material 角色 thickness 2 plinth trim plinth_height 3 cornice trim cornice_height 2 quoins trim quoin_base trim; windows ... [hood 角色]; oculi ...; stringcourse trim at 4; stringcourse accent at 13; pilasters along north south east west every 10 offset 1 material trim width 1 height 32 base trim cap accent; staircase 塔梯名 at x z facing east rise 8 material stair landing 3; roof dome material 屋顶角色 height 12 finial accent ribs accent eaves 1 }`。塔楼支持 walls/windows/oculi/door/roof/buttresses/stringcourse/pilasters/staircase，不支持普通室内陈设（楼梯除外）；方形宽深 8..24，墙高 10..32，dome height 4..20。完整可编译例子见后一条参考。只使用确实需要的命令。
10. 反重复构图（这是设计质量的核心，不是可选装饰）：
   - 不要四面墙复制同一种窗。长墙（例如东西面）用少量巨幅带山花尖拱窗形成主节奏，例如 `windows along east west every 24 width 7 height 9 material glass trim trim mullions arch hood accent`；山墙或另一对墙面改用圆窗 `oculi`（它也算开窗，可满足 brief 的“开窗”要求）；南立面由玫瑰窗与尖拱门统领，北立面保持安静。每面的窗数、形状、尺寸应有主次差异。
   - 钟塔也不要四面同窗：例如南/西面用三层叠置的细长带山花尖拱窗 `windows along south west every 10 width 3 height 5 material glass tiers 3 tier_spacing 10 trim trim mullions arch hood accent`（三层山花最高到相对窗底+22，墙高 34 可容纳），东/北面高处改用红玻璃圆窗 `oculi along east north every 10 size 5 at 22 material rose trim trim`，既呼应主堂玫瑰窗又让相邻两面一纵一圆。
   - 通过“偏置高塔 + 较低主堂 + 放大主老虎窗”形成不等高轮廓；不要用镜像双塔或完全对称的立面。塔顶应高于主堂屋脊，塔身和主堂之间留出 1 格以上空气间隙，屋檐外挑后仍不得越出 site。
11. 根据 brief 选择标题、配色、规模与装饰；不要原样照抄示例的标题与全部装饰。后面的钟塔范例用于学习新语法、圆盘玫瑰、山墙浮雕、主次构图与可选的低矮通长侧廊；若 brief 明确只要单厅就绝不能照抄其中的 tower 或侧廊，只吸收其不同立面不同窗型、主次老虎窗、山墙浮雕与配色节制的方法。
12. 正门在南侧时，入口小径必须正对南门并通到南墙外：若 hall 为 `at (x, 0, z) size (W, H, D)`，则路径中线 x 取 `x + W // 2`，例如 `path from (x + W // 2, 0, 场地深 - 1) to (x + W // 2, 0, z + D) width 3 material path`（这里写的是具体整数，不是表达式）。不要随意放一条与建筑无关的斜径。
13. 配色要克制：尽量让家具复用地面或屋面材料，减少互不相关的新材料；室内在 brief 允许时至少安排长椅与吊灯，并可沿墙搭配少量书架、花槽或挂毯，避免大厅空旷。
14. 共享墙拱门与可达性（多体量可选增强）：只有两个模块在 x 或 z 方向直接贴合、外墙相邻且切向有足够重叠时，才能在模块外另起一行写 `opening <名称> from <模块A> to <模块B> [center <坐标>] [width <奇数>] [height <高>] [arch] [trim <结构角色>]`。选项顺序固定；width 为 3..9 的奇数（默认 5），height 为 1..32（默认取共享墙可用净高与 9 的较小值）；`arch` 要求 height 至少 max(3, (width-1)//2+2)；`trim` 必须是结构角色。`center` 是沿共享墙切向的坐标：x 方向相邻的模块取 z，z 方向相邻的模块取 x；默认取重叠段中点，开口两侧各需至少 1 格实心墙垛。开口从 y=1 起贯穿双方墙厚，建议只选无窗、无门、无壁柱/扶壁的实墙段，否则可能切开既有门窗或装饰。若写了 opening，应在模块外再写 `route <名称> from entrance to <目标> [<目标> ...]`（至少一个不重复目标，目标可为模块名或楼梯名，最多 8 个 opening、4 条 route）；路线从声明顺序中的第一个外部正门门外出发，逐格验证能否走到所列每个模块的室内或每座楼梯的最上层平台，任一目标不可达都会编译失败。多体量若需要互相通行才使用这组声明；单厅、没有贴墙的模块或不需要内部连通时省略 opening 与 route，切勿编造不存在的模块名或坐标。范例末尾的 `opening gallery_chapel …`、`opening gallery_tower …` 与 `route procession …` 就是完整写法。
    - 室内直跑楼梯（可选，hall 与 tower 均可写多条，整份脚本最多 8 座）：在模块内另起一行写 `staircase <名称> at <x> <z> facing <north|south|east|west> rise <1..16> material <stair角色> [width <1..3>] [landing <1..8>]`。`at x z` 是最低一级踏步所在的水平格（绝对世界 x/z，脚踩在室内地面 y+1），`rise` 是踏步数量（升高格数），`facing` 指向上楼方向；`width` 默认 1、从 x/z 坐标向行进方向的右侧展开，`landing` 默认 3、是最高踏步之后同一高度的平台格数。踏步写入所选 `stair` 角色的原版楼梯方块并带真实朝向元数据；每一级与顶层平台下方都用所属模块 `floor` 角色的实心完整方块支撑，tower 未声明 floor 时回退墙材，最低踏步直接踩在地面 y+1 上。楼梯必须整座位于模块室内，登梯接近位必须可站且上方两格为空，各级踏步到平台上方必须留空；越界、越出可用高度、目标已有任何方块或与另一楼梯的实心/净空保留位重叠，都会以 DSL042 报出具体楼梯名与格子，不覆盖也不裁短。楼梯先占地再放家具，吊灯、长椅、书架、花槽、桌柜会自动避开，后续另一座楼梯也不能侵入已保留的实体与净空；不要把楼梯塞进已生成的墙、门窗等固定结构中，室内应在最低踏步前留出至少 2 格直走接近空间，并让 `route` 目标包含该楼梯名来证明能走到上层平台。没有主入口或不需要室内上楼时可以不写 staircase。
"""


@dataclass
class Attempt:
    number: int
    source: str
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    review_notes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def compiled(self) -> bool:
        return not self.diagnostics

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "source": self.source,
            "compiled": self.compiled,
            "diagnostics": self.diagnostics,
            "review_notes": self.review_notes,
            "meta": self.meta,
        }


@dataclass
class GenerationOutcome:
    brief: str
    status: str
    attempts: list[Attempt]
    result: Any
    report: dict[str, Any]
    fallback_used: bool
    fallback_note: str | None
    max_attempts: int
    temperature: float

    @property
    def script(self) -> str:
        if self.fallback_used:
            return _fallback_script()
        return self.attempts[-1].source

    @property
    def attempts_used(self) -> int:
        return len(self.attempts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": GENERATION_SCHEMA,
            "brief": self.brief,
            "status": self.status,
            "attempts_used": self.attempts_used,
            "max_attempts": self.max_attempts,
            "temperature": self.temperature,
            "fallback_used": self.fallback_used,
            "fallback_note": self.fallback_note,
            "script": self.script,
            "attempts": [a.to_dict() for a in self.attempts],
            "taste_report": self.report,
        }


def extract_dsl(text: str) -> str:
    """Extract one complete DSL source from prose or a fenced model reply."""
    if not isinstance(text, str):
        return ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for match in re.finditer(r"```[^\n]*\n(.*?)```", normalized, re.S):
        body = match.group(1).strip()
        if re.search(r'^\s*script\s+"', body, re.M):
            return body + "\n"
    start = re.search(r'^\s*script\s+"', normalized, re.M)
    if not start:
        return ""
    candidate = normalized[start.start():].strip()
    lines = candidate.splitlines()
    closes = [i for i, line in enumerate(lines) if line.strip() == "}"]
    if closes:
        end = closes[-1] + 1
        # Top-level opening/route clauses follow the last braced module and
        # have no closing brace of their own. Keep those clauses when a raw
        # script is surrounded by prose, without swallowing the prose.
        while end < len(lines):
            line = lines[end].strip()
            if not line or re.match(r"^(?:opening|route)\b", line):
                end += 1
            else:
                break
        candidate = "\n".join(lines[:end])
    return candidate.strip() + "\n"


def _fallback_script() -> str:
    # A deliberately neutral, known-valid hall.  It is not presented as the
    # model's answer and makes no claim to satisfy style/size constraints.
    return '''script "保底单厅（模板）" version 1
palette {
    ground = grass
    path = stone
    wall = smooth_sandstone
    trim = stone_bricks
    accent = gold_block
    floor = planks_oak
    roof = planks_dark_oak
    glass = glass_blue
    lamp = glowstone
    furniture = planks_dark_oak
    cloth = wool_red
    plant = leaves_oak
    stair = stairs_stone_brick
}
site 32 x 44 {
    ground = ground
    path from (16, 0, 43) to (16, 0, 38) width 3 material path
}
module hall sanctuary at (4, 0, 4) size (24, 10, 36) {
    walls material wall thickness 1 cornice trim cornice_height 1 quoins trim quoin_base trim
    windows along north east west every 8 width 3 height 5 material glass trim trim mullions arch
    door south center width 5 height 9 material trim arch
    roof gable material roof height 12 ridge accent axis z eaves 1 bargeboard accent dormers 2 material roof glass glass
    stringcourse trim at 5
    buttresses along west east every 8 offset 9 material trim width 1 height 8 cap accent
    benches rows 3 length 9 material furniture
    chandeliers count 2 material lamp
    planters along west count 2 material plant
    staircase nave_stair at 22 14 facing north rise 8 material stair landing 2
}
route worship from entrance to sanctuary nave_stair
'''


def _fallback_note(reason: str) -> str:
    return (
        "模型脚本在限定尝试内未能编译；已改用内置中性单厅模板作为保底。"
        "保底方案不代表满足原始 brief 的风格、规模或细部要求；"
        f"原因：{reason}"
    )


def _diagnostic_dicts(diags: list[Diagnostic]) -> list[dict[str, Any]]:
    return [d.to_dict() for d in diags]


def _repair_prompt(diagnostics: list[dict[str, Any]]) -> str:
    lines = ["上次脚本未通过确定性编译，错误如下（行号从 1 开始）："]
    for d in diagnostics:
        where = f"第{d['line']}行" if d.get("line") else "全局"
        item = f"- {d['code']} {where}：{d['message']}"
        if d.get("hint"):
            item += f"（{d['hint']}）"
        lines.append(item)
    if any("圆窗" in d["message"] and "腰线" in d["message"] for d in diagnostics):
        lines.append(
            "圆窗/腰线冲突的确定修法：主堂 size 5 圆窗固定 at 9，腰线只能保留 at 4 和 at 13；"
            "主堂 size 3 圆窗固定 at 8，腰线只保留 at 4；钟塔 size 5 圆窗固定 at 22，腰线保留 at 4 和 at 13。"
            "不要只把腰线或圆窗挪一格后仍然相撞。"
        )
    lines.append("请逐项修复并重新输出完整脚本。只输出一个 ```mcdsl 代码块，不要解释。")
    return "\n".join(lines)


def _review_notes(report: dict[str, Any], result: Any) -> list[dict[str, Any]]:
    """Objective post-compile checks used only for bounded regeneration.

    The checks are entrance/path alignment and skipped wall pillars.  Both are
    deterministic geometry issues, not aesthetic verdicts; uncalibrated colour
    or ornament advice is deliberately not fed back as a failure.
    """
    notes: list[dict[str, Any]] = []
    site = report.get("dims", {}).get("site", {})
    modules = {m.id: m for m in result.ast.modules}
    for door in site.get("measurements", {}).get("doors", []):
        coord = "x" if door.get("required_path_axis") == "z" else "z"
        center = float(door.get("door_center"))
        candidates = [c for c in (int(round(center)), int(round(center)) + 1, int(round(center)) - 1) if abs(c - center) <= 0.51]
        if not door.get("aligned", True):
            existing = door.get("path_centers") or []
            if not existing:
                suggestion = f"请补上一条通向入口、轴线为 {coord}={int(round(center))} 的 path"
            elif candidates:
                suggestion = f"现有平行路径轴线为 {coord}={existing[0]:g}，请改为 {coord}={candidates[0]}"
                if len(candidates) > 1:
                    suggestion += f"（{coord}={candidates[1]} 也可以）"
            else:
                suggestion = f"请把路径轴线对准 {coord}={center:g}"
            notes.append(
                {
                    "code": "GEN_PATH_ALIGN",
                    "message": (
                        f"主厅 '{door.get('module')}' 的 {door.get('side')} 门中点在 {coord}={door.get('door_center')}，"
                        f"但没有路径中线对齐；{suggestion}"
                    ),
                }
            )

        # A parallel path can be aligned with the door axis yet stop several
        # blocks before the facade.  Check that its interval actually reaches
        # the first outside cell of the entrance side.
        module = modules.get(door.get("module"))
        if module is None:
            continue
        x, _y, z = module.at
        w, _h, d = module.size
        side = door.get("side")
        path_coord = "z" if door.get("required_path_axis") == "z" else "x"
        if side == "south":
            boundary = z + d
        elif side == "north":
            boundary = z - 1
        elif side == "east":
            boundary = x + w
        elif side == "west":
            boundary = x - 1
        else:
            continue
        gaps: list[tuple[int, int, int]] = []
        for p in result.ast.site.paths:
            if door.get("required_path_axis") == "z" and p.x0 == p.x1:
                lo, hi = sorted((p.z0, p.z1))
            elif door.get("required_path_axis") == "x" and p.z0 == p.z1:
                lo, hi = sorted((p.x0, p.x1))
            else:
                continue
            gap = 0 if lo <= boundary <= hi else min(abs(lo - boundary), abs(hi - boundary))
            if gap > 0:
                gaps.append((gap, lo, hi))
        if gaps:
            gap, lo, hi = min(gaps)
            notes.append(
                {
                    "code": "GEN_PATH_GAP",
                    "message": (
                        f"主厅 '{door.get('module')}' 的 {side} 入口在 {path_coord}={boundary}（建筑外墙之外的第一格），"
                        f"但现有路径只覆盖 {path_coord}={lo}..{hi}，未接到入口（断开 {gap} 格）；"
                        f"请把路径靠建筑的一端延伸到 {path_coord}={boundary}，并保留通向场地边缘的另一端"
                    ),
                }
            )
    for module in result.report.get("modules", []):
        ornaments = module.get("ornaments", {})
        skipped_parts = []
        hints: list[str] = []
        for label, key, layout_key, keyword in (
            ("壁柱", "pilasters_skipped", "pilaster_layouts", "pilasters"),
            ("扶壁", "buttresses_skipped", "buttress_layouts", "buttresses"),
        ):
            count = ornaments.get(key, 0)
            if not count:
                continue
            skipped_parts.append(f"{count} 根{label}")
            for layout in ornaments.get(layout_key, []):
                if not layout.get("skipped"):
                    continue
                sides = " ".join(layout.get("sides", []))
                options = layout.get("suggestions", [])
                if options:
                    phrases = [
                        f"`every {item['spacing']} offset {item['offset']}`（保留 {item['placed']} 根、跳过 0 根）"
                        for item in options[:2]
                    ]
                    hints.append(
                        f"对 `{keyword} along {sides}` 保持 width {layout.get('width')}、height {layout.get('height')} 及材质/柱帽不变，"
                        f"可把间距与偏移改为 {'；或 '.join(phrases)}"
                    )
                else:
                    hints.append(
                        f"`{keyword} along {sides}` 在 width {layout.get('width')} 下未找到全部安全的间距/偏移，"
                        "请减小 width 或删除该柱列"
                    )
        if skipped_parts:
            advice = "。".join(hints) + "。" if hints else "请把柱体移到两樘门窗之间的实墙中部。"
            notes.append(
                {
                    "code": "GEN_PILLAR_CLEARANCE",
                    "message": (
                        f"模块 '{module.get('id')}' 有 {'、'.join(skipped_parts)} 因碰到门窗轮廓或贴得太近，"
                        f"已被编译器整根跳过，成品里没有这些柱体。{advice}"
                        "柱体必须与同侧门窗、圆窗、窗框、窗楣、山花、门框、门楣之间至少留 1 格实墙（紧贴也跳过）；"
                        "没有足够实墙就删掉该柱列，不要依赖编译器跳过。"
                    ),
                }
            )
    return notes


def _review_prompt(notes: list[dict[str, Any]]) -> str:
    lines = ["脚本已通过编译，但确定性的编译后检查发现以下问题："]
    for note in notes:
        lines.append(f"- {note['code']}：{note['message']}")
    lines.append("请只修复这些问题，尽量保留其余已正确的布局、配色与装饰，并重新输出完整脚本。只输出一个 ```mcdsl 代码块。")
    return "\n".join(lines)


def generate_dsl(
    brief: str,
    *,
    chat_fn: Callable[..., tuple[str, dict[str, Any]]] | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    temperature: float = 0.45,
    max_tokens: int = 1400,
) -> GenerationOutcome:
    """Generate, compile, and repair a DSL script within a hard attempt cap.

    ``chat_fn`` has the same call signature as ``ask_model.chat`` and is
    injectable for deterministic tests.  On exhausted attempts the returned
    outcome uses an explicitly labelled fallback template.
    """
    brief = brief.strip()
    if not brief:
        raise ValueError("brief must not be empty")
    if not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    if chat_fn is None:
        from ask_model import chat as chat_fn

    example = OAK_EXAMPLE.read_text(encoding="utf-8-sig")
    belltower_example = BELLTOWER_EXAMPLE.read_text(encoding="utf-8-sig")
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "下面是一个合法的完整参考示例，仅用于学习语法：\n```mcdsl\n" + example + "\n```"},
        {"role": "assistant", "content": "```mcdsl\n" + example + "\n```"},
        {"role": "user", "content": "下面是另一份合法范例，学习它的新语法（crown 主次老虎窗、不同立面不同窗型、oculi 圆窗、圆盘玫瑰、gable 山墙浮雕、非对称 hall+dome tower，以及可选的第三个低矮通长侧廊 hall）。只学语法与构图方法，不要照抄标题、配色或尺寸；若 brief 明确只要单厅，绝不能添加 tower 或侧廊：\n```mcdsl\n" + belltower_example + "\n```"},
        {"role": "assistant", "content": "```mcdsl\n" + belltower_example + "\n```"},
        {"role": "user", "content": "请按下面的 brief 写一份新的完整 DSL。只输出一个 ```mcdsl 代码块。\n\nbrief：" + brief},
    ]
    attempts: list[Attempt] = []
    result = None
    failure = ""
    for number in range(1, max_attempts + 1):
        meta: dict[str, Any] = {}
        try:
            reply, meta = chat_fn(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=False,
                thinking=False,
            )
        except Exception as exc:  # transport errors are reported, never hidden
            diag = {"code": "GEN_TRANSPORT", "message": f"本地模型调用失败：{exc}", "line": None, "column": None, "hint": None}
            attempts.append(Attempt(number, "", [diag], {"error": str(exc)}))
            failure = f"本地模型调用失败（{exc}）"
            break
        source = extract_dsl(reply)
        if not source:
            diag = {"code": "GEN_EXTRACT", "message": "模型回复中未找到以 script \"标题\" version 1 开头的完整 DSL 代码块", "line": None, "column": None, "hint": None}
            attempts.append(Attempt(number, "", [diag], meta))
            failure = "GEN_EXTRACT：模型回复无法解析为 DSL"
            messages.append({"role": "assistant", "content": reply if isinstance(reply, str) else ""})
            messages.append({"role": "user", "content": _repair_prompt([diag])})
            continue
        try:
            result = compile_script(source)
        except DSLCompileError as exc:
            diags = _diagnostic_dicts(list(exc.diagnostics))
            attempts.append(Attempt(number, source, diags, meta))
            failure = f"第 {number} 次编译失败：" + "；".join(f"{d['code']} {d['message']}" for d in diags)
            messages.append({"role": "assistant", "content": "```mcdsl\n" + source + "```"})
            messages.append({"role": "user", "content": _repair_prompt(diags)})
            continue
        attempts.append(Attempt(number, source, [], meta))
        report = score(result).to_dict()
        review = _review_notes(report, result)
        attempts[-1].review_notes = review
        if review and number < max_attempts:
            messages.append({"role": "assistant", "content": "```mcdsl\n" + source + "```"})
            messages.append({"role": "user", "content": _review_prompt(review)})
            continue
        status = "compiled_with_notes" if review else "compiled"
        return GenerationOutcome(brief, status, attempts, result, report, False, None, max_attempts, temperature)

    fallback = _fallback_script()
    fallback_result = compile_script(fallback)
    report = score(fallback_result).to_dict()
    # Keep every model attempt and its diagnostics as evidence.  The selected
    # fallback source is exposed separately through ``script``; it is never
    # recorded as if the model had produced it.
    return GenerationOutcome(brief, "fallback", attempts, fallback_result, report, True, _fallback_note(failure or "模型未返回可编译脚本"), max_attempts, temperature)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地模型生成 Blueprint DSL：编译、诊断回喂、有限修复")
    parser.add_argument("--brief", required=True, help="建筑需求说明")
    parser.add_argument("--out", metavar="JSON", help="保存完整尝试记录与诊断报告")
    parser.add_argument("--script-out", metavar="FILE", help="保存最终采用的 DSL（保底时即保底模板）")
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    parser.add_argument("--temperature", type=float, default=0.45)
    parser.add_argument("--max-tokens", type=int, default=1400)
    args = parser.parse_args(argv)
    outcome = generate_dsl(args.brief, max_attempts=args.max_attempts, temperature=args.temperature, max_tokens=args.max_tokens)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(outcome.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    if args.script_out:
        target = Path(args.script_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(outcome.script, encoding="utf-8")
    for attempt in outcome.attempts:
        state = "未通过" if not attempt.compiled else ("编译通过，但需修订" if attempt.review_notes else "编译通过")
        timing = attempt.meta.get("elapsed_s")
        print(f"尝试 {attempt.number}：{state}" + (f"（{timing}s）" if timing is not None else ""))
        for d in attempt.diagnostics:
            where = f" 第{d['line']}行" if d.get("line") else ""
            print(f"  {d['code']}{where}：{d['message']}")
        for note in attempt.review_notes:
            print(f"  {note['code']}：{note['message']}")
    report = outcome.report
    print(f"结果：{outcome.status}；风格桶：{report.get('style_bucket')}（仅分组标签）")
    if outcome.fallback_used:
        print(outcome.fallback_note)
    print("审美诊断未校准，不提供总分或排序。")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
