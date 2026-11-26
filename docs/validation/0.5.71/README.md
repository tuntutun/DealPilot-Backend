# 0.5.71 版本与测试记录

## 提交范围

0.5.71 的版本代码已经在远端 `test`。此前直接推送，没有创建对应 MR。本次 MR 补交最终回归日志、最新真机测试记录和交付信息，并更正项目规则：每次改动先提 MR 到 `test`，禁止直接推送。

本次差异只有项目规则和验证材料。下面的代码链接用于追溯已发布改动；这次 MR 不会重复应用这些代码。

同一提交流程也已提交到[算法 MR #15](https://github.com/tuntutun/DealPilot-BaXianAPP-Algorithm/pull/15)和[前端 MR #17](https://github.com/tuntutun/DealPilot-BaXianAPP-Frontend/pull/17)，均以 `test` 为目标。

| 组件 | 已发布到 `test` 的提交 | 本版内容 |
| --- | --- | --- |
| 后端与 Android | [35e34d1](https://github.com/tuntutun/DealPilot-BaXianAPP-Backend/commit/35e34d1d5845be5a13728b742918fd762b69fbc8) | 截图理解、有限只读动作、当前页面复核、最多两次尝试及执行后检查 |
| 后端金额证据修复 | [3b77749](https://github.com/tuntutun/DealPilot-BaXianAPP-Backend/commit/3b77749) | 金额被裁切时保留待核状态，避免重复读取把未知金额变成确定金额 |
| 算法 | [25cdaad](https://github.com/tuntutun/DealPilot-BaXianAPP-Algorithm/commit/25cdaad9642e5fd38501935ca71d0779a187a765) | 通用只读动作契约；包含此前京豆归并与千分位修复 |
| 前端 | [93f079b](https://github.com/tuntutun/DealPilot-BaXianAPP-Frontend/commit/93f079b30e88fc1f32193b32c0dc752cdea32b03) | 沿用已发布版本，本版没有新增前端代码 |

用户确认商品后，允许模型提出查看优惠、展开详情和切换栏目等只读动作。加购、勾选、领取、认证和支付仍由用户操作。未读全的内容保留为待核。旧截图尚未逐页审核时，完整性保持 `partial`。

## 回归与安装

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 后端回归 | 618 项通过 | [完整日志](logs/backend-final.log) |
| Android 单元测试 | 26 个套件、175 项通过，失败、错误、跳过均为 0 | [测试与 lint 日志](logs/native-tests-lint.log)、[套件统计](native-test-counts.json) |
| Android lint | 通过 | 同上 |
| 算法回归 | 88 项通过；整理 MR 时在相同提交补跑并保存日志 | [完整日志](logs/algorithm-final.log) |
| 已发布代码构建 | 成功 | [构建日志](logs/published-build.log) |
| 版本 CI | `completed / success` | [GitHub Actions](https://github.com/tuntutun/DealPilot-BaXianAPP-Backend/actions/runs/45749451625) |
| 手机安装 | `0.5.71-readonly-offers`，versionCode `72` | [版本记录](release.json)、[最新设备摘要](latest-device-summary.json) |

APK SHA-256：`64e1176051271399acba412c05d7d04b4ee7b792048a1d611a28f40db3e0cec3`。安装包由干净的已发布 `test` 构建；三个组件提交已核对。安装包本身未放入 Git 历史。

先前本地交付 JSON 的顶层 `installed_version` 误留为 0.5.70。本次发布记录按实际安装信息和部署接口修正为 0.5.71。早期失败的中间测试日志已由最终 618 项通过的日志覆盖；未发布的京东单品方案不属于本版。

## 最新真机测试

最新任务于 2026-11-26 11:50 至 11:57 执行，12:10 导出（北京时间）。[核查报告](latest-device-findings.md)列出每个结论对应的事件编号；[事件日志](logs/latest-device-events.jsonl)保留原始 726 个事件的编号和时间。

淘宝读取勾选购物车合计 379.00 元，京东为 322.15 元，均为 `verified`。核价范围是用户勾选的购物车；两平台 `target_total_minor=null`，京东商品明细未完整识别。不能据此确认同款、同规格的比价结果。

两平台商品优惠均为 `partial`。京东保存 5 张详情优惠图和 1 张购物车优惠图，三个优惠状态均访问过，已享受优惠仍未读全。淘宝购物车明细疑因结算文字框 1 px 抖动被拒；京东核价经过重新确认才成功。输出还存在页签状态传递不一致、疑似重复优惠和组成金额证据待核。

任务结束后未发现新的购物动作，导出时活动任务为 0。通用截图分支本轮只做了页面检查，没有执行新通用动作；跨品类通用点击能力仍待真机验证。

## 材料处理

设备原始导出含收货位置、其他购物车商品和模型输入。提交的事件日志采用字段白名单，移除这些内容及设备标识、原始截图；每个事件都列出省略的顶层数据字段。回归日志只替换个人本地路径。

模型读取完成和购物车观测事件的原始消息可能含其他商品，已替换为中性状态，并标注 `message_redacted=true`。动作目标文字已省略；错误码、复核布尔值和判断所需的数字坐标保留。

[来源清单](source-manifest.json)记录原始文件与提交文件的 SHA-256，便于核对。截图数量来自保存的证据引用，本次日志整理没有重新目视审核图片，也没有操作购物页面。已知问题按原状记录，本 MR 不宣称完成修复。
