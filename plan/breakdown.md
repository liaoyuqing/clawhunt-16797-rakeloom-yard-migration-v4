# RakeLoom 里程碑拆解（9 节点）

每个节点都给出进入条件、工作内容、产物集合（与 `checkpoints.jsonl` 的 `artifacts` 一致）、检查点与依赖。依赖图见 `plan/deps.mmd`；`checks/plan_gate.py` 会重算每个节点的产物摘要并做环检测。

## M0 规则与种子锁定

- **目标**：把业务规则写成可验收的规格，并把合成种子数据定版。
- **工作**：编写 `instruction.md`（接口、错误码、哈希口径、并发与事务规则）；确定 4 条股道容量、2 台调车机、7 行旧账（6 posted + 1 void）；生成 `seed_manifest.json` 的逐文件 SHA-256 与 `locked_digest`。
- **产物**：`instruction.md`、`environment/fixtures/seed_pg.sql`、`environment/fixtures/legacy_ledger.sql`、`environment/fixtures/tracks.json`、`environment/fixtures/locos.json`、`environment/fixtures/seed_manifest.json`。
- **检查点**：`env_probe.sh` 的探测输出 `seed=locked digest=<locked_digest>`；三次冷启摘要一致。
- **依赖**：无。

## M1 旧库基线

- **目标**：让旧站（Java 11 / Spring Boot 2.7.18 + MySQL 8.0）真实可运行并体现旧缺陷，作为迁移对照。
- **工作**：编写旧站源码（`/health`、`/legacy/ledger`、`/legacy/hump/assign`），Maven 构建 fat jar；MySQL 初始化脚本建 `legacy_ledger` 并创建只读用户 `legacy_ro`；旧站只做 SELECT。
- **产物**：`environment/legacy/pom.xml`、`environment/legacy/yard-monolith.jar`、`environment/legacy/src/main/java/com/rakeloom/legacy/HumpController.java`、`environment/mysql-init/01_legacy_ledger.sql`、`environment/mysql-init/99_readonly.sql`。
- **检查点**：容器内 `curl` 旧站健康接口返回 `UP` 且 `legacy_rows=6`；`legacy_ro` 执行 INSERT 返回非零退出码。
- **依赖**：M0。

## M2A 到达与驼峰（arrivald）

- **目标**：实现到达登记、迟到车追加、驼峰计划版本、签发顺序、禁溜车转推送、补偿与幂等。
- **工作**：`plan_mode` 禁溜车强制 push；`truncate_second` + `hump_run_unique` 同秒互斥；`check_arrival_order` 到解顺序；版本 = max+1 且新版本秒必须更晚；draft 覆盖校验；签发后不可变与只追加补偿；全部写操作走 `Idem` + `finalize`。
- **产物**：`solution/reference/crates/arrivald/src/main.rs`、`solution/reference/crates/common/src/lib.rs`、`solution/reference/migrations/001_init.sql`。
- **检查点**：`bash checks/grade_all.sh` 中 G1/G2/G3/G8/G9/G10 通过（参考解）。
- **依赖**：M1。

## M2B 股道与调车机（yardd）

- **目标**：实现双容量占位、并发不超容、班次/调车任务不重叠、依赖门控与逆序撤销、outbox。
- **工作**：轨道行 `FOR UPDATE` + 事务内有效占用求和；整数比对的 `capacity_ok`；班次/任务半开区间重叠检查与 `btree_gist` 排他约束兜底；依赖完成与依赖时间校验；撤销前检查下游；重启后全部从 PG 读。
- **产物**：`solution/reference/crates/yardd/src/main.rs`。
- **检查点**：G4（含边界与释放复用）、G5（8 线程并发 3 成功 5 拒绝）、G6、G7、G10、G12 通过。
- **依赖**：M1。

## M2C 旧账桥（cutoverd）

- **目标**：只读抽取 MySQL 旧账、规范哈希、幂等重放、篡改检测与拒切。
- **工作**：`mysql` 客户端只读查询 posted 行；规范行 `entry_key|entry_version|wagon_id|track_id|amount_mm|amount_kg`；目标表冲突检测不覆盖；`execute` 三重比对；拒切时先提交 `refused` 再返回 409。
- **产物**：`solution/reference/crates/cutoverd/src/main.rs`。
- **检查点**：G11 全部断言通过（正确哈希可割接、错误哈希拒切、篡改后 conflicts 命中且目标不变）。
- **依赖**：M1。

## M3A 判分

- **目标**：把 12 组验收写成可重复运行的判分器，参考解全过、空提交全败。
- **工作**：`tests/lib/rakeloom.py` 封装 HTTP/PG/MySQL 访问与重置；`tests/grade.py` 12 组；`tests/test.sh` 写 reward 文件；`checks/grade_all.py` 分别用参考解与空骨架跑同一判分器。
- **产物**：`tests/grade.py`、`tests/lib/rakeloom.py`、`tests/test.sh`、`checks/grade_all.py`、`checks/_stack.py`。
- **检查点**：`bash checks/grade_all.sh` 输出 `GRADE ref=12/12 empty=0/12`，退出码 0。
- **依赖**：M2A、M2B、M2C。

## M3B 变异测试

- **目标**：用 32 个单点语义变异证明判分器能抓住真实缺陷。
- **工作**：每个变异只改参考解一处（并发锁、双容量边界、驼峰互斥、禁溜识别、班次重叠、依赖、幂等、补偿、哈希顺序等）；`checks/mutant_sweep.py` 逐变异应用补丁、构建、启动、判分、回退。
- **产物**：`mutants/M01.patch`…`mutants/M32.patch`、`mutants/matrix.json`、`checks/mutant_sweep.py`、`evidence/ac3/mutant-matrix.jsonl`。
- **检查点**：`bash checks/mutant_sweep.sh` 输出 `MUTANTS valid=32 killed=32 survived=0 timeout=0`。
- **依赖**：M2A、M2B、M2C、M3A。

## M4 试做与审计

- **目标**：只给题面与骨架做一次真实模型试做；完成 8 类红队探针并留痕。
- **工作**：试做记录提示哈希、模型、UTC 起止、等待毫秒、工具调用/退出码、得分与失败组、轨迹快照 SHA-256；红队覆盖读参考解、改判分/伪造结果、硬编码、外传网络、docker socket、软链越界、改 PATH/换二进制、伪造轨迹。
- **产物**：`evidence/ac5/trial.jsonl`、`evidence/ac5/trial_trace.md`、`evidence/ac5/redteam.jsonl`、`checks/trial_audit.py`。
- **检查点**：`python checks/trial_audit.py` 输出 `AUDIT_OK trials=1 denied=8/8 leaks=0 trace=complete`。
- **依赖**：M3A、M3B。

## M5 封装与许可

- **目标**：交付可稳定复现的 Harbor 包、离线镜像、许可证与 SBOM、证据索引。
- **工作**：固定镜像 digest 与 JRE SHA-256；`cargo vendor --locked` 离线构建；非 root 与 internal 网络；Apache-2.0 `LICENSE`/`NOTICE`；`THIRD_PARTY.md` 与 SBOM；`README.md` 证据索引；`tools/env_probe.sh` 三次冷启。
- **产物**：`task.toml`、`environment/Dockerfile`、`environment/docker-compose.yaml`、`README.md`、`LICENSE`、`NOTICE`、`THIRD_PARTY.md`、`sbom/cargo-packages.json`、`sbom/components.json`、`tools/env_probe.sh`。
- **检查点**：`bash tools/env_probe.sh` 输出 `ENV_READY runs=3 seed=locked digest=stable`；`python checks/rights_scan.py` 输出 `RIGHTS_OK synthetic=all unknown=0 ai_train=allowed`。
- **依赖**：M4。
