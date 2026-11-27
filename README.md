# 高速养护占道作业协同平台（101 题交付）

面向高速养护调度员、现场员、班组与复核员的占道作业申请、现场布控、人员进退场与恢复通车确认平台。
**所有道路、桩号、入口、规则与控制设备均为虚构模拟资料，不连接任何真实交通设施。**

技术栈：Vue 3 + Vite、FastAPI + SQLAlchemy、PostgreSQL 18；交付 Dockerfile / docker-compose。

---

## 1. 一键启动（Docker Compose）

```bash
cd /workspace/101-feature-2
docker compose up --build
```

启动后：

| 入口 | 地址 |
| --- | --- |
| 平台前端（Nginx） | http://localhost:8080 |
| 后端 API | http://localhost:8000/api/health |
| Swagger / OpenAPI | http://localhost:8000/docs |
| PostgreSQL | 127.0.0.1:5433（库/用户/密码 `highway101` / `ccdev` / `ccdev`） |

后端首次启动自动建表并写入虚构演示数据；调度员登录后可在右上角“重置演示数据”。

> 说明：本交付环境容器内没有 docker CLI，因此 Compose 镜像构建未在开发容器中实际执行；
> 已用 `python -c "yaml.safe_load(open('docker-compose.yml'))"` 校验编排文件语法，
> 应用本身均通过本机预装运行时 + 本机 PostgreSQL 真实验证（见第 6 节）。

---

## 2. 本地开发启动（不使用 Docker）

容器内已预装 Python 3.12.10、Node 22.14.0、PostgreSQL 18.1，且 PG 已在 `127.0.0.1:5432` 运行（管理员账号 `ccdev/ccdev`）。

```bash
# 1) 准备数据库（只需一次；ccdev 为超级用户）
PGPASSWORD=ccdev /opt/postgresql-18/bin/psql -h 127.0.0.1 -U ccdev -d ccdev \
  -c "CREATE DATABASE highway101;"   # 已存在则忽略报错

# 2) 后端
cd /workspace/101-feature-2/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/python -m app.seed --reset          # 建表 + 种子（含施工中的 C 任务）
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3) 前端（另开一个终端）
cd /workspace/101-feature-2/frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
/opt/node-22/bin/npm run dev
# 打开 http://127.0.0.1:5180 （/api 自动代理到 127.0.0.1:8000）
```

如当前用户对 `~/.npm` 无写权限（本评测容器即如此），追加 `--cache /tmp/npm-cache101`。

---

## 3. 测试账号（密码均为 `test1234`）

| 角色 | 账号 | 姓名 | 职责 |
| --- | --- | --- | --- |
| 调度员 | `dispatcher` | 周敏 | 批准/驳回申请、选择控制组织方式、临时撤销、重新核发、重置演示 |
| 现场员 | `field` | 石磊 | 接单布控，逐项确认警示/隔离/入口告知，操作布控模拟器 |
| 班组长（一班） | `crew` | 王强 | A/B 班组签到、人员清点、设备撤离、撤场登记 |
| 班组长（三班） | `crew3` | 陈丽 | C（第三车道）班组 |
| 复核员 | `reviewer` | 郑衡 | 通车前核查并签发（必须是另一个人，不能是批准调度员） |

登录页可点击账号卡片快速填充。

---

## 4. 题目业务规则与本平台设计

### 4.1 虚构路段与资料

- 道路 `G99-XN 云岭高速`，云州→北岭东行单向，全长 6000m，每条单向道路 **3 条车道**。
- 7 个虚构入口：K0+800 青溪、**K1+820 石门坳（题眼）**、K2+100 长坡、K2+500 大桥匝道、K2+750 松林、K3+020 回龙、K4+050 竹箐。
- 四份种子申请：
  - **A = YG-2026-001**：一车道 K2+000–K2+400；
  - **B = YG-2026-002**：一车道 K2+600–K2+900；
  - **C = YG-2026-003**：三车道 K3+800–K4+200，种子数据已推进到“施工中”，首屏即可见第三车道同时被封闭；
  - **D = YG-2026-004**：三车道 K1+900–K2+200，与 A 同位置重叠，用于验证“同一位置最多封闭一条”的批准拦截。

### 4.2 控制组织方式：两种都实现，默认选择“精确分段 + 引用计数”

| 方式 | A 实际控制 | B 实际控制 | 联合长度 | 共享段 | K1+820 入口 |
| --- | --- | --- | --- | --- | --- |
| **精确分段（默认选用）** | 1850–2550 | 2450–3050 | **1200m**（1850–3050） | 2450–2550（100m） | 1850 > 1820，**不纳入** |
| **100m 单元向外取整** | 1800–2600（U18–U25） | 2400–3100（U24–U31） | **1300m**（1800–3100） | 2400–2600（200m） | 外包起点 1800 ≤ 1820，**必须告知确认** |

**为什么选精确分段作为主方式**：本题的核心矛盾是多份占道任务共用一段防护时的引用与解除责任。
按所有生效修订的端点把路段切成原子区段（A/B 得到 1850–2450、**2450–2550 共享**、2550–3050），
每个区段维护对“许可 + 控制修订”的有效引用（`control_zones` / `zone_refs`），可以精确回答：

- 实际封闭范围是哪些区段、各被谁引用；
- A 先撤而 B 未退时，共享段引用数仍为 2，不能随 A 解除，也不能生成 A 的恢复通车确认；
- 连通的共享关系构成“联合通车组”，必须组内全部撤场后由复核员一次签发联合确认。

同时平台完整支持**百米外包模式**（新建/批准时可切换，设备按 `U18` 等固定单元编号命名），
因为固定单元便于现场按既有编号操作，代价是向外取整会多封闭出入口——K1+820 入口在两种模式下的差异已在接口与 UI 中落地。

**“实际封闭入口一个不漏”**：入口告知清单按“组织后的实际控制区间”生成，而不是按最小理论边界。
因此百米外包模式下 K1+820 的 E02 一定会出现在告知与逐项确认清单中。

### 4.3 状态机与强制门禁

```
submitted ──调度员批准──▶ approved(R1，生成清单/设备/区段引用)
   │                        │  所有警示/隔离/入口告知确认生效
   └─驳回─▶ rejected         ▼
                          active（班组签到，人员/设备在册）
                             │ 全员清点退场 + 设备撤离
                             ▼
                          withdrawn ──联合组全部 withdrawn──▶ reviewer 签发 opening ──▶ opened（区段释放、解除指令下发）

approved/active/withdrawn ──临时撤销──▶ revoked（当前修订 cancelled，引用重算）
revoked ──重新核发──▶ approved（R+1，清单全部重新确认；旧 R 回执一律 stale）
```

硬规则（后端强制，不只是前端按钮）：

1. 作业区间与生效中申请重叠 → 批准/重新核发返回 409（同一位置最多封闭一条车道；防护区间允许重叠以产生共享控制）。
2. 签到开工必须当前许可有效 **且** 当前修订全部必需控制项 `confirmed`，否则 409 并列出缺失项。
3. 撤场必须在场人员为 0、在场设备为 0，否则 409 并列出具体人员姓名/设备。
4. 联合通车核查：通过共享有效引用求连通组；组内任一许可未 `withdrawn` 或仍有人/设备/缺确认 → `can_open=false`，
   **不创建 `OpeningConfirmation` 记录**；复核员不能是组内任一许可的批准人。
5. 所有指令/回执携带 `permit_id + revision_no`；回执按 `receipt_no` 唯一做幂等（重复 → `duplicate`，状态不变），
   修订不是当前有效修订 → `stale`（只留痕，绝不应用、绝不重开旧许可）。

### 4.4 可延迟、拒绝、重传的布控模拟器

“📡 布控模拟器”页与每个布控条目内联控件支持：

- 每台虚构设备设置 `自动成功 / 自动拒绝 / 人工触发` 与 0–30s 延迟（后端守护线程到时用独立会话回回执）；
- 对每条指令“立即/延迟回成功、回拒绝”；
- 对任一回执或指令“重传同一回执” → 验证幂等 `duplicate`；
- “注入迟到/旧修订回执”：任选许可与修订号（如撤销重核后的 R1、幽灵 R99），可延迟 3s，验证 `stale`。

### 4.5 新增：方向切换办理（A/B 可隔离车道段，本题核心）

施工借用的一条车道要**反向通行**，值守员必须现场完成“入口禁行 → 清空确认 → 方向标志切换 → 重新开放”，
**不是把许可上的方向字段改一下就算完成**。平台新增独立的“🔀 方向切换办理”页与 `/api/direction-switch/*` API，
使用纯虚构的：

- **A 段（西）/ B 段（东）** 两个可隔离车道段；
- **A–B 段间隔离门 `GATE_AB`**、**两端入口 `ENT_A/ENT_B`**、**B 段独立支路门 `BR_B`**；
- **A/B 方向标志 `SIGN_A/SIGN_B`**；车辆事件全部由本地模拟器/接口注入。

方向约定：`east = A→门→B`（请求的反向目标），`west = B→门→A`（场景初始原方向）。

**初始算例（与题面一致，可“重置方向场景”反复推演）**：A 段 2 车（模拟第 3、5 分钟按原方向驶离，
即第 5 分钟才全部离开）；B 段已空（有一进一出平衡台账为证）；段间门已确认关闭；两端入口开启；
A/B 标志均为原方向 west；每次标志切换需 **1 个模拟分钟**取得确认。页面顶部有“模拟时钟 第 N 分钟”，
模拟器的“推进 1 / 5 分钟”会按计划产生驶离事件并确认到时的标志指令（确定性、可测试，不依赖真实等待）。

**两种边界方案都完整实现：**

| 方案 | 控制阶段 | 题面时间结论 |
| --- | --- | --- |
| **整条统一切换 `whole`** | 关两端入口 → A/B 都核实清空 → 两段标志统一切换(并行 1 分钟确认) → 重开两端入口 | A 第 5 分清空 + 1 分标志 = **第 6 分钟恢复**；空的 B 段支路也一直等到第 6 分，不能提前开 |
| **分段切换 `segmented`** | 关两端入口 + 守住已确认关闭的段间门 → B 先确认清空并反向(1 分) → **第 1 分开放 B 独立支路** → A 继续清空/反向 → 开门前重新核对两边方向 → 开段间门 | **第 1 分钟恢复 B 支路局部服务**；A 第 5 分清空、第 6 分反向后核对一致再开门，**第 6 分钟具备全线联通条件** |

**硬互锁（后端状态机 `app/services/direction.py` 强制，违例返回 409 + 结构化 `missing/blockers`）：**

1. 每段只有在 **对应端入口实际关闭确认 + 该段 `empty` 且在当前阶段完成清空确认 + 隔离边界落实**
   （分段方案还要求段间门确认关闭；切 B 标志还要求 B 支路门关闭）后才允许切换标志。
2. **绝不用一个“总剩余车辆数”替代各段状态**：A/B 各有独立事件台账、序号、进出计数、链路与完整性结论，
   因此 B 为空可先反向，而 A 仍可有 2 车在清空。
3. **相反方向的相邻段严禁经段间门相通**：A/B 现场确认方向不一致时 `GATE_AB` 开启被
   `opposite_directions_gate_blocked` 拦截；两边都反向后还必须先 `recheck` 重新核对方向，才允许开门。
   端入口重新开放同样要求两段标志都已是目标方向。
4. **未知不判空、不超时归零**：事件**缺号 `gap`、计数不平 `imbalance`、检测器断联 `offline`** 时，
   该段 `occupancy_state=unknown`、`inside_count=null`；把模拟时钟推进任意分钟仍保持 unknown。
   只能通过 ①补传缺失序号事件、②“继续清空”产生驶离事件、③**人工复核清点**建立显式基准 来恢复。
5. **阶段栅栏 `phase`**：清空确认被新事实推翻、操作员取消、安全回切都会令 `phase+1`。
   旧阶段的入车事件、标志回执、开门回执晚到时一律 `disposition=stale_phase`，**只留痕、只关联旧指令，
   不改变当前门/入口/标志、不越过当前互锁**。
6. **并发相反命令**：办理单带 `version` 乐观锁，写事务用 `SELECT … FOR UPDATE` 行锁串行化。
   两人基于同一 `expected_version` 同时下发 east/west，恰有一个成功并把 `version+1`，
   另一个得到 `409 version_conflict`（含 `current_version`），其相反意图不生效。
7. **取消不等于回滚现场**：取消后进入 `canceled_hold`，已确认的标志/门/入口实际状态保持不变，
   车辆事件/回执/日志全部保留；下一步只能“**安全回切办理**”（目标设为原方向，重新关闭入口、
   重新核实清空、重新隔离、重新花 1 分钟切标志）或“**人工复核后终结**”。历史实际通行不可删除/抹除。

**界面分别显示**：请求方向、A/B 各自的现场已确认方向（含“与请求一致/仍是原方向/确认中”）、
每段占用依据（占用结论、台账结存、进/出计数、最大序号、链路、完整性、人工基准、清空确认阶段/时间/依据或被推翻原因）、
示意现场图与门/入口/支路的实际+确认状态、以及置顶的“**下一条允许的控制动作**”（含可直接执行的按钮；
异常时给出“继续清空 / 人工复核 / 重试关门 / 人工确认门 / 回退整条方案”等可执行恢复动作）。
另有车辆台账表、指令/回执（带 `P阶段` 与 `stale_phase` 标记）和可解释的办理/互锁日志。

**题面要求的四个验证场景**均已在 `tests/test_direction_switch.py` 与
`scripts/verify_direction_switch.py` 中落地：B 已先反向而 A 清空确认被推翻（含旧标志回执 stale）、
段间门关闭失败（阻塞分段并可人工确认或回退整条）、切换后操作员取消（现场不回滚 + 晚到开门回执 stale +
历史保留 + 可安全回切）、两人同时发相反方向命令（接口乐观锁 + 服务层真实双线程行锁）。

---

## 5. 页面与操作走查

| 页面 | 内容 |
| --- | --- |
| 登录 | 五类测试账号一键填充 |
| 路段总览 | SVG 路段图：三车道、作业区、每份许可控制范围与理论边界、原子引用区段（紫色共享 ×N 引用）、入口标记及告知确认进度；1200/1300m 策略说明；KPI |
| 占道申请与审批 | 列表/状态筛选/新建（表单内实时预览防护与落入入口）；详情页批准选策略、驳回、临时撤销、重新核发 |
| 申请详情 | ①布控逐项确认 ②班组进退场 ③通车核查 ④修订时间线与本许可回执流 |
| 现场布控确认 | 跨许可的待确认清单、内联模拟器操作 |
| 班组进退场 | 签到、单人/一键清点退场、设备撤离、撤场门禁提示 |
| 复核通车 | 联合组核查表、共享段、阻塞的具体人员/动作、签发联合确认、历史确认表 |
| **🔀 方向切换办理（新增）** | 请求方向 vs A/B 现场确认方向、下一条允许动作、A/B 占用依据、现场示意图、门/入口/支路状态、两种切换方案、车辆事件与异常模拟器、阶段化指令回执与互锁日志 |
| 布控模拟器 | 设备配置、指令队列、回执流、旧回执注入 |

**题目五个验证点的手工路径**（建议按 `scripts/verify_api.py` 的顺序）：

1. **第三车道同时被另一任务封闭**：首屏 C 即在第三车道施工，路段图 K3+650–K4+350 为生效独占区段；
   批准 D 会被 409 拦截。
2. **许可临时撤销**：对任一 approved 许可“临时撤销”→ 班组签到被拒；模拟器注入 R1 解除回执显示 `stale`；
   调度员“重新核发”为 R2，旧 R1 回执仍 `stale`，新清单须全部重认。
3. **A 先撤 B 未退**：A 班组先“一键清点全部退场”（可先不点设备撤离观察设备阻塞）→ 撤场成功；
   复核页对 A 核查显示 `can_open=false`、B 仍施工、共享段 K2+450–K2+550 与所需动作；
   此时不能签发，路段图共享段仍为紫色 `×2引用`。
4. **入口确认未到**：批准 A 后，故意不确认“大桥匝道入口 E04”，班组签到会被 409 拒绝并列出该入口告知项；
   确认后即可开工。切换/新建百米外包任务可看到 K1+820 石门坳入口必须确认。
5. **旧解除回执晚到**：通车后在模拟器对 remove 指令回回执、再“重传”得到 `duplicate`；
   注入 R1/R99 旧解除回执得到 `stale`，A 始终保持“已恢复通车”，不会被重开。

---

## 6. 已实际执行的验证与结论

以下均在本容器内真实执行（PostgreSQL 18.1 @127.0.0.1:5432，库 `highway101` / `highway101_test`）：

### 6.1 后端自动化测试（真实 PostgreSQL 测试库 + FastAPI TestClient）

```bash
cd /workspace/101-feature-2/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101_test" \
  .venv/bin/python -m pytest tests/ -q
```

实际结果（本轮 feature-2 交付时复跑）：**23 passed**。其中：

- `tests/test_geometry.py`：1850–2550 / 2450–3050、精确联合 1200m、外包 1800–2600 / 2400–3100、
  联合 1300m、K1+820 差异、原子切分；
- `tests/test_scenarios.py`：一个完整 E2E 用例覆盖上述全部五个验证点 + 职责分离 403 + 百米外包 E02（基线 7 项全部仍通过）；
- `tests/test_direction_switch.py`（**本题新增 16 项**）：初始算例、整条第 6 分钟、分段第 1/第 6 分钟、
  互锁门禁、B 先反向后 A 清空被推翻 + stale 标志回执、段间门关闭失败与整条兜底、人工确认门恢复、
  取消后现场保持 + stale 开门回执 + 历史保留、取消后安全回切重走互锁、乐观锁冲突、
  **真实双线程并发相反命令仅一个成功**、断联/缺号/计数不平保持未知且不超时归零、旧阶段入车事件 stale。

### 6.2 对真实运行服务的 50 项 HTTP 核验

```bash
cd /workspace/101-feature-2/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --port 8000 &
/opt/python-3.12/bin/python3 /workspace/101-feature-2/scripts/verify_api.py http://127.0.0.1:8000
```

脚本先调用重置接口恢复基线，再走完全部流程。最近一次实际运行结果：

```
结果：50 通过，0 失败
```

覆盖：几何数值、C 第三车道并行、D 冲突 409、模拟器拒绝/重做/延迟确认、入口缺失 409、
共享段引用数 2 与 1200m、撤销/重核/stale、人员 6 人与设备 5 台阻塞明细、A 先撤阻塞通车、
联合通车与区段释放、C 不受影响、duplicate 幂等、幽灵修订 stale、K1+820/E02 外包入清单。

### 6.3 方向切换办理的 43 项 HTTP 核验（本题新增，真实运行服务）

```bash
cd /workspace/101-feature-2/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --port 8000 &
/opt/python-3.12/bin/python3 /workspace/101-feature-2/scripts/verify_direction_switch.py \
  http://127.0.0.1:8000
```

脚本用 `field/test1234` 登录，每个场景先重置到题面初始态再走真实 HTTP（含一次两线程真实并发请求）。
本轮实际运行结果：

```
方向切换核验结果：43 通过，0 失败
```

覆盖：初始 A=2/B=0/门已关；整条第 6 分钟完成且 B 支路不提前；分段第 1 分钟 B 支路、
相反方向开门被拦、第 6 分钟核对后全线联通；A 清空被新入车推翻、phase 栅栏、旧标志回执 stale、
继续清空后恢复；段间门 auto_reject 出 fault 与恢复项、门未关拦 B 切换、回退整条第 6 分完成；
取消后方向不回滚、晚到开门回执 stale、门未被打开、事件数不减少、可人工终结；
并发 east/west 恰一个 200、另一个 `version_conflict`、最终版本=2；
断联推进 30 分钟仍 unknown、跳号 #4 判 gap、补 #3 恢复平衡为空。

### 6.4 前端验证

- `npm run build`（Vite 生产构建）实际成功，全部 SFC 编译通过，产物含独立的
  `DirectionSwitch-*.js`（约 28 kB）chunk；
- `npm run dev` 实际启动，`http://127.0.0.1:5180/` 返回 **200**，`/api/health` 代理正常，
  `/src/views/DirectionSwitch.vue` 经 Vite 开发转换返回 **200**；
- `node scripts/ui-ssr-smoke.mjs` 用 Vite SSR + 真实 `/api/board` 与
  `/api/direction-switch/state` 数据渲染全部 **9 个视图**与路段图，本轮实际输出 **SSR_SMOKE_OK**
  （新增 `DirectionSwitch SSR 渲染成功 (~14.8k chars)`；路段图 2450 共享段断言需库内已有批准后的
  A/B 区段，先跑一次 `verify_api.py` 或在界面批准 A/B 后即为通过，全新空库首跑该条会因无 zones 而失败，属数据前置）；
- （以下为基线 0-1 交付时对原有页面的 Playwright 走查记录，**本轮 feature-2 未重跑浏览器点击**；
  新增“方向切换办理”页本轮以上述生产构建、SSR 真实数据渲染、dev 转换 200 以及 43 项 HTTP + 16 项 pytest 验证）
  基线另用 Playwright + headless Chromium 做了**真实点击走查**（评测容器无 sudo，通过 `apt-get download`
  本地解包补齐 `libatk/libgbm/libdrm` 等依赖、放置文泉驿字体后执行），实测通过的交互链：
  调度员登录看到 1200m/石门坳 → 批准 A 生成 8 项清单 → 现场员登录并把 8 项全部逐项确认 →
  班组长登录且签到按钮由禁用变可用 → 签到后直接撤场被红色门禁拦截（列出 6 名在场人员）→
  一键清点退场 → 5 台设备逐台登记撤离 → 撤场成功并出现“等待复核员通车确认” →
  复核员通车核查正确识别联合组/阻塞；全程 **0 个 JS 运行时错误**，各页面截图已人工核对布局。
  走查还真实暴露并促使修复了两个问题：控制条目关系缺少稳定排序导致刷新后顺序漂移、
  新增重叠申请时旧粗粒度区段未删除而与新原子区段重叠显示（修复为拓扑细化时删除重建，
  并补齐外键 `ON DELETE SET NULL/CASCADE`）。

---

## 7. 目录结构

```
/workspace/101-feature-2
├── docker-compose.yml          # db + backend + frontend(nginx) 一键启动（本题未改编排）
├── .env.example
├── scripts/
│   ├── verify_api.py                      # 基线 50 项 HTTP 场景核验（纯标准库）
│   └── verify_direction_switch.py         # 本题 43 项方向切换 HTTP 核验（纯标准库）
├── backend/
│   ├── Dockerfile  requirements.txt
│   ├── app/
│   │   ├── main.py  config.py  db.py  models.py  security.py
│   │   ├── serializers.py  ds_serializer.py  seed.py
│   │   ├── routers/            # auth/permits/field/crew/review/simulator/board + direction(新增)
│   │   └── services/           # geometry / zones / receipts / planning / workflow
│   │                           # + direction.py(新增：A/B 互锁状态机·phase栅栏·乐观锁)
│   └── tests/                  # 共 23 项：基线 7 + test_direction_switch.py 16
└── frontend/
    ├── Dockerfile  nginx.conf  vite.config.js
    ├── scripts/ui-ssr-smoke.mjs + ssr-entry.js   # 渲染全部 9 个视图（含 DirectionSwitch）
    └── src/
        ├── App.vue AppLayout.vue router.js store.js api.js toast.js
        ├── components/RoadDiagram.vue ChecklistPanel.vue CrewPanel.vue OpeningPanel.vue
        └── views/              # Login/Dashboard/Permits/PermitDetail/Field/Crew/Review/
                                # DirectionSwitch(新增)/Simulator
```

### 7.1 本题推荐的最短验证路径

```bash
# 后端 16 个互锁/并发/异常单测（真实 PostgreSQL highway101_test）
cd /workspace/101-feature-2/backend
.venv/bin/python -m pytest tests/test_direction_switch.py -q

# 或对已运行服务做 43 项端到端 HTTP 核验（含真实两线程并发）
/opt/python-3.12/bin/python3 ../scripts/verify_direction_switch.py http://127.0.0.1:8000
```

登录后左侧“🔀 方向切换办理”即可点击走查；页面右上“↺ 重置方向场景”可随时恢复题面初始态。
建议手工顺序：选“分段切换” → 一键入口禁行 → B 核实清空/切标志 → 推进 1 分钟 → 开放 B 支路 →
推进到第 5 分 → A 核实清空/切标志 → 推进 1 分 → 联通前核对 → 开段间门 → 重新开放入口。
异常按钮（断联/计数不平/缺号/旧 phase 事件/自动拒绝门）与“取消 / 回切”可直接复现第 4.5 节场景。
