# 施工作业日志台

施工员、监理和项目经理协同填报每日作业日志、核对工序验收、追踪材料进场与设备调度。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/dispatch.py  检查批次派单专用接口（派发/重送/逐条流转/摘牌闸门）
│   ├── app/services/<key>.py    每个模块独立领域逻辑（dispatch.py 为批次派单编排）
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite 数据仓库与示例数据（支持跨模块原子事务）
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 作业日志 | `daily_log` | 日志 | 施工日期、施工部位、作业内容 |
| 材料进场 | `material_in` | 材料进场 | 材料名称、规格型号、进场数量 |
| 设备调度 | `equipment` | 设备 | 设备名称、设备型号、调度时间 |
| 工序验收 | `inspection` | 工序验收 | 工序名称、验收日期、验收结果 |
| 安全检查 | `safety` | 安全检查 | 检查日期、检查部位、隐患描述 |
| 隐患台账 | `safety_hazard` | 安全隐患项 | 隐患编号、所属检查轮次、隐患描述、保护对象、挂牌组 |
| 派单批次 | `dispatch_batch` | 整改派单批次 | 批次编号、来源检查、派发项数、已接单数、复核通过数、批次状态 |
| 挂牌台账 | `power_tag` | 断电挂牌 | 挂牌编号、保护对象（临电箱）、挂牌组、当前状态、可摘牌范围、许可编号 |
| 班组登记 | `worker` | 班组 | 班组名称、值班日期、出勤人数 |
| 砼浇筑记录 | `concrete` | 砼浇筑 | 浇筑部位、浇筑方量、配合比编号 |
| 钢筋验收 | `rebar` | 钢筋验收 | 验收部位、规格等级、绑扎间距 |
| 模板拆除 | `formwork` | 模板拆除 | 拆除部位、浇筑日期、养护天数 |
| 检测报告 | `test_report` | 检测报告 | 报告编号、检测项目、检测结果 |
| 变更签证 | `change_order` | 变更签证 | 变更内容、变更原因、工程量增减 |
| 气象观测 | `weather_log` | 气象观测 | 观测时间、温度读数、风速等级 |
| 余料退场 | `material_out` | 余料退场 | 材料名称、退场数量、退场原因 |
| 节点计划 | `milestone` | 节点计划 | 节点名称、计划日期、实际日期 |
| 现场影像 | `photo_log` | 现场影像 | 拍摄日期、拍摄部位、影像描述 |
| 分包管理 | `subcontractor` | 分包管理 | 分包单位、承包范围、进场日期 |
| 工器具领用 | `tooling` | 工器具 | 工具名称、规格型号、领用数量 |
| 止水节点 | `water_stop` | 止水节点 | 节点部位、止水材料、施工日期 |
| 整改记录 | `rectify` | 整改记录 | 整改事项、责任班组、整改期限 |
| 竣工移交 | `completion` | 竣工移交 | 移交项目、移交日期、接收单位 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 检查批次派单（安全检查 → 批量整改）

安全检查不再只能逐笔转登记：安全员在一轮检查的隐患里多选条目，批量生成**整改派单批次**，
批次下每条隐患对应一张 `rectify` 整改单，班组按条接单、逐条记录复核；逐项结论与
「当前可摘牌范围」实时同步回 `safety` 安全检查。前端入口为侧边栏「批次派单」
（`/dispatch`，`frontend/src/views/BatchDispatchView.vue`）。

内置验收场景（首次启动自动播种，见 `app/seed.py`）：

- 轮次 `SAFE-20261201-LDX01`（2026-12-01 临电箱 LDX-01 专项检查）含两项隐患：
  `S21` 进线破皮、`S22` 箱门接地缺失，共用同一断电挂牌组 `TAG-LDX-01`；
- 另有 LDX-02 同日（2026-12-01）已合格接地记录 `TEST-20261201-GND02` 与已摘牌台账
  `TAG-LDX-02`，用于验证「别的临电箱合格记录不能替 S22 放行」；
- 班组 `甲班`（`TEAM-JIA`）、`乙班`（`TEAM-YI`）已在班组登记中。

领域规则（`app/services/dispatch.py` 是唯一实现）：

1. **同一隐患同一轮只有一张有效整改单**（撤回单除外）；批次按 `批次编号` 幂等。
2. **重复提交原批**：同号再次 `POST /api/dispatch/batches` 时，已成功项返回 `kept`，
   原整改单编号（如 `RECT-0004`）与实际班组（接单班组）原样保留；此前缺单的项返回
   `reissued` 补发并挂回原批次。
3. **逐条流转**：`待接单 → 整改中（班组接单）→ 待复核（完成整改）→ 复核通过/复核不通过
   （记录复核）→ 已结清`。复核通过的单可由责任班组逐条结清，但不代表整箱可摘牌。
4. **改派**：仅 `待接单`（未领取）条目可改派；改派后写入 `指定班组`，非指定班组接单被拒；
   已被接单的原单（如甲班的 S21）拒绝改派、不重开、不换号。
5. **摘牌硬闸门**：同一挂牌组（同一临电箱、同一轮）全部隐患均 `复核通过/已结清` 才允许
   `tag-request` 放行与 `tag-release` 发出恢复用电许可；否则返回 `ok:false` 与逐项阻塞原因。
   闸门只统计本挂牌组的批次整改单，不查询、不采信其他箱的检测/接地记录。
6. 每次流转后重算批次进度，并把 `逐项结论 + 可摘牌范围 + 可恢复用电` 快照写入对应
   `safety` 记录的 `派单同步` 字段与 `power_tag` 台账。

专用接口（路由薄、逻辑在服务层）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET  /api/dispatch/rounds` | 轮次 + 隐患 + 逐项订单状态 + 摘牌闸门（派单多选页数据源） |
| `GET  /api/dispatch/hazards` | 隐患台账（含最新订单视图） |
| `GET  /api/dispatch/batches` | 批次列表（含 items/gate/safety_sync） |
| `POST /api/dispatch/batches` | 批量派发；体含 `batch_no` 时为同批重送（幂等补发/保留） |
| `POST /api/dispatch/batches/{batch_no}/resubmit` | 按原批清单重送 |
| `GET  /api/dispatch/batches/{batch_no}` | 批次详情：逐条订单、闸门、安全检查同步快照 |
| `POST /api/dispatch/orders/{id}/accept` | 班组接单 `{team, operator, shift, at}` |
| `POST /api/dispatch/orders/{id}/complete` | 完成整改送复核 `{note, operator, at}` |
| `POST /api/dispatch/orders/{id}/review` | 记录复核 `{result:"通过"\|"不通过", reviewer, note, at}` |
| `POST /api/dispatch/orders/{id}/settle` | 该条复核通过后结清 |
| `POST /api/dispatch/orders/{id}/reassign` | 未领取条目改派 `{team, operator, note, at}` |
| `POST /api/dispatch/batches/{batch_no}/tag-request` | 从原批次提出摘牌（不满足条件返回 ok:false+阻塞项） |
| `POST /api/dispatch/batches/{batch_no}/tag-release` | 安全员发出摘牌/恢复用电许可（硬闸门） |

同一套生命周期也可经统一动作接口驱动：`POST /api/rectify/{id}/actions`
（`action` 取 `接单/完成整改/记录复核/改派/结清`，扩展字段 `team/result/reviewer/operator/shift/note/at`）
与 `POST /api/power_tag/{id}/actions`（`action` 取 `申请摘牌/批准摘牌`）。
新台账同时注册为通用资源模块 `safety_hazard`、`dispatch_batch`、`power_tag`，
可直接使用 `/api/{module}` 的查询、导出与登记接口。

验收操作顺序（与任务脚本一致，已用 66 项断言的端到端脚本跑通）：
派发 S21+S22 → 甲班接 S21 并完成整改 → 重送原批（S21 保留 RECT 原号与甲班）→
S22 改派乙班（甲班再接被拒）→ 记录 S21 复核通过 → 隔一班从原批申请摘牌被暂缓
（S21 可单独结清、S22 未复核，本箱不可恢复用电）→ 甲班结清 S21 → 乙班按原 S22
接单、完成、复核通过 → 安全员摘牌发许可 → 复核 S21 原编号/甲班/通过时点不变、
每隐患本轮仅一张有效单。
