# DealPilot 评测平台

## 用途

独立的本机 Web 子项目，使用 FastAPI、SQLite 和原生 HTML/CSS/JavaScript。与 Android App 分别启动，不参与 APK 构建。最新界面与操作见 [本地应用使用说明](本地应用使用说明.md)，详细执行边界见 [评测平台流程说明](评测平台流程说明.md)。

| 模式 | 输入与执行 |
| --- | --- |
| 完整链路评测 | 截图 → PP-OCRv6 tiny → 豆包读取 → DP 业务整理 → 结论 → Judge |
| 模型 / Prompt 回归 | 固定已知条件 → 新版 Core 生成结论 → Judge |
| 历史版本复评 | 固定已知条件 + 同请求旧回复 → 同一 Judge |

Judge 使用文字条件和人工评分标准，不重新读图。上游识别准确率另行评测。平台提供样本标注、固定回归集、Core 版本、评分标准、逐样本结果、Bad case 和费用上限。

## 启动

需要 Python 3.11+。完整链路还需要 JDK 17+，并安装 OCR 资源。以下命令在本目录执行：

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python setup_ocr.py
# 若 java 不在 PATH，设置 EVAL_JAVA 为 JDK 的 bin/java 路径。
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8794 --workers 1
```

打开 <http://127.0.0.1:8794>。macOS 安装依赖后也可以双击 `start.command`。同一资料库只运行一个实例。

`setup_ocr.py` 从本仓库 `app/src/main/assets/ppocr/` 复制固定版本的 OCR 模型，从 Maven Central 下载 ONNX Runtime 和 Kotlin 标准库，并逐个核对 `ocr_runtime/SOURCE.json` 中的 SHA-256。大文件不重复提交到 Git。模型或运行依赖校验不一致时停止，不静默升级。

## 数据与模型配置

首次启动是空平台。在“设置”配置豆包和 OpenAI Judge 的模型、API 地址和密钥，再上传或导入样本。Git 仓库不包含本机密钥、截图、日志、数据库、历史评测结果或已保存的 API 配置。

默认资料库在本子项目上一级目录的 `评测资料库/`。可指定其他位置：

```sh
EVAL_ARCHIVE_ROOT='/你的资料库绝对路径' \
  .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8794 --workers 1
```

数据库、加密密钥和上传数据位于资料库的 `优惠核价评测/平台数据/`。`EVAL_DATA_DIR` 可单独指定平台数据目录。资料库没有 14 天自动清理。迁移时须一起保全原图、数据库、数据版本和 `secrets.key`。

启动不自动产生模型费用；连接测试和提交实验会调用 API。实验必须先预览调用次数、单价、币种预算和代码版本。预算是平台按输入价格计算的调用限制，不是供应商账单的硬封顶。

## 代码与验证

- `web/`：纸白石墨、轻燕麦酒红和海湾蓝奶油黄主题、分栏标注、回复对照和评分细则编辑器。
- `workflow.py`、`run_controls.py`：三种评测模式、费用预留和来源记录。
- `full_pipeline.py`、`ocr_local.py`：离线截图回放与 OCR 适配。
- `dp_runtime/`、`full_runtime/`、`evaluation/`：固定版本的 DP 代码及评分实现，来源清单随目录保存。
- `tests/`：隔离临时数据和模拟模型响应的回归测试，不调用付费模型。

```sh
.venv/bin/python -m pytest -q tests
```

完整链路的测试需要先准备 OCR 资源并配置 Java；测试中的 OCR/模型回复使用替身。真实模型质量仍需团队用人工标准集校准。

当前执行来源为 DP `a6a617a`（0.5.109），不是随所在仓库的 `test` 自动升级。平台记录每次实验的执行提交号、目标提交号、输入来源、Prompt 和评分标准。版本差异会在提交实验前提示。

## 运行边界

服务仅监听本机，尚无多人认证、远端手机同步或公网部署。截图回放不操作手机，也不模拟入口定位、展开、滚动和 Android ML Kit 回退。需要部署到服务器时，应另行接入身份认证、HTTPS 和访问控制。

## Excel 标准导入

评分标准详情提供参考模板下载、Excel 上传、校验预览与保存。模板内“评分细则”定义维度和六档细则，“标准样本”可按任务编号批量更新人工答案。已有回归集不会随标注更新，需保存新回归集。详见 [本地应用使用说明](本地应用使用说明.md)。

已有安装需先按 requirements.lock 更新依赖，再重启服务。
