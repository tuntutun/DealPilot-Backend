# 任务证据保留与 Trace 回放

0.5.101 提供任务证据保留接口、私有 Trace 导出接口，以及现有 `replay_role.py` 的冻结模式。入口面向开发和采样人员，当前没有新增手机页面按钮。

## 保留和导出

先从本机服务的 `/api/tasks?archived=all` 选择任务，向 `/api/tasks/TASK_ID/evidence-retention` 发送 JSON：

```http
POST /api/tasks/TASK_ID/evidence-retention
Content-Type: application/json

{"retained": true}
```

保留标记写入任务数据库，重启后仍然有效。14 天自动清理跳过该任务。设置为 `false` 恢复原来的清理规则，标记变更不会重置任务时间。用户主动删除截图或任务仍然生效。已删除的原图无法恢复。

随后下载 `GET /api/tasks/TASK_ID/trace`，保存到受控的 `evaluation/private/trace-TASK_ID.zip`。手机接口沿用本机服务的访问限制，访问时须使用实际服务端口。运行中、排队中或仍有后台读取的任务返回 `409 trace_unavailable`；等待任务结束或暂停且后台工作完成后重试。导出不自动解除保留标记。

包内保存任务快照、完整事件、任务目录下的图片、JSON 和文本记录。模型调用的输入、回答、提示词和 schema 随包保留。清单记录各文件的 SHA-256、大小、各次调用的冻结回答可用性和原图回放准备状态。`export_deployment` 表示导出时的服务版本，不能作为历史采样版本的证明；历史版本信息以任务自身记录为准。

包内的任务绝对路径改写为可迁移引用。导入会校验文件清单、大小和哈希，再放入新的临时目录。拒绝路径越界、重复条目、清单外文件、符号链接来源和过大的包。未压缩证据上限为 128 MiB。缺失原图会标记为不能真调回放，已有文字记录仍可导出。

**包内包含未经脱敏的原图和任务文字，只能私有保存。** 不提交 GitHub。对外分享前，应另制副本并人工核对图片、OCR、提示词和任务文字中的个人信息。脱敏后须重新生成清单，不能修改已冻结包或把旧哈希用于新图片。仓库忽略 `evaluation/private/`、`traces/` 和 `trace-*.zip`。

## 冻结模式

从清单的 `requests` 中选择 `REQUEST_ID`，在仓库根目录执行：

```bash
python kernel/DealPilot-Backend/replay_role.py TASK_ID REQUEST_ID \
  --trace evaluation/private/trace-TASK_ID.zip
```

默认读取保存的 `answer-*.json` 或 `output-*.json`，不创建模型引擎，不调用网络，不控制手机。缺失回答或存在歧义时停止，不能用空对象冒充成功。缺失原图时仍可读取冻结回答，但这不代表截图识别通过。

此模式提供后续确定性处理的原始回答，本版没有自动生成三阶段评测候选，也没有生成标准答案。完整三阶段转换仍需分别接入读取结果、整理角色原文和真实页面展示。不能把 `mobile-model.js` 的转换结构当作用户实际看到的文案。

## 抽样调用模型

仅在需要重新测角色时显式启用：

```bash
python kernel/DealPilot-Backend/replay_role.py TASK_ID REQUEST_ID \
  --trace evaluation/private/trace-TASK_ID.zip \
  --mode live --model MODEL \
  --data-dir evaluation/private/replay-data \
  --library-dir evaluation/private/replay-library
```

调用复用原有 `AgentEngine`、`prepare_replay` 和 `replay`，使用当前配置的模型、算法及经验。真实调用可能收费，输出可能变化。它不保证复现历史模型，也不代表手机流程验收。旧的仅传 `--model` 命令需补 `--mode live`；默认模式不再隐式调用模型。特殊子任务若没有兼容的角色输入，会在清单中标为无法准备，不能静默套用另一个角色。

## 验证范围

Python 测试覆盖跨目录迁移、原图字节保留、冻结模式零模型调用、损坏包拒绝、后台任务导出冲突，以及保留标记重启生效和主动删除优先。

前端结果展示继续使用锁定版本的 `npm run check`，包含语法、单元测试和浏览器冒烟。真实截图标准集仍需人工核定；用于调裁判的校准样本与独立保留集分开。该版本没有运行真实模型裁判，也没有收集新的真机样本。
