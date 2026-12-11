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

- `web/`：纸白石墨、柔灰燕麦和极夜纯黑三套主题、分栏标注、回复对照和评分细则编辑器。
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

默认只允许本机访问。部署到服务器时用飞书登录做身份认证（见下节），仍没有远端手机同步。截图回放不操作手机，也不模拟入口定位、展开、滚动和 Android ML Kit 回退。

## 服务器部署（飞书登录）

设置 `EVAL_AUTH=feishu` 后进入服务器模式：

- 所有页面和接口都要先用飞书企业账号登录。只接受 `FEISHU_TENANT_KEY` 指定企业的成员，会话为签名 Cookie（默认 12 小时）。
- 只接受 `EVAL_PUBLIC_ORIGIN` 的主机和端口；`/healthz` 供本机探活，不需要登录。
- `EVAL_KEYS_FROM_ENV=1` 时，设置页不保存密钥明文，只填 `env:EVAL_KEY_名称`。密钥值写在服务器环境变量里，Git 仓库和数据库都不含密钥。
- 设置 `EVAL_MODELS_FILE` 后，被测模型和 Judge 由该 JSON 文件提供（格式见 `deploy/models.example.json`），启动时写入数据库；页面上不再显示「模型连接与本机设置」，也不能新增或修改连接。

飞书应用要求：企业自建应用；在「安全设置 → 重定向 URL」加 `EVAL_PUBLIC_ORIGIN` + `/auth/feishu/callback`；可用范围决定哪些成员能登录；不需要额外 API 权限。

`deploy/` 目录：

| 文件 | 放到服务器 |
| --- | --- |
| `dealpilot-eval.service` | `/etc/systemd/system/`，以 `dealeval` 用户运行，数据在 `/var/lib/dealpilot-eval/` |
| `nginx-dealpilot-eval.conf` | `/etc/nginx/conf.d/`，8444 端口 TLS 反代到 127.0.0.1:8794 |
| `env.example` | 按此写 `/etc/dealpilot-eval/env`（root 600） |
| `models.example.json` | 按此写 `/etc/dealpilot-eval/models.json` |
| `dealpilot-eval-phone-export.{service,timer}` | `/etc/systemd/system/`，`systemctl enable --now dealpilot-eval-phone-export.timer` |
| `release.sh` | `/usr/local/sbin/dealpilot-eval-release`（自动部署执行的是服务器上这份，改了脚本要手动重新安装） |

服务器需要 `openjdk-17-jre-headless`、`python3-venv`。### 真机任务同步

真机任务会自动进评测语料：

- `phone_sync.py` 由 `dealpilot-eval-phone-export.timer` 每 5 分钟以 root 运行一次。它只读手机服务端的设备数据（`/var/lib/dealpilot/devices/<设备>/mobile-data/tasks`），以及上传到 `/var/lib/dealpilot-eval/phone-history/<标签>/tasks` 的手机本地旧历史，把已结束的任务导出到资料库 `cases/phone/<来源>/<任务>/`。导出内容：
  - 只保留模型读过的优惠页、购物车或结算页截图；
  - 结论输入和原回复放在 `originals/`。
- 已结束的任务包括：完成、报错、取消，以及超过 24 小时没有更新的未结束任务。
- 平台设了 `EVAL_PHONE_SYNC=1` 时，每 5 分钟把导出的任务建成案例，「样本与标注」里也有「同步真机任务」按钮。
  - 结论输入和原回复会自动配成「真实日志 · 未标注」样本。
  - 失败、取消、未结束的任务在标题前标注状态。
  - 手机任务有变化时会刷新草稿案例；已审核的案例不改。
- 导出旧历史：可调试包可以用 `adb exec-out run-as com.dealpilot.mobile tar -cf - files/mobile-data/tasks` 取出，解到上面的 `phone-history/<标签>/` 目录。

推到 `test` 且改动 `eval-platform/` 时，`.github/workflows/eval-platform.yml` 自动部署：沿用手机服务端的部署密钥，但登录服务器上的 `evaldeploy` 账号，它的强制命令只能执行 `sudo /usr/local/sbin/dealpilot-eval-release <提交>`。Actions 页面也可以手动重新部署 test 上的任意提交。手动发布时在 Backend 仓库根目录执行：

```sh
c=$(git rev-parse --short HEAD)
git archive --format=tar.gz HEAD eval-platform app/src/main/assets/ppocr \
  | ssh root@服务器 "dealpilot-eval-release $c"
```

发布脚本会安装依赖（默认走清华 PyPI 镜像；火山镜像缺部分锁定版本）、校验 OCR 资源（OCR jar 和模型缓存在 `/opt/dealpilot-eval/cache/`，每次仍逐个核对哈希；自动部署平时只传 `eval-platform/`，模型有变化时才带上 `app/src/main/assets/ppocr`）、跑全量测试，然后切换版本、重启服务，并在 30 秒内检查健康状态；检查不通过就回滚，只保留最近 5 个版本。

## Excel 标准导入

评分标准详情提供参考模板下载、Excel 上传、校验预览与保存。模板内“评分细则”定义维度和六档细则，“标准样本”可按任务编号批量更新人工答案。已有回归集不会随标注更新，需保存新回归集。详见 [本地应用使用说明](本地应用使用说明.md)。

已有安装需先按 requirements.lock 更新依赖，再重启服务。
