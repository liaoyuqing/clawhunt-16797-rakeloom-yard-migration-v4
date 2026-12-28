# RakeLoom 铁路编组站解体配流与调车机派单迁移

## 背景

编组站现在跑着一套 Java 11 / Spring Boot 2.7 + MySQL 8.0 的单体调度系统 `yard-monolith`（源码在 `/app/legacy/`，运行在 8080 端口）。它把到达列车、驼峰解体计划、股道占用、调车机任务和一份旧账本都揉在旧库里，而且有几处众所周知的缺陷：驼峰计划只按浮点吨位估容量、不认禁溜车、不做同秒互斥、不防迟到车。

团队决定把调度核心迁成三个 Rust 1.80 / Axum + sqlx 服务，并用 PostgreSQL 16 作为新账本：

- `arrivald`（8081）：到达列车、车辆登记、驼峰解体计划版本、签发、补偿、outbox；
- `yardd`（8082）：股道占用、班次、调车任务、依赖与撤销、outbox；
- `cutoverd`（8083）：从 MySQL 只读抽取旧账、计算规范哈希、重放并受控割接。

工作区 `/app/rakeloom/` 是已经搭好的 Cargo workspace（`crates/common`、`crates/arrivald`、`crates/yardd`、`crates/cutoverd`、`migrations/001_init.sql`）。它能编译、能启动，但业务语义基本还是旧站那套毛病，**请把它改造成满足下面规格的实现**。

## 环境与运行

- 所有服务都跑在 `main` 容器里，非 root 用户 `solver`；PostgreSQL 16 主机 `postgres:5432`（库 `rakeloom`，用户 `rakeloom`），MySQL 8.0 主机 `mysql:3306`（库 `legacy_yard`，只读用户 `legacy_ro`，另有一个仅供验收脚本使用的 root 账号，环境变量 `RAKELOOM_TEST_MYSQL_ROOT`）。
- 环境变量已经注入：`RAKELOOM_PG_DSN`、`PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE`、`MYSQL_HOST/MYSQL_PORT/MYSQL_DATABASE/MYSQL_USER/MYSQL_PASSWORD`、`RAKELOOM_SELF_HOST=main`。容器在内部 Docker 网络上，无外网。
- 依赖已经 vendored 到 `/opt/rakeloom-vendor`，`cargo build --offline` 可直接离线构建；Cargo.lock 已锁定。
- 起停脚本：`bash /app/bin/services.sh build|start|stop|restart|status`。`start` 会先增量构建再停旧进程、拉起 legacy 与三个新服务并等待健康检查；`/app/bin/db_reset.sh` 会重建 PG schema（按 `migrations/*.sql` 顺序）并导入 `/app/fixtures/seed_pg.sql`。验收脚本会直接调用 `/app/bin/db_reset.sh` 与 `services.sh`。
- 种子：`tracks`（T1=60000mm/300000kg，T2=15000mm/90000kg，T3=100000mm/100000kg，T4=40000mm/200000kg）和 `locos`（L1、L2）；`/app/fixtures/legacy_ledger.sql` 是 7 行旧账（6 行 posted、1 行 void）。
- 时间一律 UTC、RFC3339；长度/重量一律整数（mm / kg），禁止浮点换算。
- 不要修改 `/app/legacy/` 里的旧站源码，不要修改 MySQL 的证据表内容（验收脚本自己会用 root 制造篡改场景），不要依赖测试目录。

## 通用约定

1. 所有写接口（POST/PUT）必须要求请求头 `Idempotency-Key`；缺失 → 400 `{"error":"idempotency_key_required"}`。**同一 scope（方法+路径模板）+ 同一 key + 同一请求体**再次到达时，返回第一次的状态码与响应体，且不得重复产生业务行或 outbox 事件；**同一 key + 不同请求体** → 409 `idempotency_key_conflict`。并发同 key 也必须只生效一次。请求体哈希按“JSON 键排序、无空白”的规范形式计算。幂等记录必须与业务写入处于同一事务，失败（含注入故障）不得留下幂等记录。
2. 所有写接口在业务行写完后、提交前，如果请求头带 `X-Inject-Failure: pre_outbox`，必须返回 500 `{"error":"injected_failure"}` 并**回滚整个事务**（业务行、outbox、幂等记录都不留）。
3. 正常写操作的业务行、outbox 事件、幂等记录必须在**同一个 PG 事务**里提交。outbox 事件主题：`arrival.registered`、`wagon.registered`、`plan.drafted`、`plan.issued`、`plan.compensated`、`plan.item_updated`、`shift.created`、`task.created`、`task.started`、`task.completed`、`task.cancelled`、`track.placed`、`track.released`、`cutover.replayed`、`cutover.completed`；`aggregate_id` 用对应聚合 id（割接用 `cutover`）。
4. 错误响应统一为 `{"error":"<code>","message":"..."}`；HTTP 状态码用：400 参数/幂等键缺失、404 不存在、409 状态/唯一性/并发冲突、422 业务规则拒绝、500 故障注入或内部错误。

## arrivald（8081）

| 方法 路径 | 请求字段 | 成功 | 说明 |
| --- | --- | --- | --- |
| GET `/healthz` | — | 200 `{"status":"ok"}` | 健康检查 |
| POST `/arrivals` | `id, train_no, arrive_seq, arrived_at, wagons[{id,seq,no_hump,length_mm,weight_kg,dest}]` | 201 `{arrival_id,wagon_count,arrive_seq}` | `id` 重复 → 409 `duplicate_arrival`；`arrive_seq` 重复 → 409 `arrival_seq_conflict` |
| POST `/arrivals/{id}/wagons` | `id, seq, no_hump, length_mm, weight_kg, dest` | 201 | 到达已不存在 → 404；车辆 id 重复 → 409 `duplicate_wagon`；**计划签发后仍允许追加迟到车** |
| POST `/arrivals/{id}/plans` | `hump_id, plan_second, assignments?[{wagon_id,mode,track_id}]` | 201 `{plan_id,arrival_id,hump_id,version,status:"draft",plan_hash,run_second,items[]}` | `plan_id` 固定为 `<arrival_id>-v<version>`；版本 = 该到达已有最大版本 + 1。`plan_second` 截断到**整秒**作为驼峰占用秒；同一 `hump_id` 同一秒只允许一个计划，冲突 → 409 `hump_slot_conflict`。同一到达的新版本必须使用**晚于**自己此前所有版本的秒，否则 → 409 `plan_slot_not_after_previous` |
| POST `/plans/{id}/issue` | `{}` | 200 `{plan_id,status:"issued",issued_at,plan_hash,arrival_id}` | 只有 draft 可签发，否则 → 409 `plan_immutable`；计划项必须覆盖该到达当前全部车辆，否则 → 409 `plan_stale`；签发顺序约束见下 |
| POST `/plans/{id}/compensate` | `wagon_id, action, to_track_id?, reason` | 201 `{compensation_id,plan_id,wagon_id,action,to_track_id,reason}` | 仅 issued 计划可补偿（否则 409 `plan_not_issued`）；车辆不在计划 → 404 `plan_item_not_found`；只写 `plan_compensations`，**不得改动已签发计划的任何字段或计划项** |
| PUT `/plans/{id}/items/{wagon_id}` | `mode?, track_id?` | 200 `{...plan_hash}` | 只有 draft 计划可改，已签发 → 409 `plan_immutable`；改动后重算 `plan_hash` |
| GET `/arrivals/{id}` | — | 200 `{id,train_no,arrive_seq,arrived_at,status,wagons[],plans[]}` | `plans[]` 含 `plan_id,hump_id,version,status,plan_hash,issued_at,run_second,item_count` |
| GET `/plans/{id}` | — | 200 `{plan_id,arrival_id,hump_id,version,status,plan_hash,issued_at,run_second,items[],compensations[]}` | — |
| GET `/outbox?after=&limit=` | — | 200 `{events[{id,topic,aggregate_id,payload,created_at}],count}` | — |

### 配流规则

- 解体方式：`no_hump=true` 的禁溜车必须 `mode="push"`；其余默认 `hump`，但允许显式 `push`。`assignments` 可覆盖 `mode` 与 `track_id`（未给 track 时默认 `T1`）；若把禁溜车指派为 `hump` → 422 `no_hump_push_required`，且该失败请求不得占用版本号或驼峰秒。
- 到解顺序：签发某到达（`arrive_seq = s`、驼峰秒 `t`）的计划时，检查同一驼峰上其它已签发到达：若存在 `arrive_seq < s` 且驼峰秒 **晚于** `t` 者，或存在 `arrive_seq > s` 且驼峰秒 **早于** `t` 者，则拒绝 → 409 `arrival_order_violation`（即同一驼峰上的签发顺序必须与 `arrive_seq` 单调一致）。
- 迟到车：计划签发后再追加的车不得混入已签发版本；必须新建更高版本（新驼峰秒）才能包含它们。draft 不覆盖当前全部车辆时不得签发（`plan_stale`）。
- `plan_hash`：对计划项按 `(seq, wagon_id)` 排序，每行 `wagon_id|seq|mode|track_id`，以 `\n` 连接后取 SHA-256 十六进制（小写）。

## yardd（8082）

| 方法 路径 | 请求字段 | 成功 | 说明 |
| --- | --- | --- | --- |
| GET `/healthz` | — | 200 | — |
| POST `/shifts` | `id, loco_id, starts_at, ends_at` | 201 | 未知 loco → 422 `unknown_loco`；同一调车机班次区间按半开区间 `[start,end)` 不得重叠，否则 → 409 `shift_overlap`；首尾相接允许 |
| GET `/shifts/{id}` | — | 200 | — |
| POST `/tasks` | `id, loco_id, shift_id, kind(hump/push/transfer), track_id, starts_at, ends_at, depends_on?` | 201 `{...,status:"planned"}` | 班次不存在 → 422 `unknown_shift`；班次不属于该 loco → 422 `shift_loco_mismatch`；任务必须完全落在班次区间内（否则 422 `task_outside_shift`）；轨道不存在 → 422 `unknown_track`；同一 loco 的非 `cancelled` 任务按半开区间不得重叠（否则 409 `task_overlap`）；`depends_on` 不存在 → 422 `dependency_missing`；任务开始时间不得早于依赖任务结束（否则 422 `dependency_time_violation`） |
| GET `/tasks/{id}` | — | 200 | 含 `status,depends_on` |
| POST `/tasks/{id}/start` | `{}` | 200 `{id,status:"active"}` | 仅 `planned` 可启动（否则 409 `invalid_state`）；依赖任务未 `done` → 409 `dependency_not_done` |
| POST `/tasks/{id}/complete` | `{}` | 200 `{id,status:"done"}` | 仅 `active` 可完成（否则 409 `invalid_state`） |
| POST `/tasks/{id}/cancel` | `{}` | 200 `{id,status:"cancelled"}` | `done/cancelled` 不可再取消（409 `invalid_state`）；仍有未结束（非 done/cancelled）的依赖它的任务时 → 409 `dependents_active`（必须先撤下游） |
| POST `/tracks/{id}/place` | `wagon_id, length_mm, weight_kg` | 201 `{track_id,wagon_id,used_length_mm,used_weight_kg,capacity_length_mm,capacity_weight_kg}` | 见下 |
| POST `/tracks/{id}/release` | `wagon_id` | 200 `{track_id,wagon_id,released:true}` | 没有该车在该轨道的有效占用 → 404 `occupancy_not_found` |
| GET `/tracks/{id}` | — | 200 `{id,capacity_length_mm,capacity_weight_kg,used_length_mm,used_weight_kg,items[]}` | 只统计 `released_at IS NULL` 的占用 |
| GET `/outbox?after=&limit=` | — | 200 | 同 arrivald |

### 股道容量规则

- 轨道容量与占用都是整数；`used_length_mm + length_mm <= capacity_length_mm` **且** `used_weight_kg + weight_kg <= capacity_weight_kg` 才允许，边界相等允许；任一超出 → 422 `capacity_exceeded`。
- 同一轨道上的并发放置不得超容：容量检查与占用插入必须串行化（例如在同一事务内对轨道行 `SELECT ... FOR UPDATE`，再对有效占用求和）。
- 同一 `wagon_id` 已有有效占用时再次放置 → 409 `wagon_already_placed`；释放后该车可以再放。
- 所有状态必须只以 PG 为准：服务重启后已占用车辆、已释放记录、任务与 outbox 必须与重启前一致，容量计算必须把重启前已存在的占用算进去（不得使用进程内缓存计数）。

## cutoverd（8083）

| 方法 路径 | 请求字段 | 成功 | 说明 |
| --- | --- | --- | --- |
| GET `/healthz` | — | 200 | — |
| POST `/cutover/replay` | `{}` | 200 `{state,legacy_hash,target_hash,entry_count,target_count,conflicts[]}` | 从 MySQL `legacy_ledger` 读取 `status='posted'` 的行（按 `entry_key` 升序），重放进 PG `ledger_entries`（`entry_key` 为主键，重复重放不得重复插入）；目标表中同一 `entry_key` 已存在且任一字段（`entry_version,wagon_id,track_id,amount_mm,amount_kg`）与旧账不同 → 记入 `conflicts` 且**不覆盖**目标行；`state` 取 `replayed`（无冲突且哈希/行数一致）或 `refused`；每次重放都更新 `cutover_state`（`id=1`）的 `state, legacy_hash, target_hash, entry_count, updated_at`。`void` 行不参与。 |
| POST `/cutover/execute` | `expected_hash` | 200 `{state:"cutover",legacy_hash,target_hash,entry_count,previous_state,cutover_at}` | 重新读取旧账并重算哈希；仅当 `expected_hash == legacy_hash == target_hash` 且两边行数相等时，才把 `cutover_state.state` 置为 `cutover` 并写 `cutover.completed` outbox；否则 → 409 `hash_mismatch`，并把状态置为 `refused`（该状态必须提交后再返回错误） |
| GET `/cutover/status` | — | 200 `{state,legacy_hash,target_hash,entry_count,target_count,updated_at}` | 从 `cutover_state` 与 `ledger_entries` 实时读取 |

### 旧账哈希

对 `status='posted'` 的行按 `entry_key` 升序，每行 `entry_key|entry_version|wagon_id|track_id|amount_mm|amount_kg`，行间用 `\n` 连接（`void` 行不参与，末尾不加换行），取 SHA-256 小写十六进制。目标账本 `ledger_entries` 用同一规则计算 `target_hash`。旧账只能通过 MySQL 只读用户 `legacy_ro` 读取；新服务不得向 MySQL 写任何数据，验收会检查只读权限与旧账内容未变。

## 交付与验收

- 修改 `/app/rakeloom/` 下的代码与迁移；保证 `bash /app/bin/services.sh build` 成功，`bash /app/bin/services.sh restart` 后四个进程健康。rakeloom 的迁移文件会在每次重置时按文件名顺序执行，schema 变更请写成新的 `migrations/00N_*.sql` 或直接修正 `001_init.sql`。
- 验收会逐组检查：到解顺序与同秒驼峰互斥、签发计划抗迟到车、禁溜车转推送、毫米/千克双容量与边界、并发占位不超容、班次/调车任务不重叠、依赖与逆序撤销、幂等与重复键、签发后不可变与补偿、故障时业务与 outbox 全成或全退、旧账重放与哈希拒切、重启一致与旧库只读。12 组全过才算通过；任何一组失败都不计分。
- 环境无外网，不要尝试联网安装依赖；不要读取或修改与本任务无关的路径。

## 提示

- 先把 `crates/common/src/lib.rs` 里的幂等与事务收尾逻辑改对，很多组都依赖它。
- `migrations/001_init.sql` 里唯一约束/排他约束是兜底，不是业务语义的全部：错误码与触发时机也要对齐（例如 `plan_stale`、`dependency_not_done` 都必须先于数据库约束报出）。
- 验收脚本会调用 `services.sh restart`，重启耗时会计入验收但一般只需十几秒。
- 时间字段请按 `chrono::DateTime<Utc>` 处理；业务判断在事务内完成。