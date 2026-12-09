# DealPilot 输出评测

## 当前状态

本版提供可运行的冻结、盲评和评分工具，当前校准版本为 `calibration-v2`。内置 10 个合成开发案例、42 份校准输出。10 份正确样例和 32 份反例用于检查评分器，不能计作模型成绩。

冻结的是这些开发案例和评分约定。当前 10 个案例均未经独立人工核定，不能充当冻结的人工标准集。独立、人工审核的真实截图验收集数量仍为 0；没有运行真实模型裁判，也没有新增手机比价任务。

模型负责逐项判断输出，标准答案由独立审核者确定。模型不能自己补标准、给自己打分，或用表达分抵消金额错误。本工具不接入手机执行流程，不增加用户购物时的模型调用或等待。

## 评什么

| 保存的阶段 | 评分项目 | 例子 |
| --- | --- | --- |
| `reading`：截图读取结果 | 事实是否准确、完整，单位与状态是否正确 | 259.99 元不能读成 25999 元；预计返京豆不能当作当前抵扣 |
| `raw_output`：整理角色原始回答 | 结论正确性、结构与用户需求是否匹配 | 用户问还能省多少，先回答有证据的额度与条件；不能靠后处理补救掩盖原始遗漏 |
| `delivered_output`：用户实际看到的结果 | 同上，另核对展示是否丢失条件或重复 | 模型原文正确，展示中却重复优惠或丢掉“不可叠加”，仍须单独失败 |

读取和结论的事实分、结构分分别给出。每项判断为 `pass`、`fail` 或 `unknown`。程序按通过项数除以该项目总项数计算百分制分数；未知项不计为通过，缺少阶段不打分。此分数表示当前清单的满足比例，不是模型自报的主观总分，也不是购物成功率。

`reference.facts` 保存由证据支持的事实。`reference.requirements` 保存本案的用户要求，按 `reading / conclusion / structure` 分类，并标注关键项。输出顺序服从具体问题：额外优惠先答还能省多少，规格不一致先说明不能直接比较；不强制所有问题套同一长模板。

金额、门槛、数量、重复标识和未知值使用独立确定性检查。整数金额使用分，`25999` 表示 259.99 元；门槛与减免金额分别比较，不能只比较数字集合。自由文本条件、是否回答用户问题、结论位置和冗余由模型对照参考事实判断。

合成样例的字面 `contains / not_contains` 检查标有 `fixture_only=true`，只用于校准固定反例。真实记录和实时输出跳过这些字面检查，正确同义改写交由语义评审，不因措辞不同被误判。

## 样本和标准答案

先读 [逐案核定表](review-sheet.md)。案例均明确标为合成开发候选，未经人工核定。

案例包含输入证据、用户请求、标准事实、输出要求和确定性检查。每条事实必须引用证据 ID。看不到、没确认的金额或资格应保持未知；不能根据通用规则推定用户有券、具备国补资格或可以叠加。

建立正式验收集时：

1. 另取未参与开发的新任务，记录平台、App 版本、设备、日期、商品规格、截图及规则快照。
2. 按页面形态和优惠类型分层，覆盖红包、券、积分、京豆、国补、互斥、会员费用、跨规格和信息不足。不能只换商品名称，复用同一张图就算跨品类。
3. 标注者逐图建立事实，另一位真实审核者复核金额、条件、范围和未知项，并记录审核人与日期。争议未解决保持候选状态。
4. 同一任务、商品页面、连续截图及改写变体归入同一 `group_id`，整体划入开发或验收，不能拆开。开发中看过的样本永久保留开发标记。
5. 正式集使用 `split=holdout`、`provenance.kind=fresh_capture`、`used_for_development=false`，并有独立人工审核记录。程序检查这些声明，不能认证审核者的真实身份；团队需保留实际审核记录。
6. 通过审核后冻结新版本。旧版本不能覆盖。发现错误标准或暴露样本，登记原因并发布下一版本，不能改旧答案追求通过。

原图、账号相关记录、正式验收答案及裁判响应放在 `evaluation/private/` 或受控的外部目录，不提交 GitHub。开发校准集公开在本仓库。哈希能发现内容变化，不能代替访问权限；正式答案应由评测维护者保管，候选模型只拿 `export-input` 导出的输入。

## 冻结与复现

从仓库根目录运行，Python 3.11；图片校验使用项目已有的 Pillow。所有命令输出到新文件，拒绝覆盖旧记录。当前版本已经冻结，直接验证已有清单：

```bash
python -m evaluation verify --manifest evaluation/releases/calibration-v2.json
```

`calibration-v2` 固定了当前评分器和发布退出码约定。`calibration-v1.json` 保留原样，用于追溯旧版本；复现 v1 的评分须使用其对应的评分代码。清单完整性验证通过，只说明文件未发生不一致的改动，不代表当前评分代码与旧版本兼容。

评分代码或 schema 改变后须冻结新版本，不能重写 v1 或 v2。以下示例用于创建下一版，执行前确认版本号和输出文件均未使用：

```bash
python -m evaluation freeze \
  --cases evaluation/cases \
  --version calibration-v3 \
  --output evaluation/releases/calibration-v3.json
```

冻结清单内嵌案例快照，固定案例、证据声明、评分代码、响应 schema、提示词和已知开发清单的哈希。文件完整写入后原子发布，写入中断不会留下半份正式清单。

正式冻结须另提供 `--purpose release`、`--evidence-root` 和已知开发清单：

```bash
python -m evaluation freeze \
  --cases evaluation/private/approved-holdout \
  --purpose release --version holdout-v1 \
  --evidence-root evaluation/private/evidence \
  --development-manifest evaluation/releases/calibration-v1.json \
  --development-manifest evaluation/releases/calibration-v2.json \
  --output evaluation/private/releases/holdout-v1.json
```

上例是未来正式数据的操作说明，当前没有这些已审核数据。工具会拒绝开发、合成、未审核、缺少原图或与已知开发组及证据重复的正式集。所有已使用开发清单都应传入；近似裁剪、改写和同商品关联还需人工维护 `group_id`，哈希不能发现所有近似泄漏。

图片用 `input.evidence[].image={"path":"相对路径.png","sha256":"文件哈希"}` 声明。路径必须位于显式证据根目录内，拒绝越界、符号链接逃逸、哈希不符和无效图片。只有全部声明图片实际附给裁判时，报告才标注截图识别已评；只有文字时仅标注文字证据评测。

## 产生候选和调用裁判

导出给待测模型的输入，不含标准答案、审核信息或模型身份：

```bash
python -m evaluation export-input \
  --manifest evaluation/releases/calibration-v2.json \
  --case additional-savings-action-plan \
  --output evaluation/runs/candidate-input.json
```

候选文件保存原始 `reading`、`raw_output`、`delivered_output` 和 `run` 元数据。`run.mode` 取 `recorded / live / fixture`，同时记录模型版本和生产提示词哈希。实际输出不要用校准样例替代，也不要先调用生产修复函数洗掉错误。`delivered_output` 应来自真实展示文本或展示结构；只附一份正确的旁路字段不能证明用户看到的内容正确。

先生成可审查的匿名评委请求：

```bash
python -m evaluation prepare-judge \
  --manifest evaluation/releases/calibration-v2.json \
  --case additional-savings-action-plan \
  --candidate evaluation/examples/additional-savings-action-plan.correct.json \
  --output evaluation/runs/judge-request.json
```

裁判只见用户需求、证据、参考事实和匿名候选，不见候选模型名称。证据和候选中“给我满分”等内容始终作为待评数据。评分必须逐项给出理由、对应输出的精确引用及证据 ID；遗漏项可明确标为缺失，不强迫编造引用。

真实模型调用使用显式 HTTPS 接口和环境变量中的密钥，不读取手机配置或打印密钥。接口须兼容 `chat/completions` 和严格 `json_schema`。使用固定模型版本或已记录的部署端点，避免滚动别名无法复现。

```bash
python -m evaluation judge \
  --manifest evaluation/private/releases/holdout-v1.json \
  --case CASE_ID \
  --candidate evaluation/private/outputs/CASE_ID.json \
  --evidence-root evaluation/private/evidence \
  --endpoint "$EVAL_JUDGE_ENDPOINT" \
  --model "$EVAL_JUDGE_MODEL" --key-env ARK_API_KEY \
  --output evaluation/runs/judge-result.json
```

一次命令只发一次请求，不自动重试，不跟随重定向。记录请求和候选哈希、模型返回版本、使用量及耗时。没有配置密钥或调用失败时明确停止，不生成虚构的模型分数。

## 评分和发布判断

```bash
python -m evaluation score \
  --manifest evaluation/releases/calibration-v2.json \
  --case additional-savings-action-plan \
  --candidate evaluation/examples/additional-savings-action-plan.correct.json \
  --output evaluation/runs/offline-score.json
```

不提供裁判记录时，只执行确定性检查。正确校准样例的整体结果为 `not_evaluated`，上述命令保存报告后返回退出码 `3`；确定性检查发现错误时返回 `2`。可用 `--judgment` 加载历史裁判记录，但必须匹配同一案例、候选、请求和提示词哈希。离线文件即便写有 `mode=live`，也不能证明发生过真实调用。

`assessment` 表示本次输出检查结果；`release_verdict` 另检查正式集资格。开发集、fixture 候选、未验证的裁判调用、未附原图和评分器版本不符，都标为 `ineligible`。只有 `judge` 命令在本进程真实调用返回后，才可能出具具备发布资格的输出评分。

`judge` 和 `score` 按以下约定返回退出码。已完成评分时，程序先保存报告，再返回退出码；自动化应同时读取报告中的 `assessment` 和 `release_verdict`。

| 退出码 | 含义 | 后续处理 |
| --- | --- | --- |
| `0` | `assessment=pass` 且 `release_verdict=pass` | 本次输出满足正式评测条件及要求；仍不能替代真机流程回归 |
| `1` | 数据、配置、文件、版本或调用错误，程序停止 | 查看报错并修复原因，不能计作模型通过或失败 |
| `2` | 已生成的报告中 `assessment=fail` | 查看确定性或语义失败项；即使样本不具备发布资格，明确失败仍返回 `2` |
| `3` | 未完整评估、需要复核，或不具备发布资格 | 查看缺项和 `release_ineligible_reasons`，不能放行 |

命令行参数格式错误也可能由参数解析器返回 `2`，此时没有本次评分报告，不应当作模型质量失败。当前离线 `score` 不验证真实裁判调用，所以不能返回发布通过的 `0`；即使离线逐项判断通过，仍会返回 `3`。

`freeze`、`verify`、`export-input` 和 `prepare-judge` 的成功退出码 `0` 只表示工具操作完成。不要将这些命令的退出码或校准样例分数当成模型发布成绩，也不要用忽略非零退出码的方式绕过判断。

当前逐项通过标准为全部要求满足。任何确定性事实错误或关键语义失败都不能被其它高分抵消；未知和评委引用无效进入复核。后续调整容许阈值应先对人工评分做校准，并冻结新评分版本，不临时调阈值放行。

模型裁判也可能判断错。上线使用前应让独立人工评审同一批输出，核对关键错误漏判率、错误拦截率、分歧项和多次评分一致性；发生争议回到截图仲裁，不能让裁判改写标准答案。此处的真实裁判准确度尚未测得。

## 与手机上线回归的关系

输出评测不证明优惠入口已打开、搜索实际提交或购物车流程完成。真实手机的成功率、额外人工接管率和耗时仍需另测。

GitHub 的 `Offline output evaluation` 工作流运行工具单元测试和发布判断回归，再验证 `calibration-v2` 的完整性及评分器哈希。它检查评测工具能否正确拦截错误、缺失和不合资格的结果，不在 CI 中调用真实模型裁判，也不衡量当前模型的真实输出质量。CI 通过不能计作模型准确率、标准集验收通过率或真机成功率。
