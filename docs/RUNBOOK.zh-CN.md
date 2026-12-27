# 运行与使用手册

快速开始见 [README](../README.zh-CN.md)，各页面的用法见[使用说明](GUIDE.zh-CN.md)，系统结构见 [架构说明](ARCHITECTURE.zh-CN.md)。默认 `./iirp start/stop` 作用于既有的 `iirp2` 实例；另起独立实例见下文“独立实例”。

## 安装与第一次启动

需要 Docker：Linux 用 Docker Engine 与 Compose v2（支持 `up --wait`），macOS 用 Docker Desktop（Intel 与 Apple 芯片均可，镜像为多架构），Windows 在 WSL2 中运行（项目放在 Linux 文件系统里）；宿主另需 Python 3（`./iirp` 入口只用标准库）。运行镜像锁定 Python 3.13.15、Node 24.16.0、PostgreSQL 18.6，镜像摘要写在 `deploy/Dockerfile` 和 `deploy/compose.yaml`；Python 和前端依赖按 `uv.lock`、`frontend/package-lock.json` 安装。所有服务、测试和开发工具都在容器里运行，本机不需要安装 PostgreSQL、Node 或 Python 依赖。

```sh
./iirp start
```

- 没有 `deploy/.env` 时，`./iirp start` 从 `deploy/.env.example` 生成它：权限 600，`IIRP_DB_PASSWORD` 为随机值（不打印），`IIRP_SEC_USER_AGENT` 留空。如果该项目的数据库卷已经存在而配置文件丢失，它拒绝生成新密码（新密码与卷里的库不匹配），请找回原文件。
- 随后构建镜像、启动 PostgreSQL，等它健康后 web 执行 `python -m iirp.migrate upgrade heads`（见下文“迁移基线”）并启动，web 健康后启动 worker。
- 打开 <http://127.0.0.1:18081>，按首页提示填写 SEC 联系信息（名字和真实邮箱）。也可以写在 `deploy/.env` 的 `IIRP_SEC_USER_AGENT` 后 `./iirp restart`；配置文件优先。规则见下文“SEC 联系信息”。
- 全新数据库中 SEC 申报与首页行情两项自动更新默认开启（SEC 在填写联系信息后才真正运行），备份与清理默认关闭；都可在“设置与数据 → 自动更新”里开关。

`deploy/.env` 含数据库密码，已被 `.gitignore` 忽略，不要提交或粘贴到日志、Issue 中。依赖首次安装需访问官方镜像、PyPI、npm 和 PGDG。Python 依赖层在复制后端代码之前安装，只改代码时直接复用；`uv sync` 与 `npm ci` 使用 BuildKit 缓存挂载。基础镜像按摘要固定，apt 索引及 PGDG 客户端小版本没有快照锁定，不宣称字节级可重建。

安装默认以生产模式（`IIRP_MODE=production`）运行，`/api/v1/system` 的 `mode` 为 `production`，开发用的示例采集接口（`/api/v1/diagnostics/collections`、通过 `/api/v1/diagnostics/policy` 开启 SEC 采集）返回 409。只在开发机上才在 `deploy/.env` 里写 `IIRP_MODE=development`；`./iirp check`、`./iirp test` 与 `./iirp e2e` 自己带开发模式，不受影响。已有的 `deploy/.env` 不需要改动，重新创建容器（`./iirp start`）后生效。

### 数据卷

数据卷由项目名前缀隔离：`iirp2_postgres-data` 是数据库；`iirp2_app-runtime` 包含申报原文、备份、维护日志。容器内 `/app/runtime` 不等于宿主项目的 `runtime/`。`./iirp stop` 停服务并保留卷；不要用 `docker compose down --volumes` 停日常实例，那会删除全部数据。

worker 日志在容器内 `/app/runtime/logs/worker-events.log`：每行带 UTC 时间、级别、记录器与正在运行的任务 id（没有任务时为 `-`），单个文件 10 MB、共保留 6 份（约 60 MB）；HTTP 客户端（`httpx`、`httpcore`）每次请求的 INFO 行不再写入，只记警告和错误。

worker 容器的内存上限是 2 GiB（`deploy/compose.yaml` 的 `mem_limit: 2g`），`memswap_limit` 与它相等，表示不用 swap：swap 在与数据库同一块盘上时，换页会拖慢正式库。按任务的内存记录（见下一段），一周内 anon 最高约 1.15 GB，上限里其余的是可回收的页缓存。内存用完时内核杀掉 worker，`restart: unless-stopped` 让它自动重启，未完成的任务按租约重试；容器 cgroup 的 `memory.events` 里 `oom_kill` 计数会增加。改上限后要重新创建 worker（`./iirp start`，或 `docker compose … up -d --no-deps worker`），之后在容器里核对 `/sys/fs/cgroup/memory.max` 为 `2147483648`、`/sys/fs/cgroup/memory.swap.max` 为 `0`。

每个任务结束时（成功、失败、重试、暂停或取消、失去租约，或抛出异常）worker 记一条内存记录，写在同一目录的 `job-memory.jsonl`（JSON 一行一条，单个文件 6 MiB、共保留 5 份，最多 30 MiB，按每天约 3,100 个任务约够三周；在运行卷里，重建容器不丢）。一条记录有任务种类、id、结果（任务最后一次写入留下的状态，或 `LEASE_LOST`、`UNFINISHED`、`raised:<异常类型>`）、用时、结束时正在运行的任务数，以及开始和结束时 cgroup 的 `memory.current`、`memory.swap.current`、`memory.peak`、`memory.stat` 的 anon 与 file 和 worker 进程的 VmRSS、VmHWM（字节；读不到的字段不写），两端都有 `memory.peak` 时另记 `peak_rose`（任务期间峰值是否升高）；任务结束时 worker 进程比开始时大 32 MiB 以上的，先把已释放的堆内存还给系统，再记一次内存（`trimmed`，日志行另有 `trimmed_rss=`）。worker 同时跑多个任务，市场任务在子进程里，所以一个任务期间的变化包含同时运行的其他任务；`memory.peak` 只读，不重置。worker-events.log 里同时有一行 `job memory kind=… outcome=… current=…M peak=…M change=(+…M) peak_rose=…`。按任务种类汇总最近 7 天：`docker run --rm --network none -v iirp2_app-runtime:/app/runtime:ro iirp-v1-app:0.1.0 python -m iirp.jobs.job_memory --days 7 --logdir /app/runtime/logs`（另起一个容器、只读挂载，不在 worker 容器里跑：那里它自己的内存会算进被记录的 cgroup），列出每种任务的次数、`memory.current` 变化的平均与最大值（MiB）和峰值升高的次数。

容器标准输出（`docker logs`：web 访问日志、PostgreSQL 日志、worker 事件日志之外的输出，例如启动失败）用 json-file 驱动，每个容器单个文件 20 MB、最多 5 份（约 100 MB），超出后丢弃最旧的部分；`docker logs` 仍能读到全部保留的文件。上限写在 `deploy/compose.yaml`，重新创建容器（`./iirp start`）后生效。

来源操作的意外异常（不是来源已知的拒绝或冷却）在任务错误消息 `source.operation_failed` 的参数里带 `where`，即最内层项目代码的位置（`模块.函数:行号`，不含文件路径）；SEC 最新申报轮询的 `sec.poll_failed` 也带这个参数。界面只显示异常类型，不显示 `where`，要看它就查数据库里的 `job.error`、`source_poll.last_error`，或任务 API 返回的 `error`。worker-events.log 里对应一条 `operation failed id=… kind=… attempt=…`：网络错误（`httpx.TransportError`，如 ConnectError、ReadTimeout）只有这一行，带 `type=` 和 `where=`；其他异常在这一行下附完整 traceback（最多 8000 字符）。

### 独立实例

要在同一台机器上另起一个互不影响的实例（例如全新克隆的安装验证），同时指定 `IIRP_COMPOSE_PROJECT`、`IIRP_COMPOSE_ENV_FILE`、`IIRP_HTTP_PORT`（不能是 18081）和 `IIRP_DB_NAME`（`iirp_v1_test_*`）；缺任何一项入口都会拒绝，避免误用默认实例的配置、端口或数据库。`IIRP_COMPOSE_ENV_FILE` 指向的文件不存在时，`./iirp start` 同样从模板生成。独立实例的镜像标签由入口自动计算为 `<项目名>-app:local`。

```sh
IIRP_COMPOSE_PROJECT=iirpdemo IIRP_COMPOSE_ENV_FILE=../iirpdemo.env \
IIRP_HTTP_PORT=18091 IIRP_DB_NAME=iirp_v1_test_demo ./iirp start
```

页面只绑定本机回环地址。需要从别的电脑访问时用 SSH 端口转发，不要直接开放到公网或局域网。

页面没有登录，只回应本机的主机名（`127.0.0.1`、`localhost`），其他 Host 返回 400。要从自己的平板或手机经私有 VPN 打开时，在 `deploy/.env` 设 `IIRP_PROXY_PORT`（例如 18083）和 `IIRP_OWNER_LOGINS`（见下文），在本机用该 VPN 的 HTTPS 反向代理转到 `http://127.0.0.1:${IIRP_PROXY_PORT}`，不要转到页面端口 18081（只对 VPN 内自己的设备，不用对公网开放的隧道；例如 Tailscale 的 `tailscale serve`，不是 Funnel），代理要保留原来的 Host；再把设备访问用的主机名写进 `deploy/.env` 的 `IIRP_ALLOWED_HOSTS`（逗号分隔），`./iirp start` 重新创建容器后生效。写操作的同源检查比较 Origin 与 Host，经这样的代理照常通过。

### 只读访客入口

给经私有 VPN 分享这台机器的人另开一个只能看的页面：同一镜像的 `web-guest` 容器（`IIRP_GUEST=1`），只回应标为访客可读的路由，其余一律 403；它用只读数据库角色 `iirp_guest` 连库，看不到本人的设置、密钥和个人记录。默认不开启，按下面的“开启”一条设置后才启动。

- **开启**：在 `deploy/.env` 加 `IIRP_GUEST_PORT=18082`（不能与页面端口相同）和 `IIRP_OWNER_LOGINS`（见下一条），然后 `./iirp start`。`IIRP_OWNER_LOGINS` 为空时它只给出警告、不启动访客入口（已在运行的访客容器会被删除），其余服务照常启动。缺 `IIRP_GUEST_DB_PASSWORD` 时它在文件末尾追加一个随机值（权限 600，不打印）；web 重新创建，启动时在迁移之后运行 `python -m iirp.dbroles ensure`，建角色和授权；`web-guest` 在 web 健康后启动，只绑 `127.0.0.1:${IIRP_GUEST_PORT}`，`mem_limit` 512 MiB，最多同时处理 8 个请求，申报原文只读挂载，不跑迁移，没有 worker。再把 VPN 的 HTTPS 代理指向这个端口，在 VPN 的访问规则里只给访客开这个端口，不开原页面的端口。
- **原入口只认本人登录**：`IIRP_OWNER_LOGINS` 写本人在私有 VPN 上的登录名，多个用逗号分隔，比较时不分大小写、忽略空白；只传给 web，worker 和访客进程不读。设了以后，原页面收到带 VPN 身份头且登录名不在名单里的请求一律 403（`http.owner_login_only`），页面、`/assets`、接口、写请求都一样；不带这个头的请求在本机端口（本机直连、SSH 隧道）照常；在代理端口（`IIRP_PROXY_PORT`）上一律 403，名单为空时代理端口上的请求也一律 403。页面按请求进来的端口区分两路，不看 Host 等客户端能改的头：带标签的设备经 `tailscale serve` 来时没有身份头，Host 又是客户端给的，只能靠端口分开。Tailscale 的身份头是 `Tailscale-User-Login`：`tailscale serve` 会删掉客户端自带的同名头，再按真实发起者填上，分享进来的用户也有，所以别人冒充不了；本机直连没有这个头，而页面只绑 `127.0.0.1`，别的机器连不到。查自己的登录名：在本机运行 `tailscale status --json`，`Self` 的 `UserID` 在 `User` 里对应的那一项的 `LoginName`；或在 Tailscale 管理后台的用户列表里看自己的那一行。不设时不核对，原页面行为不变，也可以不开访客入口单独设。
- **核对**：`curl -s 127.0.0.1:18082/api/v1/access` 得 `{"guest":true,"identity":false,"paused":false,"sandbox":null,"limits":null}`（本机直连没有 VPN 身份）；对访客端口发一个写请求（例如带 `X-IIRP-Client: web` 的 `PUT /api/v1/display`）得 403；对原页面端口发 `curl -H 'Tailscale-User-Login: someone@example.com' 127.0.0.1:18081/api/v1/system` 得 403。
- **授权的范围**：`iirp_guest` 默认事务只读，只能读模型声明的表，私有表除外（`user_preferences`、本人的自选 `watchlist_item`、本人的 24 小时价格缓存 `price_cache` 和 `price_cache_bar`（访客用自己的 `guest_price_cache`）、各模块 `GUEST_PRIVATE_TABLES` 里的表，以及还没声明的模块的全部表）；能写的只有 `feed_session`（打开 Insider 动态或公司、人物历史时的阅读会话；能插入和更新，不能删除）、`guest_sandbox`（只能新建）、沙盒表（`dbroles.SANDBOX_TABLES` 与各模块 `GUEST_SANDBOX_TABLES`）和代办 `guest_request`（只能新建），后几种由行级安全限在访客自己没过期的沙盒里；`guest_ref` 只能读自己的；`batch` 只读得到自动批次和自己代办建的；`guest_usage` 读不到。本人设置只经视图 `guest.preferences` 读到白名单里的段。授权不进备份，每次 web 启动按当时的表重新套用；只改有差别的部分，所以重复运行不变。
- **启动自检**：访客进程启动时检查自己的数据库角色，能写 `job`、事务默认不是只读、能读 `user_preferences` 或 `watchlist_item`，再核对能写的表只有上一条列的那些、沙盒表都开了行级安全，并在一个最后回滚的事务里实测：访客 A 建的沙盒访客 B 看不到、B 不能以 A 的名义建沙盒、A 在沙盒里写的自选 B 读不到也写不进、A 的代办 B 读不到、B 读不到非自动批次、不能建 4 小时前开始的沙盒、不能写 `watchlist_item`；沙盒表上缺读写权限也不启动（`dbroles ensure` 会补上）。任何一项不对就退出，不提供服务。所以数据库连接串错用成本人的角色时，访客入口起不来，`./iirp start` 报 `web-guest` 不健康，`docker logs` 里有 `guest process refused to start`。
- **访客身份与沙盒**：经 VPN 代理来的请求带 `Tailscale-User-Login`；访客进程用 `IIRP_GUEST_PRINCIPAL_KEY`（`./iirp start` 生成，只给 `web-guest`）把登录名算成 32 位十六进制的标识（HMAC-SHA256），库里只存这个标识，不存登录名。没有这个头（本机直连、带标签的设备）或没有密钥时是匿名访客，只能看；头为空或有两个同名头时 403。访客第一次保存时建沙盒（`guest_sandbox`），3 小时后连同里面的数据一起删除；到期那一刻起访客就读不到了（行级安全按 `expires_at > now()` 过滤）。同时最多 20 个沙盒，再有新访客保存时 409 `guest.full`。有身份的访客有自己的自选（最多 100 只）和颜色、行情条设置，存在沙盒里，本人看不到，也不进长期保存和预读；匿名访客的自选是空的。保存时沙盒恰好到期被删，回 409 `guest.sandbox_expired`（日志 `guest save found its sandbox gone`），再保存一次会建新沙盒。访客打开的 Insider 阅读会话最多 3 小时。有身份的访客点“立即更新”等要取数的操作时，访客进程只记一条代办（202，`X-IIRP-Guest-Request`），由 worker 用和本人相同的业务函数执行，排在本人的手动任务和每日更新之后；每人同时 3 个、每天 100 个（新股票行情 30、SEC 5），全体访客同时占 10 个任务、SEC 同时 1 个。本人的“设置与数据”列表不显示访客的批次。
- **清理**：worker 每 5 分钟删一批（最多 20 个）到期的沙盒，并删 2 天前的 `guest_usage` 计数；删沙盒前先取消它代办建的未结束批次（这个沙盒等下一轮再删；本人页面等着的任务不停），删掉已结束的；没有沙盒引用的访客批次建立 30 分钟后同样释放；排队超过 10 分钟的代办记为失败。有沙盒过期 30 分钟还在时，健康页提示 `guest_cleanup_behind`：worker 恢复后自动消失；要立即删除，`./iirp guest-purge`（在 web 容器里跑 `python -m iirp.guest purge`，只删到期的）；要清空全部访客数据（包括没到期的），`./iirp guest-purge --all`。访客进程没有 `IIRP_GUEST_PRINCIPAL_KEY`（或短于 32 个字符）时拒绝启动（`guest.principal_key_missing`），`./iirp start` 会先补上；`stop`、`status`、`backup` 不需要它。访客的表（`guest_sandbox`、`guest_usage`、沙盒表、`guest_request`、`guest_ref`）在备份里只有表结构、没有行。
- **本人看到的和能做的**：“设置与数据”页的“访客”卡片（`/data#data-guests`）只有数字：有保存数据的访客数和各自的清除时间、今天的请求数、正在为访客跑的任务数；每位访客显示标识的前 6 位。“暂停访客保存”打开后，访客的保存和取数请求一律 403 `guest.paused`，在排队的代办记为被拒，已经开始的任务照常做完，之前保存的内容在这位访客的数据清除前（最长 3 小时）仍可能继续生效，要立刻停用“清空全部访客数据”；浏览不受影响；开关存在本人设置的 `guest_access` 段。“清空全部访客数据”和 `./iirp guest-purge --all` 相同：全部沙盒立即到期（访客马上看不到），能删的当场删，还有未结束批次的取消后由下一轮清理删掉；当天的请求计数保留。
- **立刻断开**：关掉 VPN 上指向访客端口的代理；或 `docker stop iirp2-web-guest-1`。
- **关闭**：删掉 `deploy/.env` 里的 `IIRP_GUEST_PORT`，`./iirp start`。它按名字删除 `web-guest` 容器，web 因为不再拿到访客密码而重新创建，启动时把 `iirp_guest` 改成 NOLOGIN。`IIRP_GUEST_DB_PASSWORD` 可以留在文件里，下次开启时沿用。再删掉 VPN 里给访客端口的规则。
- **回退代码**：访客入口默认关闭，没有 `IIRP_GUEST_PORT` 时原页面行为不变；迁移 `0048_guest_sandbox` 只新建 `guest_sandbox`、`guest_usage` 两张表（含行级安全策略和一个计数函数），`0049_guest_watchlist` 只新建 `guest_watchlist_item`、`guest_preferences`；`0050_guest_requests` 新建 `guest_request`、`guest_ref` 并给 `batch` 开行级安全（`python -m iirp.migrate downgrade 0049_guest_watchlist` 关掉并删掉它们，访客批次改成自动批次，由批次保留规则清理）；可选模块把访客的行放在自己的表里时，降级它对应的迁移会先删掉这些行或只去掉归属列；降级（`python -m iirp.migrate downgrade 0048_guest_sandbox` 去掉 0049，再降一级去掉 0048）删掉它们，访客数据本来就是临时的。回到不带访客入口的版本后，已有的 `iirp_guest` 留在数据库服务器上：没开过访客入口时它不存在；开过的先按上一条关闭，再回退。

## 日常操作

```sh
./iirp start
./iirp status
./iirp stop
./iirp check
./iirp test tests/sec/test_sec_poll.py
./iirp lint
./iirp frontend npm test
./iirp frontend npm run build
```

`./iirp check` 与 `./iirp test` 的后端测试连接一个临时 PostgreSQL 容器（tmpfs、独立网络，结束后连同网络删除），不在正式实例的数据库服务器上建 `iirp_v1_test_*` 库；不带参数时按 CPU 与可用内存开多个 pytest worker，共用这个临时服务器，各用自己的库（`IIRP_TEST_WORKERS=1` 回到单进程）。`./iirp check`、`./iirp test`、`./iirp e2e` 被终止（Ctrl-C、SIGTERM、关闭终端）时会删除自己的容器和网络；被 SIGKILL 或断电留下的 `iirp-check-*` / `iirp-e2e-*` 空网络，在一天之后由下一次运行删除。`./iirp python` 仍在正式项目的网络中运行，不要用它跑测试。浏览器关闭后 worker 继续处理；停止 worker 会停止领取并排空/停止自己的任务，未完成工作依持久状态恢复。不要杀数据库连接冒充正常停止。`stop` 保留所有命名卷；服务启动会执行迁移，升级前先按下文“升级与恢复”演练。

## 数据、分析与控制

首页上方是行情条（默认 8 个品种，可在“设置与数据 → 显示”里勾选；各品种按自己的交易时段约每分钟更新，休市显示最近交易日的收盘；标普与纳指期货只在美股常规时段以外、期货交易时显示），下方是自选股的变化、新的 Insider 申报和板块。属于标普 500 / 纳指 100 的公司带 SPX / NDX 标记（名单每周六 08:00 美东更新，可在“设置与数据 → 自动更新 → 指数名单”立即更新）。Insider 查询（顶栏 Insiders）按 ticker 或名字查找；本地没有时向 SEC 查询，选中后只下载该公司或该人范围内的 Form 3/4/5。公司与人员按稳定身份（CIK）打开，同名不自动合并。

“研究”包含月度、跨年区间、财报、自定义事件和日历事件。月度与区间改过条件后点“开始分析”才取数；结论、图表、表格和导出（统计 CSV、明细 CSV、图表 PNG）读取同一份结果。同一 request_id 的重复提交返回同一份研究。

**行情保留**：标普 500 ∪ 纳指 100 成分股、自选股、板块与行业组 ETF（包括参考 ETF）、^GSPC、^IXIC、^NDX、SPY、QQQ 长期保存日线。保存过去 10 个完整年（从第一年的 1 月 1 日起，每年 1 月 1 日前移一年），每个交易日美东 17:30 更新最近约 10 个交易日；只保存完成日线；数据源对最近两个交易日 OHLC 的修正直接覆盖，更早的差异、拆股或分红有变时整段重取。整段重取返回的历史明显短于已存的（例如停止交易的股票只返回最后一根）时不删除已存日线，只补新交易日，任务记部分完成并按失败等待。早先版本因此删掉的日线可以从丢失前的转储补回：把转储恢复到独立副本，在副本上用 `psql -At -v symbols=代码1,代码2 -f scripts/restore_long_bars.sql` 生成恢复脚本，再在目标库执行；它只补没有的交易日，重复执行不改变数据。行情自动更新开关可以停止自动补数与每日更新。“设置与数据”可查看逐代码批次进度；设置里的“长期行情数据”显示存储统计。删除操作均需二次确认，补数起点跟随后移，不会自动恢复删掉的历史；“重新补齐”明确恢复默认起点。分析结果仍 24 小时到期，本地覆盖时重新打开只重算。

长期补数响应中的无效日线或交易日缺口不会被插值填满：有效已完成日线保留，缺口日期存入覆盖信息，并按 6 小时退避整段重取核对。整段回应仍缺同一组日期时接受这些缺口：不再为它们重取，序列计入就绪，分析使用长期本地数据、按缺失日线处理并标注日期。还没接受的缺口，涉及它的分析走 24 小时缓存取价，不涉及的区间照常用本地数据。接受缺口不等于完整覆盖。

**其他股票仍为 24 小时缓存**：每只股票一次请求“所需区间 + 前 1 个月余量”（到当天为止），存入 `price_cache`/`price_cache_bar` 并记下获取和到期时间（获取后 24 小时，查看不延长）。24 小时内月度、区间、财报、事件分析和 Insider 交易前后窗口都复用它；新需求超出已缓存区间时，只为这只股票重新取一次更宽的完整区间。财报和事件分析对每只股票只取一次：[最早反应日 R − n − 1 个交易日 − 1 个月，到当天]。分析结果的到期时间取所用缓存（含基准）中最早的一个；worker 每 10 分钟删除到期的缓存和结果，并给对应研究打上过期标记，之后打开该研究会自动重新获取（按最近已完成交易日），“重新获取”按钮立即这样做。首页报价有自己的短期缓存（`market_quote_cache`），与此无关。Yahoo 返回和计算响应的来源 JSON 只保留 24 小时，SEC 发现类响应 7 天；SEC 申报原文（`filing_version` 引用的完整申报、XML 与索引页）和解析出的交易永久保存，交易 JSONB 不再复制原始 XML，需要原文时按 `source_documents` 引用读取 `/api/v1/sources/{sha256}`。

**财报与事件**：两者同一流程。页面显示提示词模板（`{{tickers}}`、`{{years}}`、`{{event}}`、`{{context_before_days}}`、`{{context_after_days}}` 由页面上的输入替换；背景信息范围默认事件前 30 天到后 14 天，预设在 `config/analysis-defaults.toml` 的 `[event_context]`），可复制、编辑、恢复默认；修改后的模板存在 `prompt_template`，长期保存，默认模板更新后页面提示可恢复默认。默认模板分两步：AI 先列出对事件的理解并就不确定之处提问、不输出 JSON，用户确认后才输出 JSON；需要能联网搜索的 AI，没有出处的信息不写。返回的 JSON：`{"events":[{"ticker","date","session","name","fiscal_year","fiscal_quarter","uncertain","note","earnings","context"}]}`，`session` 为 `before_open`/`during`/`after_close`/`unknown`，财年财季只在财报时必填，其余可选：`uncertain` 布尔；`earnings`（只用于财报）含 `eps_actual`、`eps_estimate`（美元/股）、`revenue_actual`、`revenue_estimate`（百万美元）、`guidance`（`raised`/`maintained`/`lowered`/`none`）；`context` 每条含 `date`、`category`（`company`/`earnings`/`industry`/`market`/`macro`/`policy`/`geopolitical`/`other`）、`title`、`summary`、`source`、`url`（http/https）、可选 `major`。粘贴后自动校验，错误逐条写明第几条、哪个字段、为什么；警告（背景信息超出所选范围、超过 8 条、缺来源或链接、说明超过 300 字、标为不确定）不阻止保存；预览显示每条的反应日 R，不确定的条目标黄。“保存并开始分析”把列表存为事件集（`event_set`，长期保存，可删除）并创建分析：每只股票一个范围，身份核对后按上述范围只取一次价格，缓存就绪即由规划器计算并发布该股票的结果，不经计算任务。窗口：盘前/盘中/未知 → R 为当天（休市顺延），盘后 → R 为下一交易日；事前 n 日 = C(R−1)/C(R−1−n) − 1，反应日 = C(R)/C(R−1) − 1，开盘跳空 = O(R)/C(R−1) − 1，事后 n 日 = C(R+n)/C(R) − 1；未到的交易日留空并写预计日期。每个窗口给出 N、中位、四分位、上涨比例，财报另按 Q1–Q4 分组。n 的默认值（财报 5、事件 5）在 `config/analysis-defaults.toml`，页面上可改。分析冻结所用事件与 n，事件集修改或删除后已有分析照常可读。有背景信息时结果另有逐事件背景列表、覆盖背景日期并打标记的单事件 K 线和按股票的时间线；财报另有预期对比表和按超预期 / 指引的分组统计；“排除同期有重大宏观事件的样本”按 `config/analysis-defaults.toml` 的 `[event_groups]` 排除后重算。切换分组和筛选只读冻结结果，不建任务、不取价。

一个用户需求对应一个批次，共享计算可以服务多个批次。暂停本批次不恢复其他已暂停批次；共享任务有其他活跃订阅时仍可继续计算。取消保留已保存事实；“继续剩余”创建关联批次，旧记录保持取消终态；重试失败复用已保存数据并保持幂等。

自动更新策略在全新数据库中的默认状态：SEC 申报和首页行情报价开启（首次启动后立即调度），备份、维护关闭；长期行情日线首次补数并收盘后定时更新，其他股票只按需获取；可在“设置与数据 → 自动更新”按来源开关。关闭 SEC 或行情会暂停它的自动批次，再打开时自动恢复这些批次，自己暂停或取消的不动。

**SEC 联系信息**：SEC 要求自动访问在 User-Agent 中写明名字和真实邮箱。两种填写方式：

- 在界面填写（推荐）：未配置时首页顶部有提示，点击后填写名字和邮箱；之后在“设置与数据 → 自动更新”里可查看和修改。保存在本机数据库（`user_preferences`），保存后数秒内生效，不需要重启。
- 写在 `deploy/.env` 的 `IIRP_SEC_USER_AGENT`（例如 `Jane Doe jane.doe@your-mail.com`），改后 `./iirp restart`。它优先于界面设置，此时界面显示“由配置文件设定”且不可修改。

没有真实邮箱时（留空、旧模板值 `IIRP contact@example.invalid`、RFC 2606 保留域名 `example.com/.org/.net`、`*.test`、`*.invalid`、`*.localhost`、`*.example`），SEC 策略仍显示开启，但调度不创建 SEC 任务、手动 SEC 采集返回 409、worker 不发请求；首页提示、数据页的健康检查和系统状态都会说明原因。所有 SEC 请求（各 worker 通道、诊断探测）共用 `source_budget` 中的同一时隙：时隙间隔为 `(1 + 2×0.025) / sec_requests_per_second` 秒，请求必须在时隙后 25 毫秒内发出，否则重新预约，因此任意 1 秒内最多 `sec_requests_per_second`（默认 2）次。行情不受此项影响。正常目标读取 `config/collection-defaults.toml`；开发合成样本、抽样日志或已有申报条数都不等于完整覆盖。

## 备份与故障

```sh
./iirp backup
# 上一命令打印容器内备份目录，传回原样路径；这里的占位符需替换
# （设了 IIRP_BACKUP_HOST_DIR 时在 /app/backups 下）。
./iirp restore-verify /app/runtime/backups/REPLACE_WITH_BACKUP_NAME
```

备份的 `pg_dump` 含长期行情日线 `long_price_bar`，以及 `long_price_series` 中的删除起点与成员状态：来源只保留代码现在的持有者，退市、被收购、停止交易或被截断的历史无法重新下载。恢复校验对 `long_price_bar` 与其他表一样比数据指纹。只有可选功能用 `BACKUP_DATA_EXCLUDED` 声明的表只备份结构，恢复后为空；其中在本机填写的密钥和 token 恢复后要重新填写。恢复副本默认关闭自动策略；正式恢复后启用行情自动更新、继续补数任务，只补备份之后的交易日。不含长期日线的旧备份（清单的 `table_fingerprints` 里没有 `long_price_bar`）仍可恢复：恢复校验要求这张表为空，恢复后由补数任务从保存的起点重新下载长期日线，只能拿回来源现在还有的历史。其他原文、用户数据与分析快照仍按原规则备份。

自动备份每周日美东 03:30 运行一次，每次都做恢复校验；每次备份成功后保留最新一份备份和最近 2 份通过恢复校验的备份（通过校验的不足 2 份时用较新的备份补足 2 份；中断的运行留下的未校验备份不会挤掉已校验的备份），其余备份目录随即删除；原文包在没有任何清单（包括不完整的备份目录）再引用时才删，删前重新读一遍所有清单核对引用，每次最多删 16 个，余下的下次再删（读不了某份清单时这次一个包也不删）；旧格式对象池里不再被引用、也不再被链接的单个原文同样删除；没有完整清单的目录不会被当作备份删除。恢复验证创建随机新库和新目录，核对完整快照后关闭副本采集、暂停未完成任务、清除旧租约。它不是直接覆盖主库或切换运行库。副本需要独立空间（验证期间）；验证通过后自动删除副本原文和恢复库，只留验证报告（备份清单的 `restore_verification`，以及 `runtime/restores/<名称>-report.json`），失败时按操作记录回滚。断电或整个容器被杀时没有进程回滚，下一次备份开始时（每周的或 `./iirp backup`）先按操作记录回收上次留下的恢复库、恢复目录和暂存包，只动记录里确认是那次创建的；回收不了的写日志、下次再试，不影响这次备份。计划备份和每日清理开始时如果维护锁正被占用（例如到期来源清理），最多等 10 分钟；命令行的备份和校验仍立即报“正在进行”。原文放在 `object-pool/packs/` 的包文件里（格式 4）：每份备份只写转储和清单，原文逐个 zstd 压缩、按顺序写进包，包尾有索引记每个原文的 SHA-256 和位置；每周只把新原文写成一个增量包，旧原文引用以前的包，复用前先在包里读出核对，损坏的从来源原文重写。新包写完先从盘上读回逐个核对，才放进对象池；写到另配的备份目录时每 32 MB 落盘一次并丢掉页缓存。恢复校验和恢复直接从包里解压到恢复目录；包或原文损坏时报出包名和原文哈希（错误输出、操作记录、失败任务的结果）。旧格式（每个原文一个文件、硬链接共享）的备份照常校验和恢复。刚生成的备份在同一次运行里做恢复校验时，不再预先重算备份原文的哈希，而是解压时逐个核对；超过 6 天的已校验备份不会在运行前重新核对（它不影响是否需要恢复校验）。备份结果的 `stage_seconds` 记录各阶段用时（秒），便于与上一次比较。备份不完整、目标冲突、锁超时或权限失败时保留日志，按下文“升级与恢复”处理，不能修改版本标记强行通过。

`./iirp backup`、`restore-verify`、`backup-move` 各在一个单独的容器里运行（与 worker 相同的挂载和 2 GiB 内存上限），不占页面进程的内存。

命令行的备份与恢复校验（`./iirp backup`、`./iirp restore-verify`，即 `scripts/backup.py create|verify`）收到 SIGTERM、SIGINT 或 SIGHUP 时，先停掉自己起的 `pg_dump` / `pg_restore`（先 SIGTERM，让它取消正在执行的语句，5 秒后仍在运行再 SIGKILL），再按操作记录回滚本轮的临时库和目录，退出码为 128 + 信号号（SIGTERM 为 143，SIGINT 为 130）；回滚期间再收到这些信号会被忽略。进程被 SIGKILL 时来不及回滚：Linux 上 `pg_dump` / `pg_restore` 随即收到 SIGTERM 停止，留下的临时库和目录用 `python scripts/backup.py recover --operation <操作号>` 回收（操作号是 `runtime/maintenance-operations/` 下状态仍为 `RUNNING` 的记录的文件名）。

worker 里的每周备份被暂停、取消、租约过期或 worker 停止时，worker 先对备份子进程组发 SIGTERM，2 秒后发 SIGKILL，然后一直等子进程真正退出（子进程卡在磁盘刷写里时，SIGKILL 要等这次写入返回才生效），再确认暂停或取消，并用 `recover --operation` 回滚本轮的临时库和目录。等待期间作业租约照常续上（暂停、取消或已失去租约的不续，租约到期后由队列按原规则结束）；每 30 秒在 worker 日志里记一条 `maintenance child still exiting after kill`。等满 15 分钟（与备份无进展的上限相同）子进程仍未退出时记 `maintenance child still running after kill`，照样尝试回滚；回滚拿不到维护锁会失败，作业以失败结束，原因写在 `runtime/maintenance-operations/<操作号>.recovery-error.log`，子进程退出后再用 `recover --operation <操作号>` 回收。

### 备份放在另一块盘

默认备份在 `app-runtime` 卷的 `runtime/backups`，和正式库、来源原文在同一块盘上，这块盘坏了会一起丢，备份也占它的空间。可以把整个备份目录（转储、清单、对象池）放到另一块盘：在 `deploy/.env` 里设 `IIRP_BACKUP_HOST_DIR=<另一块盘上已建好的目录>`，然后 `./iirp restart`。`./iirp` 这时多加载 `deploy/compose.backup-dir.yaml`，把这个目录挂到 web 和 worker 的 `/app/backups`（`IIRP_BACKUP_DIR`），每周备份、`./iirp backup`、`./iirp restore-verify`、保留清理和存储盘点都只用它；不设就不挂载，行为不变。两个容器以 uid 10001 运行，并加入组 `IIRP_BACKUP_HOST_GID`（默认 1000），所以这个目录要对该组可写（例如属组为 1000、`chmod 775`；NTFS 盘看挂载参数和 ACL）。新建的目录和文件把属主权限同样给这个组（目录 770、原文包 440），宿主机上这个组的用户可以直接查看、统计和删除；文件名只用字母、数字、`-`、`_`、`.`。

- **只放备份**：恢复校验的临时库在下一节的 `restore-db`，临时原文仍在主盘的 `runtime/restores`。叠瓦式机械盘上大量新建小文件很慢（NTFS 实测每秒几十个），把恢复原文放过去会让每周备份超时。
- **上限**：`IIRP_BACKUP_MAX_BYTES`（默认 100 GiB）是这个目录里备份的总量上限，按清单计算（每份的转储与清单，加上被引用的原文各算一次）。保留清理在保留最新一份和最近 2 份已校验备份之外，必要时再删较早的备份，让总量不超过上限，但最新一份和最新一份已校验备份一定保留；新备份预计会超过上限时直接失败、不删已有备份。总量到上限的 90% 时数据页出 `backup_space` warning：盘上有空间就调高上限后 `./iirp restart`，否则腾出空间。
- **不会退回主盘**：目录在容器里不存在、只读或不可写、或和 `runtime` 在同一文件系统上（通常是容器启动时这块盘没挂上，Docker 在主盘建了一个空目录）时，备份在写任何东西之前失败，数据页出 `backup_location` warning，写明是哪一种。处理：挂上这块盘（只读通常是 Windows 快速启动后 NTFS 被标记为未正常卸载：在 Windows 里完全关机或关掉快速启动，再以读写方式挂载），然后 `./iirp restart`（Docker 建的空目录在主盘上，要先删掉或在它上面挂好盘）；之后可以 `./iirp backup` 补做一次。
- **搬迁已有备份**：设好 `IIRP_BACKUP_HOST_DIR` 并 `./iirp restart`、数据页没有 `backup_location` 后，运行 `./iirp backup-move`（持维护锁，不限时）。它把卷里 `runtime/backups` 的每份完整备份转成包写到新目录：旧格式的单个原文按盘上顺序读出、逐个核对 sha256、压缩后顺序写进新包，已经是包的整包复制；每个新包先从盘上读回逐个核对，才放进新目录的 `object-pool/packs/`；转储复制后从盘上重算 sha256；清单改写成格式 4 最后发布。写入每 32 MB 落盘一次并丢掉页缓存。全部一致后才删卷里的旧份（只删清单列出的文件、转储、清单、不再被链接的池文件和不再被引用的包）。有一处不一致或出错时命令以非 0 退出，卷里的旧份不动，暂存的包删掉，新目录里不会出现不完整的备份；再运行一次会读回核对并沿用已经写好的包，不重写，核对不过的原文重新写。之前按单个文件搬了一半留下的东西（与要搬的备份同名、没有格式 4 清单的目录里清单列出的原文、转储、清单及其 `.partial`，以及对象池里这些清单列出、已无链接的单个原文和 `.partial`）先删掉，别的文件不动。停止：在运行它的终端按 Ctrl-C，或用 `docker ps --filter label=com.docker.compose.oneoff=True` 找到它的容器（名字以 `iirp2-worker-run-` 开头），`docker kill -s TERM <容器名>`；它回滚暂存的包后退出，容器随之消失。
- **回退**：`./iirp backup-move --back` 按同样的核对把备份搬回卷里（包整包复制，仍是格式 4；新目录里只删搬走的备份自己的文件和不再被引用的包），然后从 `deploy/.env` 去掉 `IIRP_BACKUP_HOST_DIR`，`./iirp restart`。第二块盘已经坏了时直接去掉配置并重启：下一次每周备份在卷里重新建立完整备份。
- **从这里恢复**：备份目录的结构和原来一样（每份一个目录，`manifest.json`、`database.dump`；原文在 `object-pool/packs/` 的包里），`./iirp restore-verify /app/backups/<名称>` 直接校验；恢复成可用的实例见下文“从备份恢复到新机器”。

### 恢复校验的临时库与位置

恢复校验（每周备份里的那一次和 `./iirp restore-verify`）不在正式 PostgreSQL 里建临时库，而是用单独的 `restore-db` 服务：同一个固定的 PostgreSQL 镜像，只连一个没有出口的内部网络（`restore`），内存上限 2 GiB，平时空闲。每次校验在它上面建随机库 `iirp_v1_test_restore_<操作号前 12 位>`，`pg_restore`、表指纹和计数都在这个库里做，结束后按原来的所有权核验删掉，只留报告。恢复原文仍解压到主盘的 `runtime/restores`。中断时的回滚、SIGTERM 处理和 `recover --operation` 与原来一样，只是删的库在 `restore-db` 上。web 和 worker 通过 `IIRP_RESTORE_DATABASE_URL`（指向 `restore-db`）连它；不设时（开发和测试）退回正式库所在的服务器。

- **位置**：`deploy/.env` 的 `IIRP_RESTORE_HOST_DIR`（默认 `../runtime/restore-check`，相对 `deploy/`，即仓库下的 `runtime/restore-check`），`restore-db` 把它挂在 `/var/lib/postgresql`，数据在其中的 `18/docker`。校验期间约占两倍数据库，平时只有一个空闲的小实例。最好放在另一块盘上，校验的建索引和写入就不和正式库排同一个磁盘队列。默认目录由 `./iirp` 在执行任何 Compose 操作前以当前用户建好（免得 Docker 以 root 建它）；另配的目录不代建。`restore-db` 以目录所有者运行（`./iirp` 从目录读出 uid/gid，也可以用 `IIRP_RESTORE_HOST_UID`、`IIRP_RESTORE_HOST_GID` 指定），PostgreSQL 要求数据目录归它自己。web 和 worker 只读挂载这个目录到 `/app/restore-db`（`IIRP_RESTORE_SERVER_DIR`），只用来读那块盘的剩余空间。`restore-db` 及这个挂载写在 `deploy/compose.restore-db.yaml` 里，`./iirp` 只在目录存在时加载它。
- **目录缺失或服务器不健康时**：另配的目录不存在（通常是那块盘没挂上）时，`./iirp start` / `restart` 打印警告，照常启动 postgres、web、worker，只是不启动 `restore-db`，也不在主盘上建任何东西。`restore-db` 最后单独启动，3 分钟内没变成健康也只打印警告，不算启动失败。这时的恢复校验（含每周备份里的那一次）一开始就失败，消息分别是 `maintenance.restore_server_missing`（目录缺失）和 `maintenance.restore_server_unavailable`（连不上）：只试一次、不重试，也绝不改用正式库。挂好盘或修好服务后 `./iirp restart`，再手动跑一次恢复校验。
- **限速**：设 `IIRP_RESTORE_DEVICE=<这个目录所在的整块盘>` 后（用 `/dev/disk/by-id/` 下的名字，`/dev/sdX` 的字母重启后可能变），`./iirp` 多加载 `deploy/compose.restore-limit.yaml`，`restore-db` 对这块盘的读写不超过 `IIRP_RESTORE_READ_RATE`、`IIRP_RESTORE_WRITE_RATE`（默认 `60mb`、`40mb`，每秒）。它的内存上限同时限住它的脏页（实测最高约 0.5 GB），写盘积压不会占满全机的脏页额度。限速期间主机的 IO 压力（`/proc/pressure/io` 的 full）会因为它自己在等盘而升高，正式库容器自己的 IO 压力和查询用时不受影响；判断影响时看正式库容器的 `io.pressure`。
- **空间**：`restore-db` 的目录和 `runtime` 在不同的盘上时，恢复校验的空间检查（`restore_capacity`）、数据页的 `disk_forecast` 和闲时回补的 `disk_low` 分两块盘算：主盘留恢复原文（原文总量加每个文件 4 KB）和保留空间，`restore-db` 的盘留两倍数据库和保留空间；`disk_forecast` 报两块盘里先不够的那一块。同在一块盘上时按原来的方式合起来算。主盘剩余不足上面的需要、或不足 `config/idle.toml` 的 `min_free_gb`（20 GB）时，所有闲时回补都停下，健康检查报 `idle_disk_low`，写明剩余和需要多少；腾出空间后自动继续。
- **校验没通过**：最近一次通过恢复校验的时间超过 15 天（至少连续两周没通过）时，健康检查报 `restore_check_stale`。
- **手动跑一次**：`./iirp restore-verify /app/backups/<名称>`（备份在卷里时用 `/app/runtime/backups/<名称>`）。运行中可以用 `docker compose -p iirp2 exec restore-db psql -U iirp -d postgres -c "SELECT datname FROM pg_database"` 看到临时库；结束后它应该消失，`runtime/restores` 里只剩 `<名称>-report.json`。
- **搬到另一块盘**：在新位置建目录（属于运行 `./iirp` 的用户），改 `IIRP_RESTORE_HOST_DIR`（另配限速时加 `IIRP_RESTORE_DEVICE`），`./iirp restart`；`restore-db` 在新目录里重新初始化。旧目录里只有可丢弃的空实例，确认新服务健康后可以删掉。

### 从备份恢复到新机器

这台机器坏了、或要换机器时用。`restore-verify` 只在临时库里核对备份，不会让备份变成可用的实例；真正恢复用 `./iirp restore`。它只写进**还没有任何数据**的新安装，已有数据时拒绝，所以不会覆盖在用的实例。

需要两样东西：备份目录（里面是每份备份的目录和 `object-pool/`，两者都要；只有 `database.dump` 时没有申报原文），和 `deploy/.env` 的内容。`deploy/.env` 不在任何备份里，平时自己另存一份。

1. 装好 Docker 和 Python 3，克隆代码，切到做备份时的版本或更新的版本（更旧的版本会被拒绝，并写出它缺哪个迁移）。
2. 准备 `deploy/.env`：有旧文件就放回去（权限 600）；没有就先运行一次 `./iirp restore`（不带名字），它按模板生成。数据库密码不必和旧的相同。
3. 让 `IIRP_BACKUP_HOST_DIR` 指向备份目录（挂上旧的备份盘，或把整个备份目录复制到新机器上），目录和文件要让组 `IIRP_BACKUP_HOST_GID`（默认 1000）能读。旧文件里的 `IIRP_RESTORE_HOST_DIR`、`IIRP_RESTORE_DEVICE`、端口等指向旧机器的磁盘和 VPN，新机器上没有的先改掉或注释掉。
4. `./iirp restore` 列出完整的备份，新的在前，写明哪几份通过了恢复校验。
5. `./iirp restore <备份名>`：构建镜像、只启动 PostgreSQL，核对版本、空间和转储的 sha256，先把申报原文逐个核对着解压到运行卷，再在一个事务里恢复数据库。中途断电或失败时数据库仍是空的，再运行一次即可从头重来。
6. `./iirp start`：版本比备份新时先自动迁移，再启动。设置、自选、自动更新的开关都和备份时一样，worker 随即补备份之后的数据。旧机器如果还能开机，先确认它的 IIRP 已经停掉，不要两边同时运行。
7. 重新填写不进备份的东西：在页面上填写的各种密钥和推送令牌（恢复后是空的，在原来填写的地方再填一次）；`deploy/.env` 里的密钥（没有旧文件时）；需要时重新设 VPN 代理、访客入口（`./iirp start` 会自己补上访客的随机密码）。再看“设置与数据”的健康检查，并跑一次 `./iirp backup`。

`./iirp restore` 报“already holds data”是因为新安装已经启动过。新安装里没有要保留的东西时，`./iirp stop`，确认项目名后删掉它的数据库卷（`docker compose -p iirp2 rm -f postgres web worker`，再 `docker volume rm iirp2_postgres-data`），然后重来。

API 前端类型从 `docs/openapi.json` 生成；`./iirp check` 包含 Python 检查/真实 PG 测试、OpenAPI一致性、前端行为/类型/构建（构建后检查每个 JS 块压缩后不超过 500 kB）。离线缓存补充测试不等于此完整入口通过。大型容量基准用 `./iirp test -m slow`。

## 升级与恢复

只对明确选定的实例操作。应用代码回滚不等于数据库回滚；本项目不承诺任意 Alembic downgrade，已提交的结构变化只能按实测迁移路径和已验证备份处理。

迁移和恢复的要点：

- 迁移测试从空库升到旧版本，按当时结构写入合法的冻结结果、来源标识和已暂停控制，再升级到最新，核对零/未知、原 JSON 和控制版本；不通过修改 `alembic_version` 冒充旧结构。另用表锁阻断迁移，核对失败后仍停在旧版本、没有半迁移字段。
- 备份使用一致快照、数据库 dump 和来源对象哈希清单。恢复核对冻结 JSON/CSV、全部分页、来源文件、表内容指纹（在同一快照里按物理块顺序分段读取，每条语句 4,096 个块，机械盘上是顺序读；每行哈希后用 LtHash16 按与顺序无关的方式累加，任何一行改动、多一行、少一行或重复一行都会改变指纹。清单的 `table_fingerprint_version` 记指纹版本；没有这一项的旧备份是按主键分段、每条语句最多 5,000 行的有序 SHA-256，恢复校验仍按旧算法核对）、控制状态和旧租约拒绝，再重启目标 PG 复核。恢复副本的自动策略关闭，未完成任务和批次暂停，避免自动领取旧任务。
- 恢复只接受本实例 `runtime/backups` 下完整、无符号链接的备份。缺失 dump、哈希不符、不支持的格式或目标已存在都直接失败；目标目录须由本次操作成功创建后才由失败清理接管。恢复用的随机库不覆盖运行库；来自不受信任来源的 dump 不得导入。
- 备份暂存、回滚和验证后丢弃共用所有权核验：创建意图先记为“待确认”，成功后记录目录设备/inode 或数据库 OID。确认前中断或目标已被替换时，保留目标并报告 `CLEANUP_FAILED`，要求人工核对。
- 运行前核对：PostgreSQL 大版本与客户端匹配、Alembic 版本、备份格式和 `app_version`、空间（源快照、目标副本和临时空间同时占用）、完整对象清单、副本的供应商执行已停止。旧客户端不保证能恢复新版 PG 的 dump；遇到未知迁移或备份格式先停下定位。

**从早期公开版本（v0.5.0 及以前）升级**：v0.6.0 起公开版本不含政界披露、关注的人和通知，它们的迁移 `0009`–`0012` 也移出了迁移链。那些版本的库记录的迁移版本是其中之一，新代码启动时 `python -m iirp.migrate upgrade heads` 报 `Can't locate revision identified by '0012_notifications'`（或 0009–0011），web 起不来，旧库不被改动。两种做法：

- **原地升级**（保留 Insider 申报、行情、分析和设置；删除那三项功能的 7 张表和数据）：用旧代码 `./iirp stop`；把数据库卷另存一份；只起 PostgreSQL，在一个事务里把版本号改回两者共有的 `0008_feed_group_issuer` 并删掉这 7 张表；再换新代码 `./iirp start`，web 照常从 `0008` 升到最新。7 张表与 0008 之后的迁移互不相关，改版本号后升级出的结构与全新安装逐字相同（`pg_dump --schema-only` 比对），`python -m iirp.migrate check` 无差异。命令（项目名、库名按自己的；没有改过就是 `iirp2`、`iirp_v1`）：

```bash
./iirp stop                       # 旧代码
docker run --rm -v iirp2_postgres-data:/data:ro -v "$HOME":/out alpine \
  tar czf /out/iirp-db-before-0.6.tgz -C /data .
docker start iirp2-postgres-1
docker exec -i iirp2-postgres-1 psql -U iirp -d iirp_v1 -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
UPDATE alembic_version SET version_num = '0008_feed_group_issuer'
  WHERE version_num IN ('0009_political_disclosures', '0010_political_accuracy',
                        '0011_notable_people', '0012_notifications');
DROP TABLE IF EXISTS political_transaction, political_page, political_report,
  political_person, notable_person, notification_push, notification;
COMMIT;
SQL
git fetch origin && git checkout -B main origin/main && ./iirp start
```

  启动后核对：`docker exec iirp2-web-1 python -m iirp.migrate check` 输出 `No new upgrade operations detected.`。要退回旧版本：停掉、删卷，用另存的卷恢复，换回旧代码。
- **全新安装**：先 `./iirp stop`，把旧卷另存（例如 `docker run --rm -v iirp2_postgres-data:/data:ro -v "$HOME":/out alpine tar czf /out/iirp-old-db.tgz -C /data .`，`iirp2_app-runtime` 同样另存一份；确认新安装可用前不要删），再删掉这两个卷（`docker volume rm iirp2_postgres-data iirp2_app-runtime`）或改用新的项目名（见上文“独立实例”），然后在新代码里 `./iirp start` 建新库。SEC 申报和行情由新安装重新采集。

对已有实例升级的顺序：

1. 记录实际项目名、端口、迁移版本和运行策略；不打印口令。
2. 构建前先给旧镜像另打标签（例如 `docker tag iirp-v1-app:0.1.0 iirp-v1-app:pre-升级名`），作为代码回退点；Docker 使用 containerd 镜像存储时，标签移到新镜像后未命名的旧镜像会被删除。
3. `./iirp backup`（或至少只读 `pg_dump -Fc` 导出数据库）。有结构迁移时，先在恢复副本（见下文“演练副本”）上演练迁移和启动，记下耗时。
4. 停 worker（正常停止，不杀连接），用新镜像的一次性容器执行迁移（`python -m iirp.migrate upgrade heads`），再 `./iirp start`；启动后逐页打开确认。
5. 失败时停止写入，保留证据，用回退镜像和备份恢复到另一目标核对后再决定回切。

### 迁移基线

数据库结构从基线 `0001_baseline`（`migrations/versions/0001_baseline.sql`）开始，之后的改动是普通的增量迁移；全新安装直接从基线建库。迁移一律用 `python -m iirp.migrate`（参数与 `alembic` 相同，例如 `upgrade heads`、`current`、`check`）：它在 `migrations/versions` 之外加入已安装的可选功能各自的迁移目录；可选功能的迁移在自己的分支上，所以数据库每个分支有一个 head，`/health/ready` 核对全部 head。

迁移走应用的数据库引擎，每条语句 5 s 超时、锁等待 0.5 s。在已有的大表上建索引、加带默认值的列、回填或加约束时，迁移要在本迁移内、在这些语句之前用 `SET LOCAL statement_timeout` 放宽（例如 `'600s'`）；`tests/test_migration_timeouts.py` 检查每个迁移的 `upgrade()` 在不是本迁移新建的表上建索引之前有这一句。按正式规模演练时用应用镜像执行 `python -m iirp.migrate`，不要用 psql，后者不带这两个超时。

回退写**要留下的最后一个版本名**（`python -m iirp.migrate downgrade <版本名>`），重复执行不会多退。只有退掉一个可选分支的第一个迁移时没有这样的名字，才写相对步数 `<分支名>@-N`（N 为该分支要撤销的迁移数）：每执行一次就再退 N 步，会连表和数据一起删掉。所以目标是相对步数或 `base`，或者会同时退掉不止一个分支的迁移（可选分支从较早的公共版本分出，退到那个版本之前会把它们一起带走）时，命令先拒绝、什么都不改，列出会撤销的版本；核对后用它打印的 `-x undo=<这些版本>` 再执行，列出的必须和当时要撤销的完全一致。部署的回退脚本里有这类命令时，要连 `-x undo=…` 一起写好并演练。分支的第一个迁移接在公共链上，`<分支名>@base` 会把公共链和其他分支也一起排进降级、一直到基线，基线不能降级，整次回退失败。

### 读取性能基准与演练副本

`scripts/bench_reads.py` 只发 GET、串行、每个接口最多 20 次，测首页、信息流首屏与第 2/3 页（全部、买入、卖出）、任务列表、公司/人员历史和交易详情的 p50、p95（nearest-rank）与字节，结果写成 JSON（放在仓库外）：

```sh
python3 scripts/bench_reads.py --base-url http://127.0.0.1:18081 --runs 10 --output ../bench/live.json
python3 scripts/bench_reads.py --base-url http://127.0.0.1:18092 --ids-from ../bench/live.json --output ../bench/drill.json
```

在恢复副本上演练（项目名、端口、库名必须与 `iirp2` 不同）：

1. `./iirp backup` 备份，或在其失败时（见下）用只读 `pg_dump -Fc` 导出数据库；恢复到独立项目（例如 `IIRP_COMPOSE_PROJECT=iirpbench`、`IIRP_HTTP_PORT=18092`、`IIRP_DB_NAME=iirp_v1_test_bench`，独立的 `IIRP_COMPOSE_ENV_FILE`，其中 `IIRP_SEC_USER_AGENT` 留空）。
2. **启动前**在副本库中关闭全部采集策略、暂停未完成任务和批次（与 `restore-verify` 相同的处理），并且只启动 `postgres` 与 `web`（`docker compose … up -d web`），**不启动 worker**，副本不得访问 SEC 或行情来源。
3. 在副本上跑 `./iirp check` 时把 `IIRP_DB_NAME` 设成一个不存在的 `iirp_v1_test_*` 名字：测试只在自建库中运行，误用配置库也只会连接失败，不会清空副本。

耗时参考（机械硬盘，数据库约 1.1GB、原文约 11 万个/1.4GB）：`./iirp backup` 约 5 分钟，`./iirp restore-verify` 约 8 分钟；恢复验证需要的空闲空间约为 2×数据库 + 全部原文 + 10GB 保留。验证耗时可能超过终端会话，可以放进 `tmux`，或用 `nohup ./iirp restore-verify 备份目录 > 日志文件 2>&1 &` 运行。

## 验证

`./iirp check` 是日常入口：Ruff、后端测试（临时 PostgreSQL 容器，含界面文字检查 `scripts/check_ui_text.py`）、OpenAPI 一致性、前端测试与构建。CI（`.github/workflows/ci.yml`）在每个 PR 上跑同样的检查，另有 slow 作业（大型容量与基准，`pytest -m slow`）：可手动触发；每周一定时触发，但仓库为私有时自动跳过，公开后才实际运行。本地命令成功不代表 GitHub 上的 CI 成功。性能改动用 `scripts/bench_reads.py` 做一次前后对比（见上文）。


### 财报日期来源

点击获取后，submissions（含所需历史分页）和 Yahoo 记录一旦保存就展示可确定的日期与时段、财季和 EPS，不等待全部原文核对；每行同时按真实 UTC 和快一个美东时差两种读法计算；日期、时段一致才先显示，时刻仍留空，有歧义的行标“待核对”，不显示单一时段或时刻。所有行的日期和时段确定、分页发现结束后才可开始分析，旁边仅按待核对行估时，停止后不显示秒数；财季不作为开始门槛，未定财季行数及不计入财季统计的说明显示在按钮旁；手动将时段改回未知或清空日期时也不可开始。头部核对后自动更新未编辑的字段，手动修改和删除不被轮询覆盖。批次结束或本行头部缺少时钟时，可手动确定日期与时段或删除本行；分页取回耗尽重试后结束发现并显示错误和重试入口。关闭对话框不停止后台获取，重新打开或刷新页面会接着显示该股票的批次；只有“停止获取”提交取消意图，已取得的结果与原文保留。对话框和任务中心显示按原文份数统计的进度与按实测速度估计的剩余秒数；主页面声明的范围内分页尚未保存时继续显示发现中，每次子进程启动后的第一份成功原文不计入速度样本，SEC 403/429 冷却显示“等待重试”而不计核对失败；组内临时失败按既有单份任务退避规则重试，最多三次，期间显示等待重试，耗尽后才计失败；失败、部分失败、暂停和停止均有状态与续接入口。缺失原文按独立范围分成少量任务，各组顺序读取，重叠范围的任务以租约互斥。任务内使用有界子进程并复用 HTTP 连接，每个请求仍独立领取共享限速槽，每份原文在本任务的租约围栏下独立提交；按既有节奏续租，其他轮询只读校验控制和令牌；达到既有单元时限前让出，重领或重试时跳过已经永久保存的原文。共享 SEC 联系信息、每秒两次预算、通道并发、租约和超时均不变。

财报页默认通过持久批次获取日期：SEC submissions 当前页和 filings.files 历史分页，识别原始 8-K 的 Item 2.02，8-K/A 不另算一次。acceptanceDateTime 换算美东（含夏令时），09:30 前为盘前，09:30 至 16:00 前为盘中，其后盘后；这是申报接受时间，可能晚于新闻稿，列表保留原文链接供核对。submissions 的 acceptanceDateTime 虽标 Z，但同一申报在不同时间从 SEC 取到的值也可能用不同写法：真实 UTC，或比真实 UTC 快一个美东时差。光看这个值分辨不出是哪一种，所以每行都按两种读法比较；读到原文后改用头部时间，还没读到时取两种读法的日期与时段共识，不猜测具体时刻。只用这一行自己的头部确定读法，不根据其他申报、年份或申报人外推；同一公司的相邻申报也可能混用读法。待核对行优先、各优先级内从最新开始下载；并行的任务组按这个顺序交错分配，每组都先读待核对行。头部时间与两种读法（快一个时差、准确 UTC）的任何一个都不是同一时刻时，标需核对并在提示里给出两个时间。相差一个交易日以内的唯一 SEC/Yahoo 记录合并，日期时段以 SEC 为准、EPS 取 Yahoo；同季附近未匹配或歧义记录标需核对。最近的后续 10-Q/K 报告期配合 fiscalYearEnd 推断财季；按 submissions 的 filingDate 比较，公告同日递交的报告也算后续报告，避免不同时间写法影响财季；报告期须在公告前 150 天以内，否则留空。公司也会用 Item 2.02 申报季度新闻稿以外的内容（交付量、分部重述、更正声明等），这类申报按后续报告归入同一财季，又与 Yahoo 记录配不上而标需核对；同一财季恰有一行确定时，其余需核对、只来自 SEC 且没有每股收益（未与市场发布配对）的行默认不列入，对话框写明去掉的条数并可一键恢复，恢复后仍按每个财季只保留一次首次公布校验；与 Yahoo 配上的行即使需核对也不去掉；两行都确定或都需核对时同样不去掉，由用户处理。本地 8-K 对照遇到时段未确定的申报保留“未核对”，不据此判断 AI 日期吻合。

`earnings_source` 永久保存 SEC 元数据、每份申报的头部文件（`<accession>.hdr.sgml`，约 1 KB，含 `ACCEPTANCE-DATETIME`，作为原文永久保存）、Yahoo EPS 快照和获取时间；不再下载完整申报文本（带大附件的申报单份可达数十 MB），此前已下载的完整原文保留不删。公布时段按交易日历的实际收盘判断：提前收盘日（13:00 收盘）13:00 起算盘后。日期对话框的公布时刻是 24 小时制 HH:MM 文本框（带校验），不随浏览器区域显示 AM/PM。共享 SEC 联系信息、每秒两次预算、Yahoo 单通道和既有租约提交围栏，不扩大限速。SEC 当前页与 Yahoo 近期记录在既有手动更新冷却期（默认 120 秒）后可再次检查，避免漏掉当天稍晚的公告；冷却内重复点击不新增请求，历史分页只在范围变化时更新，原文只补缺。列表可改删后存为既有事件集。SEC 8-K 是默认获取方式；次要、默认折叠的 AI 提示词可切换“AI 获取日期”和“AI 补充背景”。已有 8-K 确认日期时默认补充背景，否则默认获取日期；两个用途分别使用 `earnings` / `earnings_context` 模板，各自编辑、保存和恢复默认，保留默认模板更新提示。

AI 获取日期按新闻稿首次公开的美东日期、公布时段输出 JSON，查不到时段填 `unknown`，不编具体时刻，每个数字都需出处；粘贴后校验预览、保存并分析。AI 日期永久随事件集保留 `date_source=ai`，逐日表标“AI”与“AI 提供”；第 0 天仍为公布当天（休市顺延），未知时段照常计算但不进入仅盘前或仅盘后筛选。读取时只与本机 `earnings_source` 已存的原始 8-K Item 2.02 比较：能识别财年财季时按相同财季配对，否则取 45 个自然日内交易日距离最近的记录，超过一个交易日或时段不同标需核对，状态写明原因（日期、时段；AI 未给时段时写“AI 未给时段”），并列出 8-K 日期、时段和原文；一个交易日以内且时段相同保留差异提示。本机没有记录或对应记录时不联网，只有点击“用 8-K 核对”才复用现有获取批次、限速、租约和冷却，回溯年数按 AI 列表里最早的日期决定（覆盖到该年，至少 1 年），不固定取 8 年；核对对话框只供查看，修改不保存；取回后重新读取核对结果。核对状态随本机记录更新，分析冻结日期与计算结果不变。


月度分析的结论附近另有“年内高低点”：按仅拆股调整的日线最高价 / 最低价统计每个完整自然年的出现月份，同价取最早一天；页面写明 N，缺失日线的年份不计入。展开可看每年的具体日期与价格。今年到目前为止的高低点单列，不加入月份统计。

财报结果的“公布前后逐日涨跌”按公布当天为第 0 天（盘后也一样，休市才顺延），默认 ±5，可选 3 / 5 / 10 并保存在链接。悬停看开盘、收盘、成交量、开盘跳空和盘中部分，表尾为筛选后各列中位涨跌与上涨次数。点日期展开 K 线，或切“全部小图”。旧事前 / 事后等窗口仍按消息公布后首个可交易日计算，与逐日表独立。
