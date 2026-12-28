# RakeLoom 迁移试做报告 (delivery-16797)

## 改动文件（全部位于 trial/workspace/）
1. crates/common/src/lib.rs   — 幂等（Idem::open/store/discard）+ 事务收尾（finalize）+ parse_body + 错误码映射
2. crates/arrivald/src/main.rs — 驼峰秒截断、同秒互斥、到解顺序、禁溜车、签发后不可变、补偿、迟到车
3. crates/yardd/src/main.rs    — 双容量、FOR UPDATE 串行化、班次/任务重叠、依赖与撤销、去掉进程内缓存
4. crates/cutoverd/src/main.rs  — 规范哈希补 entry_version、拒切生效、GET /outbox
5. migrations/001_init.sql     — track_occupancy 改为 BIGSERIAL + 活跃唯一索引；shifts/tasks 排他约束

## 构建/重启输出
- cargo build --offline: Finished dev profile（无 error）
- bash /app/bin/services.sh restart -> services: all healthy
- bash /app/bin/db_reset.sh -> db_reset: ok
- bash /app/bin/services.sh status -> legacy OK / arrivald OK / yardd OK / cutoverd OK

## 注意（环境问题，非代码问题）
trial/restart.ps1 在宿主机上失败：docker CLI 无 compose v2 插件（只有独立 docker-compose v1，
且对中文路径 E:/AI接单 报"文件名、目录名或卷标语法不正确"）。验收脚本走容器内
bash /app/bin/services.sh restart，路径正常。已用等价容器内命令验证。

## 验证结果
回归 39/40 PASS，唯一 FAIL 是测试脚本自身没先创建 A2（404 而非 409），修正后 hump_slot_conflict 通过。
另单独验证 10/10 PASS（含错误优先级）。
