# 第三方组件、来源与授权（AC6）

本任务包原创部分（题面、旧站源码、Rust 三服务与参考解、判分/变异/审计脚本、计划、证据、合成种子数据、文档）按 **Apache-2.0** 授权，允许用于 AI 模型训练与评测、改写加工与再分发（见 `LICENSE`、`NOTICE`）。以下组件为运行时/构建期依赖，各自保留原许可，本项目未修改其源码，仅以原始发行物或包管理器安装形式使用。

## 容器与运行时

| 组件 | 版本 | 许可 | 来源 | 固定方式 / 哈希 |
| --- | --- | --- | --- | --- |
| Rust 工具链（`rust:1.80-bookworm` 镜像） | 1.80.1 | MIT OR Apache-2.0 | https://hub.docker.com/_/rust | 镜像 digest `sha256:d22d8938f0403ee31c118b5bf2162b883313dd7f387f859d9f2accd7c884c385` |
| Eclipse Temurin (OpenJDK 11) JRE | 11.0.33.1+1 | GPL-2.0 WITH Classpath-exception-2.0 | https://github.com/adoptium/temurin11-binaries/releases/tag/jdk-11.0.33.1%2B1 | 压缩包 SHA-256 `e32167b352a56497b0ac401409321c00948e0a4131d9d1f92abf0f901e7bf62d`；Dockerfile 内 `sha256sum -c` |
| PostgreSQL | 16.10（Debian bookworm 镜像） | PostgreSQL License | https://hub.docker.com/_/postgres | 镜像 digest `sha256:38471f330eb885e04de130b768d6db4e10469e2311879c7e5c699f6d2d8a1c74` |
| MySQL Community Server | 8.0（官方镜像） | GPL-2.0（独立容器，不并入原创许可） | https://hub.docker.com/_/mysql | 镜像 digest `sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b` |
| psql 客户端 / mysql 客户端 / python3 / curl / procps | Debian bookworm 仓库随镜像解析版本 | PostgreSQL License / GPL-2.0 / PSF-2.0 / MIT / GPL-2.0 | Debian bookworm apt | 由 `environment/Dockerfile` 的 apt 安装，版本随基础镜像构建时解析 |

## 旧站（Java 11 / Spring Boot 2.7.18，fat jar 内 32 个依赖）

`environment/legacy/yard-monolith.jar` 由 `environment/legacy/pom.xml` 在 Maven 3.9.11 + JDK 17（`--release 11`）下构建，依赖来自 Maven Central；逐 jar 的版本与许可见 `sbom/legacy-java.json`。主要组件：

- Spring Boot 2.7.18、Spring Framework 5.3.31、Tomcat Embed 9.0.83、Jackson 2.13.5、Log4j API 2.17.2、SnakeYAML 1.30：Apache-2.0；
- HikariCP 4.0.3：Apache-2.0；
- Logback 1.2.12：EPL-1.0 OR LGPL-2.1-only；SLF4J 1.7.36 / jul-to-slf4j：MIT；
- mysql-connector-j 8.0.33：GPL-2.0 WITH Universal-FOSS-exception-1.0；
- jakarta.annotation-api 1.3.5：EPL-2.0 OR GPL-2.0 WITH Classpath-exception-2.0。

旧站只被当作迁移前的行为对照与只读旧账读取者；它不接收真实数据，也不对外提供服务端口以外的能力。

## Rust 依赖（Cargo.lock 锁定）

直接依赖：axum 0.7.5、tokio 1.39.2、serde 1.0、serde_json 1.0、sqlx 0.7.4（`runtime-tokio`、`postgres`、`chrono`、`json`，无 TLS）、chrono 0.4.38、sha2 0.10.8、hex 0.4.3；全部由 `Cargo.lock` 固定精确版本，`cargo vendor --locked` 后在镜像内离线构建。完整传递依赖（名称、版本、许可、checksum）见 `sbom/cargo-packages.json`，由 `cargo metadata --offline` 生成；许可证未知的包数量为 0（`checks/rights_scan.py` 复核）。

说明：为兼容 Rust 1.80 的 edition 支持，锁定把 `home` 固定为 0.5.9、`url` 固定为 2.4.1（及其兼容的 `idna` 0.4 系列），并把 `base64ct` 等传递依赖固定在 edition-2021 版本；具体版本以 `Cargo.lock` 与 SBOM 为准。

## 合成数据与来源声明

- 站场（4 条股道 T1–T4）、调车机（L1/L2）、旧账（LG-0001…LG-0007，6 posted + 1 void）与所有测试内构造的车次/车号/时间戳均为本项目原创合成，无真实铁路数据、无真实车号体系映射、无人员姓名、联系方式、身份信息或位置轨迹。
- 旧账中的 `amount_mm/amount_kg` 等在测试中被灰盒校验，用作业务断言输入，不来自任何真实系统导出。
- 测试里出现的口令（PostgreSQL/MySQL）都是仅用于本地验收容器的合成开发口令，不是任何线上系统的有效凭证；仓库不包含、也不需要任何平台密钥。

## 授权口径（AI 训练 / 评测 / 改写 / 再分发）

- 原创内容：Apache-2.0 明确允许复制、修改、再分发与用于模型训练/评测；再分发时保留 `LICENSE`、`NOTICE` 与本说明即可。
- 第三方组件：保留各自许可（多为 MIT/Apache-2.0/BSD 类宽松许可；MySQL 客户端与 Temurin 的 GPL 许可按其条款以独立可执行/容器形式使用，未并入原创代码）；本项目未对第三方源码做修改。
- 如再分发镜像，请连同 `sbom/components.json` 与 `sbom/legacy-java.json` 一起保留版本、许可与来源信息。

## 未使用 / 不包含

- 未使用任何真实工业数据、客户资料、内部文档或未授权第三方素材；
- 未引用任何 Harbor 官方代码；`task.toml` 字段依据公开的 Harbor 任务规范（https://docs.harborframework.com/tasks/configuration）手写；
- 不包含生产部署配置、信号联锁、实车控制或监管认证相关内容。
