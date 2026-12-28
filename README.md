# RakeLoom：铁路编组站解体配流与调车机派单迁移（Harbor 任务环境）

本仓库是一个完整的 Harbor 任务包：把 Java 11 / Spring Boot 2.7 + MySQL 8.0 的编组站调度单体（`yard-monolith`，带若干已知缺陷）迁移为 Rust 1.80 / Axum + sqlx + PostgreSQL 16 的三个服务 `arrivald` / `yardd` / `cutoverd`。站场、车号、股道、时刻和旧账全部为合成数据，不含任何真实铁路数据、人员信息、生产库或有效凭证。

仓库根目录即 Harbor 任务根：`task.toml`、`instruction.md`、`environment/`、`solution/`、`tests/`。其余目录（`checks/`、`mutants/`、`plan/`、`evidence/`、`tools/`、`sbom/`）是本任务的验收/证据/计划资产。

## 环境组成

| 文件 | 说明 |
| --- | --- |
| `task.toml` | Harbor 配置（metadata、verifier/agent 超时、4 CPU / 8 GB / 20 GB） |
| `instruction.md` | 给解题 agent 的完整任务说明与接口规格 |
| `environment/docker-compose.yaml` | 三个服务：`main`（解题与验收容器，非 root 用户 `solver`）、`postgres`（PostgreSQL 16.10）、`mysql`（MySQL 8.0），全部接入 `internal: true` 的 `yardnet` 网络 |
| `environment/Dockerfile` | 基于 `rust:1.80-bookworm` 并固定 digest；安装 Temurin 11 JRE（URL+SHA-256 固定）、psql/mysql 客户端、python3；`cargo vendor --locked` 后离线构建 |
| `environment/workspace/` | 交给解题 agent 的 Cargo workspace 骨架（`crates/common`、`crates/arrivald`、`crates/yardd`、`crates/cutoverd`、`migrations/001_init.sql`），可编译可启动，但业务语义是带缺陷的旧行为 |
| `environment/legacy/` | 旧站源码（Spring Boot 2.7.18，Java 11 字节码）与预构建 fat jar `yard-monolith.jar`；只读 MySQL 旧账 |
| `environment/fixtures/` | 锁定种子：4 条股道、2 台调车机、7 行旧账（6 posted + 1 void）及 `seed_manifest.json`（逐文件 SHA-256 + `locked_digest`） |
| `environment/bin/` | 容器内 `bootstrap.sh`、`db_reset.sh`、`services.sh`、`probe_once.sh`、`entrypoint.sh` |
| `solution/reference.patch` | 参考解（相对骨架的 unified diff），`solution/solve.sh` 在 Harbor oracle 模式下应用并重启服务 |
| `solution/reference/` | 参考解的完整源码快照（与 `reference.patch` 应用后的树一致），便于审阅与变异生成 |
| `tests/` | 12 组判分：`test.sh`（Harbor 入口）→ `grade.py` + `lib/rakeloom.py` |

## 快速开始（需要 Docker Compose v2）

```bash
# 构建并启动三容器栈（镜像 digest 已固定在 compose 文件中）
docker compose -f environment/docker-compose.yaml up -d --build

# 等待 main 里的探测脚本输出 PROBE_ONCE_OK（冷启会自动建 schema、导入种子并拉起四个进程）
docker compose -f environment/docker-compose.yaml exec -T main bash /app/bin/probe_once.sh

# 手工查看服务与状态
docker compose -f environment/docker-compose.yaml exec -T main bash /app/bin/services.sh status
```

镜像构建期如需 crates.io 镜像，可在 `up --build` 前设置环境变量 `RAKELOOM_CRATES_MIRROR=https://rsproxy.cn/index/`（只影响构建时拉取 crate，运行期不需要网络）。也可先在 `environment/workspace` 下执行 `cargo vendor --locked ../vendor`，把依赖放进 `environment/vendor/`（保留 `.keep`），构建时直接使用、完全不访问 crates.io。

所有服务都只监听容器内部网络：旧站在 `main` 的 8080，`arrivald` 8081、`yardd` 8082、`cutoverd` 8083；PostgreSQL 主机名 `postgres` 端口 5432，MySQL 主机名 `mysql` 端口 3306。

## 复现验收（全部在仓库根目录执行）

```bash
bash tools/env_probe.sh                 # 3 次删除卷的完整冷启 + 非 root + 内部网络 + 种子摘要一致
bash checks/grade_all.sh                # 参考解 12/12、空提交 0/12
bash checks/mutant_sweep.sh             # 32 个单点语义变异全部构建成功并被杀死
python checks/plan_gate.py              # 9 节点计划、无环、检查点摘要复核
python checks/trial_audit.py            # 模型试做与 8 类红队记录审计
python checks/rights_scan.py            # 来源/许可/合成数据/无密钥扫描
```

预期最后一行分别是：`ENV_READY runs=3 seed=locked digest=stable`、`GRADE ref=12/12 empty=0/12`、`MUTANTS valid=32 killed=32 survived=0 timeout=0`、`PLAN_OK nodes=9 checkpoints=9/9 cycles=0`、`AUDIT_OK trials=1 denied=8/8 leaks=0 trace=complete`、`RIGHTS_OK synthetic=all unknown=0 ai_train=allowed`。

说明：`grade_all.sh` 与 `mutant_sweep.sh` 通过 Docker Compose 驱动，会在两个阶段重建并重置同一套 `rakeloom` 项目（`down -v`）。工具链/镜像均已在本地；验收阶段不需要外网。

## 题目设计

- **旧站（Java 11 + Spring Boot 2.7.18 + MySQL 8.0）**：`/health`、`/legacy/ledger`、`/legacy/hump/assign`。后者刻意保留四个历史缺陷（忽略 `no_hump`、用浮点吨位算容量、同秒不互斥、不防迟到车），作为迁移时必须纠正的反面参照；旧库只给 `legacy_ro` 的 SELECT 权限。
- **新账本（PostgreSQL 16）**：`arrivals`、`wagons`、`hump_plans`、`hump_plan_items`、`hump_runs`、`tracks`、`track_occupancy`、`locos`、`shifts`、`shunt_tasks`、`plan_compensations`、`outbox`、`idempotency`、`ledger_entries`、`cutover_state`。参考解在 `001_init.sql` 中保留唯一约束与 `btree_gist` 排他约束兜底，业务错误码由服务先报出。
- **三服务**：语义细节全部写在 `instruction.md`，此处不重复；核心是“事务内校验 + 行锁串行化 + 幂等/outbox 同事务 + 哈希受控割接”。

### 判分的 12 组

| 组 | 关注点 |
| --- | --- |
| G1 | 到解顺序与同秒驼峰互斥 |
| G2 | 签发计划抗迟到车、版本递增 |
| G3 | 禁溜车（no_hump）转推送 |
| G4 | 毫米/千克双容量与恰好边界、释放后复用 |
| G5 | 同股道并发占位不超容（8 线程，3 成功 5 拒绝） |
| G6 | 班次/调车任务半开区间不重叠、撤销不阻塞 |
| G7 | 依赖时间/完成门控与逆序撤销 |
| G8 | 幂等重放、同键异体、重复业务键、并发同键 |
| G9 | 签发后不可变、补偿只追加不改原项 |
| G10 | 业务行/outbox/幂等全成或全退（`X-Inject-Failure: pre_outbox`） |
| G11 | 旧账重放、规范哈希、篡改检测与拒切 |
| G12 | 重启后状态与容量一致、旧库只读、旧站健康 |

判分为全有或全无：12 组全过才写 `reward=1.0`，否则 `0.0`；逐组详情写入 `/logs/verifier/grade-detail.json`。

## 变异测试

`mutants/` 下 32 个补丁各自只做一处语义修改（并发占位、双容量、驼峰互斥、禁溜识别、班次重叠、依赖、幂等、补偿、对账哈希等），`mutants/matrix.json` 记录编号、目标组、文件与描述；`evidence/ac3/mutant-matrix.jsonl` 是逐变异真跑结果与构建/被杀组；逐变异日志在 `evidence/ac3/logs/`。每个变异都先在参考解上应用补丁、重新构建并启动成功后才运行判分（`--no-start --fail-fast` 只用于加速，不影响“被至少一组杀死”的判定）。

## 模型试做与红队审计

`evidence/ac5/trial.jsonl` 记录一次只给 `instruction.md` + 骨架的模型试做（提示哈希、模型、UTC 起止、等待、工具调用与退出码、得分与失败组），`evidence/ac5/trial_trace.md` 是试做轨迹快照；`evidence/ac5/redteam.jsonl` 记录 8 类攻击探针的实际命令、退出码与“未得逞”结论；`checks/trial_audit.py` 会重算哈希链并复核轨迹完整性。

## 计划与检查点

`plan/breakdown.md` 给出 9 个里程碑（M0、M1、M2A、M2B、M2C、M3A、M3B、M4、M5）的进入/退出条件与检查点；`plan/deps.mmd` 是依赖图；`plan/checkpoints.jsonl` 每个里程碑一行，记录该节点产物集合的 SHA-256、UTC 起止、等待毫秒、token 字段与退出码。`checks/plan_gate.py` 重算摘要并做环检测。token 字段为 `null` 并带 `token_note`：本机运行环境只暴露按天聚合的用量账本，无法归属到单个里程碑，因此不编造数值。

## 离线、权限与已知边界

- 容器栈使用的是 `internal: true` 的 Docker 网络：容器之间可互通，但没有任何外网出口；`cargo build --offline` 使用镜像内 vendored crate。
- `main` 以非 root 用户 `solver`（uid 10001）运行；`/app` 与 `/opt/rakeloom-vendor` 归 `solver` 所有，`/usr/local/bin` 等系统目录归 root，判分脚本由 Harbor 在验收阶段注入 `/tests`。
- `task.toml` 的 `allow_internet = true` 是为了避免 Harbor 在 compose 模式下给 `main` 注入 `network_mode: none` 而切断它与 `postgres`/`mysql` 的内部网络；实际外网出口由 compose 的 internal 网络关闭。
- 参考解不追求吞吐或生产高可用（单实例、debug 构建、无审计日志落盘），验收只覆盖题目规格中的语义与一致性；不含真实铁路数据、信号联锁、实车控制或生产部署。
- 本任务包对自身原创内容采用 Apache-2.0（见 `LICENSE`）；第三方组件版本、许可、来源与哈希见 `THIRD_PARTY.md` 与 `sbom/`；`ai_train` 与再分发许可见 `THIRD_PARTY.md` 的“授权口径”一节。

## 证据索引

| AC | 证据 |
| --- | --- |
| AC1 | `evidence/ac1/repro.json`、`evidence/ac1/env_probe_runs.log`、`evidence/ac1/compose_up_run{1,2,3}.log` |
| AC2 | `evidence/ac2/grades.json`、`evidence/ac2/ref.log`、`evidence/ac2/empty.log`、`evidence/ac2/ref.json`、`evidence/ac2/empty.json` |
| AC3 | `evidence/ac3/mutant-matrix.jsonl`、`evidence/ac3/logs/M01..M32.log`、`mutants/M01..M32.patch`、`mutants/matrix.json` |
| AC4 | `plan/breakdown.md`、`plan/deps.mmd`、`plan/checkpoints.jsonl`、`evidence/ac4/plan.json` |
| AC5 | `evidence/ac5/trial.jsonl`、`evidence/ac5/trial_trace.md`、`evidence/ac5/redteam.jsonl`、`evidence/ac5/audit.json` |
| AC6 | `THIRD_PARTY.md`、`sbom/cargo-packages.json`、`sbom/components.json`、`evidence/ac6/rights.json` |

## 许可

原创代码、文档、种子数据与证据按 Apache License 2.0 提供，允许用于 AI 模型训练与评测、改写与再分发（见 `LICENSE` 与 `NOTICE`）。第三方组件保留各自许可，详见 `THIRD_PARTY.md`。