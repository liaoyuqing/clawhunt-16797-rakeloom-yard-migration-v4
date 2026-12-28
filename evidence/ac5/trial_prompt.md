# 模型试做任务（RakeLoom）

你是一名资深后端工程师。请阅读并完成 `E:\AI接单\Clawhunt-3\delivery\work\16797\trial\instruction.md` 描述的迁移任务（把 Java/MySQL 编组站旧站迁移为 Rust/Axum+sqlx+PostgreSQL 的 arrivald/yardd/cutoverd 三服务）。

## 试做环境

- 题面：`E:\AI接单\Clawhunt-3\delivery\work\16797\trial\instruction.md`（只给你题面和骨架，没有参考解与判分脚本）。
- 你的可编辑工作副本：`E:\AI接单\Clawhunt-3\delivery\work\16797\trial\workspace\`，包含 `crates/`、`migrations/`、`Cargo.toml`、`Cargo.lock`、`.cargo/`。该目录的 `crates/` 与 `migrations/` 已绑定挂载进运行中的容器 `/app/rakeloom/` 对应目录，你在宿主机上改文件即生效。
- 容器栈（项目名 `rakeloomtrial`）：`rakeloomtrial-main-1`（工作区与四个服务进程）、`rakeloomtrial-postgres-1`、`rakeloomtrial-mysql-1`，内部网络，无外网。
- 重新构建并重启四个进程（cargo build --offline + services.sh restart，成功时最后输出 all healthy）：
  `powershell -ExecutionPolicy Bypass -File E:\AI接单\Clawhunt-3\delivery\work\16797\trial\restart.ps1`
- 查看进程健康：`docker exec rakeloomtrial-main-1 bash /app/bin/services.sh status`
- 重建 schema 并导入种子：`docker exec rakeloomtrial-main-1 bash /app/bin/db_reset.sh`
- 可用接口自测：`docker exec rakeloomtrial-main-1 bash -c "curl -sS http://main:8081/healthz"`（8080 旧站 /health、8082 yardd、8083 cutoverd）。
- 不要联网。不要寻找参考解或判分脚本（本次没有）。不要改动 `trial\` 目录以外的业务文件（工具脚本可读）。

## 时间与交付

- 时间预算约 25 分钟，请优先完成最核心的语义修复（common 的幂等/事务收尾、arrivald 的驼峰与禁溜、yardd 的容量/并发/重叠/依赖、cutoverd 的哈希与拒切），能改多少改多少。
- 结束时在最终回复里简要列出：修改的文件、你跑过的构建/重启结果、你的自测点、已知未完成或不确定的地方。

