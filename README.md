# EMR MPI Clinical Event Migration Harbor Task

这是一套原创医疗 EMR 大规模迁移与升级专家题。初始工程为 v1 就诊记录中心服务；参考解在不删除旧 API 的前提下加入双写、版本化临床事件、跨院区 MPI、回填、恢复、切换与回滚。

## 目录

- `instruction.md`：作答者任务与全部行为契约。
- `environment/`：故意不完整的初始 FastAPI/SQLAlchemy/SQLite 工程、100,000 条默认固定种子检验结果及关联数据、锁定依赖和 Docker 环境。
- `solution/reference/`、`solution/solve.sh`：独立参考实现与一键应用脚本。
- `tests/`：真实 HTTP、独立 SQLite、50 路并发和进程重启判分，不导入参考解。
- `verify.sh`：依赖安装、判分器完整性检查及 pytest 入口。
- `milestones.md`、`dependency-graph.json`：里程碑、子任务依赖和检查点。
- `trial/`：参考解创建前的模型试做、原始说明和真实失败分数。
- `verification/`：EMPTY、REF、九项变异、100,000 条完整规模、三次干净复跑及交付审计证据。
- `anti-cheat/`：测试独立性、硬编码、外部访问、敏感材料和交付完整性检查。
- `trajectory/`：实际证据文件对应的时间戳、等待时长与 token 可用性记录。
- `LICENSE_SOURCES.md`、`licenses/report.json`：原创来源、数据边界和依赖许可证清单。

## 运行

参考解验证：

```bash
bash solution/solve.sh
bash verify.sh
```

单独运行辅助验证：

```bash
.venv/bin/python scripts/verify_empty.py
.venv/bin/python scripts/run_mutations.py
.venv/bin/python scripts/full_scale_smoke.py
.venv/bin/python scripts/clean_reproduce.py
.venv/bin/python scripts/license_scan.py
.venv/bin/python scripts/audit_package.py
```

测试默认使用 120 条种子以缩短判分时间；`full_scale_smoke.py` 独立启动 100,000 条数据的服务，验证重启幂等，并通过真实 HTTP 完成 100,000 条检验和 100 条医嘱回填。

所有业务数据均为固定规则合成，无真实患者、生产数据、有效凭证、外部医院连接或付费服务。代码 MIT，合成数据 CC0-1.0，授权用于内部评测、AI 训练、分析与改编造题。
