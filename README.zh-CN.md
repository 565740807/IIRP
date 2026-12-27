# IIRP

[English](README.md) · **中文**

IIRP 是在自己电脑上运行的美股研究工具。它跟踪公司高管、董事和大股东向 SEC 申报的内部人（Insider）交易，保存日线行情，在本机网页上把两者放在一起看。

![首页：指数条、自选股变化、新的 Insider 申报与板块](docs/images/home.png)

*截图用的是苹果、微软、英伟达、谷歌、亚马逊、Meta、特斯拉七家公司的公开数据，截至 2026-12-24，只作示例，不是推荐。*

## 能做什么

- **Insider 交易**：Form 3、4、5 申报的实时信息流；近期公开市场买卖的总览；按代码或人名查询，并显示每笔交易前后的涨跌。
- **个股页**：一屏看到 K 线、Insider 摘要、下次财报日、近期交易和 10 年的逐月涨跌；另有一份体检，用公司向 SEC 提交的报告和行情算出 9 项数字，逐项与其他公司比较。
- **板块**：用 ETF 看标普 500 的 11 个板块和 25 个行业组：今日涨跌、热力图，以及每个月哪些板块领涨或落后。
- **价格研究**：一只股票在每个月、任意日期区间、财报前后、节日和期权到期前后，或者你自己列出的事件前后怎么走。

## 不能做什么

- 不打分、不给信号、不提供投资建议，也不能下单。
- 只有美股。行情通过一个非官方开源库读取 Yahoo 的公开页面，可能延迟、出错或缺失，已退市的公司缺得最多。
- 没有登录。它只在你自己的电脑上响应，按一个人使用设计。
- 不是在线服务。由你自己运行，数据保存在你硬盘上的 Docker 卷里。

## 安装

需要 [Docker](https://docs.docker.com/get-docker/)（Linux 用带 Compose v2 的 Engine，macOS 用 Desktop）、Python 3 和 git，以及约 30 GB 空闲磁盘。Windows 请用 WSL2，并把项目放在 Linux 文件系统里。

```bash
git clone https://github.com/565740807/IIRP.git iirp
cd iirp
./iirp start
```

第一次启动要构建镜像，需要几分钟。如果最后报 `postgres-1 is unhealthy`，是硬盘太慢、数据库没来得及建好，再运行一次 `./iirp start` 即可。然后：

1. 打开 <http://127.0.0.1:18081>。界面默认英文，右上角可切换中文。
2. 点 **填写 SEC 联系信息**，输入名字和邮箱。SEC 要求自动访问的工具表明身份，填写之前 IIRP 不会向 SEC 发任何请求。联系信息保存在本机，只发给 SEC。

SEC 接收申报的时段里，一分钟内就会出现新申报。最近 6 个月的申报（约 7.5 万份、3 GB）大约一天补齐，指数成分股的 10 年日线在后台慢慢下载。

```bash
./iirp status    # 查看运行状态
./iirp stop      # 停止，数据保留
./iirp start     # 再次启动，git pull 升级之后也用它
./iirp backup    # 备份数据库和已保存的申报原文
./iirp restore   # 列出备份，或把某一份恢复到全新的安装
```

要换端口，在 `deploy/.env` 里设置 `IIRP_HTTP_PORT`。

**从 0.5.x 或更早版本升级？** 新版本不能直接在旧数据库上启动，要先运行几条命令，见[升级说明](docs/GUIDE.zh-CN.md#从-05x-及更早版本升级)。

## 更多截图

| | |
|---|---|
| ![个股页](docs/images/company.png) **个股页**：K 线、Insider 摘要、近期交易、逐月历史 | ![Insider 总览](docs/images/insider-overview.png) **Insider 总览**：合计与金额最大的交易 |
| ![月度研究](docs/images/monthly.png) **月度研究**：逐年看每个月的涨跌 | ![板块轮动](docs/images/sector-rotation.png) **板块轮动**：每个月的中位涨幅与名次 |
| ![板块表现](docs/images/sectors.png) **板块表现**：11 个板块各周期的涨跌，旁边是选中板块的走势 | ![深色外观](docs/images/company-dark.png) **深色外观**：个股的 Insider 交易与走势图并排 |

每个页面怎么用、数字怎么算，见[使用说明](docs/GUIDE.zh-CN.md)。

## 数据与隐私

- Insider 申报和公司财务数据来自 [SEC EDGAR](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)，每秒最多 2 次请求。
- 行情通过 [yfinance](https://github.com/ranaroussi/yfinance) 读取，它与 Yahoo 无关；数据受 Yahoo 条款约束，仅供个人研究。指数名单来自 GitHub 和 Wikipedia。
- 会离开你电脑的只有：SEC 联系信息（发给 SEC），以及要下载数据的股票代码和公司（发给 Yahoo 和 SEC）。没有任何使用统计上传。
- 不要把页面暴露到公网或局域网。要从别的电脑访问，用 SSH 隧道。经私有 VPN 访问以及可选的只读访客入口，见[运行手册](docs/RUNBOOK.zh-CN.md)。

来源、限制和条款的细节见[使用说明](docs/GUIDE.zh-CN.md#数据来源与条款)。

## 工作原理

```
浏览器 ──► web（FastAPI）──► PostgreSQL ◄── worker ──► SEC EDGAR / Yahoo（yfinance）
            只读本地数据          ▲            取数、解析、计算
                                  └── 申报原文、备份（Docker 卷）
```

页面只读本地数据库。每次下载都是 worker 执行的任务，关掉浏览器也会继续。所有计算由 Python 后端完成，React 前端只负责显示。更多见[架构说明](docs/ARCHITECTURE.zh-CN.md)、[运行手册](docs/RUNBOOK.zh-CN.md)和[接口描述](docs/openapi.json)。

## 开发

```bash
./iirp check             # Ruff、后端测试、OpenAPI、前端测试与构建
./iirp e2e               # Chromium 浏览器测试（不包含在 check 里）
./iirp test tests/sec    # 运行部分后端测试
```

测试在容器里运行，用自己的数据库，不碰你正在用的那个。约定见 [AGENTS.md](AGENTS.md)。

## 许可

[MIT](LICENSE)。第三方组件保留各自的许可证，见[第三方声明](THIRD_PARTY_NOTICES.md)。
