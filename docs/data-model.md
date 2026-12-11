# 数据模型与口径

## SQLite 表

| 表 | 用途与关键字段 |
|---|---|
| schema_version | 数据库版本，当前1；未来迁移需显式版本脚本 |
| fetches | 每次请求的provider、URL、fetched_at、HTTP status、error、原文SHA256、raw_path、provider_as_of、is_mock |
| observations | 不可变规范化记录：kind、code、provider、logical_key、JSON payload、sha256、first_seen_at、raw_id |
| imports | 原Excel哈希、文件名、导入时间、账户日期、归档路径、全部缓存值/公式以及规范化持仓 |
| runs | 手动/定时采集开始结束时间、状态、成功/错误列表、唯一schedule_key |

观测去重键为(kind,code,provider,logical_key,sha256)。同一天同一来源修订值生成新版本，不覆盖旧值；相同值重复下载不会改写首次取得时间。原始响应即使被拒绝规范化也保留。SQL查询使用参数绑定。

## observations.kind

| 类型 | logical_key | payload内容 |
|---|---|---|
| profile | profile | 基金代码、名称、指数、交易所、份额币种、管理人、费用分项和原始来源 |
| daily_price | 交易日 | CNY未复权open/high/low/close（供应方可得部分）、volume_lots、adjustment、quality、source_url |
| live_quote | 含时区行情时间 | price、price_time、basis=last_trade、currency；IOPV未验证则null |
| close_quote | 交易日 | 独立的正式收盘价、market_price_time、IOPV及其时点、质量标记 |
| nav | 估值日 | 单位净值、currency、published_at、provider_observed_at、authority、source_url |
| premium_source | 交易日 | 供应方原始历史折溢价字段，留作审核；展示指标重新由对应日期的价格/NAV计算 |
| subscription | current | 按action/channel分开的规则与限额、单位、期间、生效日期、公告来源；变更按版本追加 |
| event | 供应方公告ID | published_at、detected_at、effective_at、backfill、公告原文链接 |
| fx | 参考汇率日期 | 1单位base对应多少CNY、ECB参考交叉汇率口径 |
| index | 观察日期 | 指数level、currency、return_type=gross_total_return、source_url |

缺失值为null。数据库中比例使用小数；Lens原始`*_pct`是百分点，不能直接写成Excel百分比。最新成交价不能自动称为收盘价。累计净值不直接当作分红再投资总回报。

## 时间与无未来数据

- `date/nav_valuation_date`：经济事件/估值日期。
- `published_at`：仅保存来源明确给出的官方披露时间，否则null。只有公告日期时也不可自行造出当天00:00可交易的假设。
- `provider_observed_at`：供应方首次看到该值的时间，不能替代官方披露时间。
- `fetches.fetched_at`：本次HTTP响应被本地保存的UTC时间。
- `first_seen_at`：本地首次取得该规范化版本的UTC时间。查询cutoff时严格限制`first_seen_at<=cutoff`。

日后使用供应方历史首次观察时间进行回测，需先核验供应方版本留存、修订和历史回填规则。MVP采用本地首次取得的保守边界，因此现在回补的两年历史可作事后描述，不能直接声称可执行历史策略。

## 溢价

1. 同日NAV溢价：`close[d] / nav[d] - 1`。必须同日期、同币种；缺一天就缺一条，不能前填。QDII NAV反映海外估值时点，与中国收盘存在时差；这项是事后描述，不是可交易实时折溢价。
2. 收盘IOPV溢价：同快照收盘价与IOPV时点相同、数值为正、质量状态fresh、无冲突/停牌后才计算。字段显示明确带收盘日期。
3. 最新成交价：单列timestamp。未经验证的盘中IOPV不与它拼接。
4. 历史IOPV如果只有日期没有可靠时点，保留来源原值供研究，不伪造15:00时间戳。

## 账户与报表

账户历史属于用户数据，与公开市场数据分离。首次启动可展示虚构配置中的示例资产。实际账户日期由用户确认。旧表空持仓是未知或备选。货基作为已确认的现金类余额。仅更新现金时，记录沿用持仓估值，并保留原持仓的确认日期。每月操作使用已确认的现金和份额，根据有效行情重新估算持仓和配置缺口。行情缺失或过期的持仓以确认市值计入计划估算。旧的月度预算记录保留在数据库，计划读取独立保存的行情口径。

`build_report`返回六个section，每个含统一columns(type/label/key)、rows与口径note。网页使用该结构渲染，Excel读取完全同一快照。导出结果为值快照，计算由Python拥有；旧表原公式仍在原件/归档中。服务端保留最近8份页面快照，以report_id导出；过期快照返回404并要求刷新，避免导出别的时点。

## 当前边界

未实现公司行为对复权收益的完整处理、完整交易日历、指数/FX历史发布时间、交易流水、TWR/XIRR、撮合与手续费模型、低溢价窗口统计及再平衡执行。数据质量告警与缺失不会伪装为零错误或可买信号。
