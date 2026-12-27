# 开发说明

本文件给开发者和 AI 编码助手使用，描述在本仓库工作时需要遵守的约定。

## 开始前

先阅读 `README.md` 和 `docs/ARCHITECTURE.zh-CN.md`。维护者的计划与进度笔记在 `docs/dev/`（公开版本中没有这个目录）；存在时一并阅读，以其中的范围和决策为准，完成一项工作后在同一个 PR 里更新其中的进度。

## 数据范围

开发时可以用小样数据验证，但这只适用于开发验证。正常使用中 SEC 申报原文和交易数据完整保留，并按设定的范围采集和回补；标普 500、纳指 100 的成分股（移出指数后继续保留并每日更新，供历史研究减少幸存者偏差；成员区间见 `index_membership`）、自选股、板块与行业组 ETF 和基准行情日线长期保存并每日更新（移出自选、不在指数里也不是保存期内前成分股的恢复 24 小时缓存），其他股票仍是 24 小时缓存；分析结果 24 小时到期，不恢复价格版本机制。默认值见 `config/collection-defaults.toml`。不要把测试限制写成产品限制，也不要把数据样本称为完整覆盖。

## 运行与测试

- 使用 `./iirp start|stop|status|check`（Linux 与 macOS 都走 Docker Compose，默认项目 `iirp2`，实现在 `scripts/cli.py`）；`./iirp python`、`./iirp lint`、`./iirp frontend` 在锁定镜像中运行开发工具。
- 后端代码在 `backend/iirp`。单独运行 Python 命令时设置 `PYTHONPATH=backend`。
- 测试使用隔离的 `iirp_v1_test_*` 数据库，不访问运行库：`./iirp check` 和 `./iirp test [pytest 参数]` 启动临时 PostgreSQL 容器（tmpfs），不在正式实例的数据库服务器上建库。共享路径改动后重新跑集成测试。
  - 不带参数的 `./iirp check` / `./iirp test` 用 pytest-xdist 并行：worker 数取 CPU 线程数减 2，受可用内存限制，最多 8 个；`IIRP_TEST_WORKERS=N` 指定（1 为单进程），带 pytest 参数时默认单进程。全部迁移每次运行只跑一遍，存成模板库；需要库的测试文件用 `tests/databases.py` 的 `migrated_database` 复制它，不要自己建库再跑迁移。每个 worker 有自己的基础库和运行目录，一个测试文件按每块约 12 个用例分给不同 worker（每块有自己的库），所以用例不能依赖同一文件里更早的用例留下的东西；单个用例要很多秒的文件登记在 `tests/module_state.py`（可选模块在自己的 `module_state.py`）的 `LONG_FILES`，最先开始。`check` 的前端检查与后端测试同时跑，输出在后端测试之后打印。用到服务器级共享状态的文件（例如访客数据库角色）标同一个 `xdist_group`，依次运行；产品代码里被函数改写的模块级变量（节流、缓存）在每个测试前回到新进程的值，新加的要登记在 `tests/module_state.py`（可选模块和随它安装的包登记在自己的 `tests/<包名>/module_state.py`，公共文件按约定合并）。
- 浏览器冒烟测试用 `./iirp e2e`（不并入 `check`）。改动路由、页面结构、交互或前端构建配置后运行；在临时完整栈、合成数据与固定的盘中 / 收盘后 / 周末时钟上检查中英文页面。只用 Chromium 和按版本及摘要锁定的 Playwright 镜像；不启动 worker、不访问正式库，失败证据路径由命令打印（仓库外）。一个时钟失败后仍跑完其余时钟，最后汇总每个时钟的通过、失败、跳过、未运行数和用时，有失败时退出码非 0；内存和 CPU 够时三个时钟同时跑，各用自己的 PostgreSQL、网页进程和浏览器，输出每行以时钟名开头（`IIRP_E2E_CLOCKS=1` 改回依次跑；可用内存不够时自动减少；同时跑时和在 GitHub 上，每个用例的时限加倍）；每个时钟默认同时开 4 个浏览器，`IIRP_E2E_WORKERS=N` 可改；`--clock after-close`（可重复）只跑指定时钟，`--` 之后的参数交给 Playwright（例如 `./iirp e2e --clock weekend -- --grep watchlist`）。
  - 完整运行（`--` 之后没有参数）时，每个时钟在起好的栈上先列出全部用例，再按每批约 300 条用 Playwright 的 `--shard` 依次运行，各批共用这个时钟的栈和种子数据，每批都在 Playwright 的整套时限内跑完；盘中时钟的性能测量照常在各批之前单独跑一次，其他时钟等它量完再开始。新增 spec 自动分进某一批，不用改配置。汇总的计数和用时是各批相加；任何一批失败、有未运行，或各批合计与列出的用例数不符，退出码非 0。带 `--` 参数时只跑一次、不分批。
  - 中文项目只跑检查中文文字和版式（换行、溢出、文字长度）的用例，每个页面至少一条；与语言无关的行为（请求数、排序、键盘、链接、后退、计时、数据状态）只在英文跑，按 spec 文件和标题列在所在 e2e 目录的 `english-only.json`（`true` 表示整个文件）。新用例只验证行为时把标题加进去，检查中文文字或版式时不加。
- 运行配置和密钥（`deploy/.env` 等）被 `.gitignore` 忽略，不要打印或提交。`./iirp start` 在没有该文件时从 `deploy/.env.example` 生成（权限 600、随机数据库密码）；SEC 联系信息可以写在其中的 `IIRP_SEC_USER_AGENT`（优先），也可以在界面填写（存本机数据库）。
- 数据库迁移从 `migrations/versions/0001_baseline.py` 开始，新改动写成新的迁移；运行迁移用 `python -m iirp.migrate`（参数同 `alembic`，例如 `upgrade heads`），它会带上可选功能各自的迁移目录；`tests/jobs/test_lifecycle.py` 用 `alembic check` 核对模型与迁移一致。
- 前端类型从 `docs/openapi.json` 生成；不要在 TypeScript 中重复实现金融计算。
- 界面文字写在 `frontend/src/locales/{en,zh}/translation.json` 或可选模块自己的 locales；`scripts/check_ui_text.py`（在 pytest 中运行）拒绝前端源码里的中文字符和成句英文。
- `frontend/check-reads.mjs`（在前端单元测试里运行，约 10 秒）按类型检查前端怎么读写接口：换股票后旧数据挂在新名字下、读取失败一直转圈、迟到的回答把人带走、保存时清掉新打的字、缺值打乱排序、按 UTC 算日期等写法会失败，并说明该用哪个公共写法（`keepAcross`、`readFailure`、`stillAt`、`sortNumber`、`DraftInput`）。确实该这样写的行，在行尾或上一行写 `read-ok: <理由>`。规则的正反例在 `frontend/tests/samples/reads.tsx`，新增规则时一起补。
- 写界面先看 `docs/UI.zh-CN.md`：页面只用 `components/ui` 的组件和 `components/layout` 的骨架拼，不写裸的 `<button> <input> <select> <textarea> <table>`、任意字号和颜色、手拼的卡片或自己的断点；缺组件就补进 `components/ui`。`frontend/check-ui.mjs`（在前端单元测试里运行，约 3 秒）会查：以前留下的按文件计数，只许减少，改掉后运行 `./iirp frontend node check-ui.mjs --update` 并一起提交。确实例外的写 `ui-ok: <理由>`。
- 后端返回给用户的文字一律用 `iirp.messages` 的消息代码（`msg`、`UserError`、`NotFoundError`），不写成句的中文或英文；新代码的文字加到公共或所属可选模块的 locales，`tests/test_messages.py` 会检查。

## 工作方式

- 任务控制要持久且带围栏（租约令牌）；并行工作只分配给互相独立的写入范围。
- 不要修改正在运行的实例或其数据库，除非已明确授权；数据库迁移先备份并在恢复副本上演练。
- 未经授权不推送、不公开发布；不创建远程仓库、不删除分支或引用。
- 不要提交本机路径、主机名、个人邮箱或任何秘密；过程证据、验证截图和日志放在仓库外（README 用的截图在 `docs/images/`，只截公开数据或示例数据）。

## 提交与 PR

- 提交说明、PR 标题和描述用英文，格式为 Conventional Commits：`feat`、`fix`、`perf`、`refactor`、`docs`、`test`、`build`、`ci`、`chore`，可带范围（如 `fix(insider): ...`）。首行用祈使句，不超过 72 个字符，写清改了什么；需要时在正文写原因和影响。
- 只描述代码和行为的变化，不写开发过程：不写任务或阶段代号、会话、工具额度，也不写“改名”“清理”之类的内部经过。
- 代码注释、文档和测试要自成一体：直接写明规则，不引用本机笔记里的编号（例如任务或决策编号）。
- 一个 PR 做一件事，用 squash 合并，PR 标题即合并后的提交说明。
