# 现有工具与行情接口调研

## 2026-12-02 午后 IOPV 复测（更新前文结论）

- QDII Lens `/v1/market/snapshots` 此次对目录支持的抽样 ETF返回200且`is_mock=false`，已接入正式采集。加入不受支持的代码时404，因此仅请求目录内场内基金。响应中513650和513300的价格时间约14:15，IOPV时间却约09:30，`stale=false`也不能代替独立时点检查。系统保留原字段但不显示为同步溢价。
- [AKShare 官方ETF行情接口文档](https://akshare.akfamily.xyz/data/fund/fund_public.html#etf)和[源码](https://github.com/akfamily/akshare/blob/main/akshare/fund/fund_etf_em.py)明确映射东方财富的`f441`为IOPV估值、`f124`为更新时间。本机测试公开列表接口 `push2delay.eastmoney.com/api/qt/clist/get` 返回200及上述字段，但目标代码批量请求`ulist.np/get`断开连接，列表中的更新时间也不能证明价格与IOPV各自同步。目前未把这个源用于实时策略。
- [上交所IOPV行情源技术通知](https://www.sse.com.cn/services/tradingtech/notice/c/10809566/files/87e6499e4e234f36b2d3b853cf3a77ca.pdf)及[中泰XTP行情接口](https://xtp.zts.com.cn/docs/xtppro-api/API%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98/API%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98.html)说明机构/券商行情可通过独立IOPV渠道提供。券商API的账号、行情权限和费用需按账户核实，不能承诺免费无认证。

下方初始调研保留当时探测记录。

调研/接口实测日期：2026-12-02，上海时间。网址上的历史行情必须与原始接口日期复核。

## 现成工具

| 工具 | 已核实能力 | 对本项目的缺口 / 定位 |
|---|---|---|
| [QDII Lens](https://qdiilens.com/features) | ETF/场外份额比较、NAV/IOPV口径、历史溢价、申购状态和限额、公开只读API | 最贴近QDII研究需求；官方功能页未列出个人账户现金流、目标权重再平衡或兼容此旧Excel。可直接用网页观察市场，同时作为可替换的数据源 |
| [集思录 QDII](https://www.jisilu.cn/data/qdii/) | 欧美/亚洲QDII表，IOPV与份额口径说明 | 适合人工交叉核对。此次未核实面向此用途的公开授权API，不抓登录态私有接口 |
| [Portfolio Performance](https://www.portfolio-performance.info/) | 本地投资组合管理、收益、资产分类和再平衡 | 可替代部分个人记账；[官方导出手册](https://help.portfolio-performance.info/zh/reference/file/export/)列出CSV/XML/JSON类别导出，并非现有六表Excel和QDII专门接口 |
| [Choice](https://choice.eastmoney.com/) | 官方资料展示组合管理和Excel导出 | 商业终端方向，QDII 实时 IOPV 历史时点完整性尚待验证 |

结论是“存在近似产品，尚未找到已验证的完整替代品”，不是宣称市场上绝对没有。最小自建范围为个人持仓/现金流、目标配置、本地数据留存和匹配Excel的展示。无需重做基金门户的全部功能。

## API 文档与本机实测

**收费与稳定性口径**：目前接入的五种来源实际采集均未要求付费或填写密钥。QDII Lens 是有公开契约的免认证只读 API（受限流规则约束）；腾讯行情、天天基金是可访问的公开网页数据接口，未核实为具有免费授权和长期服务承诺的正式开发者 API。ECB 是官方公开参考汇率下载；FRED 当前用公开 CSV 下载，不同于其需注册 API key 的正式 REST API。免费访问不等同于可任意再分发或生产服务承诺；本项目仅本地个人研究。三个债券 ETF 的天天基金净值已取得，缺失的是实时 IOPV 和申赎规则，而非净值本身。参见 [FRED API](https://fred.stlouisfed.org/docs/api/fred/) 和 [ECB汇率说明](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)。

| 来源 | 文档/请求 | 实测与边界 |
|---|---|---|
| QDII Lens | [API说明](https://qdiilens.com/api-docs)、[OpenAPI](https://qdiilens.com/v1/openapi.json) | 目录、513650/513300详情、全部溢价历史、净值历史均HTTP200，`meta.is_mock=false`。文档标明免认证、每IP120次/分钟、突发40、建议缓存至少5分钟。第三方转载，非交易所授权实时数据 |
| QDII Lens 盘中批量 | `/v1/market/snapshots?codes=513650,513300` | 不带必选codes时422，按契约添加后本机403。首版不依赖此接口；不能把文档存在当作接入成功 |
| 腾讯公开行情 | `https://qt.gtimg.cn/q=sh513650,sh513300` | HTTP200，GBK响应，包含最新成交价及行情时间；未核验IOPV字段，故不自行猜字段提取 |
| 腾讯日线 | `https://web.ifzq.gtimg.cn/appstock/app/fqkline/get` | 未复权参数实际返回`day`数组；只接受`day`，拒收`qfqday/hfqday`，当前未完成日线不入库。非承诺稳定API |
| 东方财富日K线 | `https://push2his.eastmoney.com/api/qt/stock/kline/get` | 此机实测远端关闭连接，未作为默认日线源 |
| 天天基金NAV | `https://api.fund.eastmoney.com/f10/lsjz` | 实测HTTP200，提供净值日期和单位净值；通常没有官方精确披露时点。可补足未被Lens收录的产品及交叉核对，保存为第三方转载 |
| [AKShare](https://akshare.akfamily.xyz/data/fund/fund_public.html) | `fund_etf_hist_em`、`fund_open_fund_info_em`、`fund_purchase_em`等 | 开源适配库，底层仍依赖网页源，不会消除东方财富拒绝连接问题；未把“安装库”视为数据可用的证据。MVP为保留原始响应，直接实现少量已测试适配器 |
| [Tushare fund_nav](https://tushare.pro/document/2?doc_id=119) | `fund_nav`含ann_date、nav_date、unit_nav；另有fund_daily | 文档当前称至少2000积分，需Token。未用真实账户实测，费用/权限应按用户账户核实。ann_date只有日期，不等于精确盘中可用时点。适合作为后续有权限时的备选 |
| [ECB参考汇率](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.em.html) | `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` | 实测HTTP200，欧元基准汇率可计算USD/CNY、JPY/CNY等；用于研究展示，不替代基金估值汇率或成交汇率 |
| [FRED Nasdaq总回报](https://fred.stlouisfed.org/series/NASDAQXNDX) | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=NASDAQXNDX` | 实测取得日序列；源为Nasdaq，美元总回报，与NDX价格指数区分。观察日期不代表精确发布时间，仍从本次本地首次取得时间起才认定可用 |
| [S&P500](https://www.spglobal.com/spdji/en/indices/equity/sp-500/) | 官方指数说明 | 未找到并实测适合本项目稳定自动拉取的免费总回报接口。保持缺失，不以SPY未复权价格冒充 |

探测原始响应及结果保存在本地 `work/probes/`。正式采集响应位于 `data/raw/`，抓取记录、状态码、时间戳、哈希在SQLite `fetches` 中。接口连通测试是当次可达性的证据，不是未来服务可用性承诺。

## 官方信息与时点

[上交所513300产品页](https://www.sse.com.cn/assortment/fund/list/etfinfo/basic/index.shtml?FUNDID=513300)展示申赎清单、份额上限与IOPV相关字段；[华夏513300官网](https://www.chinaamc.com.cn/fund/513300/)可核对产品。官方网页可能由动态接口装载，页面HTTP200不等于已取得全部结构化内容。

首版的Lens NAV标为`official_republished`，意味着供应方称来自官方披露平台，本项目尚未对每条NAV直连官方逐条验证。供应方不能提供官方披露时间时保留null；不会把其网站更新时间写成官方披露时间。

ETF一级申购额度的单位通常是“份”，场外每日申购限额通常是“元”；一级申购暂停不等于二级市场不能买入；渠道限额不可扩展到全部销售渠道。原始申赎规则带action、channel、verified、unit、period、effective_from及来源，保持分开。

## 采用方案

Python + FastAPI + SQLite + pandas；静态HTML/JS前端。数据库可平滑添加DuckDB/Parquet离线分析层，暂不为少量个人标的引入并发写入复杂度。先做单机、单实例服务，服务进程内定时调度，保留CLI供以后cron/systemd/launchd使用。

本项目不发送持仓、现金、Excel或用户身份到行情供应商，请求仅含公开基金代码/日期。API Token未来从环境变量读取，不写入配置或Git。
