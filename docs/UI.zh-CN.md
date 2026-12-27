# 界面说明：用组件和骨架拼页面

写任何界面以前先看这一页。页面只做三件事：选一种骨架、把组件放进去、把接口的数字交给组件。控件、字号、颜色、卡片、断点都不在页面里写；`check-ui` 会查（见最后一节）。

- 组件在 `frontend/src/components/ui`，骨架在 `frontend/src/components/layout`。
- 组件目录页：`cd frontend && npm run dev`，打开 `/catalog.html`。每个组件的全部变体、禁用、出错、长文字、中英文、两套配色、浅色和深色、鼠标和触屏都在里面，照着示例抄最快。它只在开发时存在，正式构建不打包。
- 缺一个组件时，补进 `components/ui` 并加进目录页，不要在页面里凑一个。

## 选骨架

一个页面只用一种骨架；五种以外不再新增。

| 骨架 | 什么时候用 | 例子 |
|---|---|---|
| 总览 | 一屏同时看很多种信息，每块都能点进去 | 首页 |
| 标的 | 围绕一只股票、指数或 ETF：价格和图一直在，旁边换主题 | 个股页、指数页 |
| 列表 + 预览 | 从很多行里挑一行看细节，再换下一行 | 内部人、板块表现、日历事件 |
| 研究结果 | 先设条件，再读一个结论和支持它的图表 | 月度、区间、财报、事件 |
| 设置 | 一项一项改，改完就生效或保存 | 设置与数据 |

对应的组件：`OverviewLayout`、`EntityLayout`、`ListLayout`、`StudyLayout`、`SettingsLayout`；页面最上面的标题、子页签、数据时间和操作都用 `PageHead`。把内容放进骨架的参数里就行。目录页有每种骨架的整页（`?page=Overview`、`Entity`、`List`、`Study`、`Settings`），后面加 `&without=side` 之类能看少一块时怎么补满。

- 研究页和自由排列的总览把区块放进 `Cell`，写占 12 列里的几列；一行凑不满时自动补满，单独剩下的占整行。同一格里放两张卡片就上下排。
- 骨架放在页面最外层，自带左右留白和间距，页面不再包 `p-*`、`max-w-*`。
- 每个位置都可以不传，或传一个什么都不画的组件：不占地方，其余的补满。
- 主体跟窗口滚。粘在顶上的东西用 `top: var(--bar-height)`：它是上面所有粘住的东西的下沿，由骨架设。
- 卡片里的图外面包 `ChartSpace`，`height="100%"` 就一定有高度。

拿不准时问：读者是来**扫一眼**（总览）、**盯一个对象**（标的）、**挑一行**（列表 + 预览）、**得一个答案**（研究结果），还是**改设置**？

## 要做什么 → 用什么

### 控件
| 要做什么 | 用什么 |
|---|---|
| 做一件事 | `Button`；一屏最多一个主按钮，其余用 `outline` 或 `ghost` |
| 只有图标的按钮 | `IconButton`，名称必填（读屏和提示都用它） |
| 几个短选项里选一个（范围、口径） | `Segmented`，选项一直看得见 |
| 选项多，或文字长 | `Select` |
| 一个筛选条件 | `ChoiceChip`（点开选一项）、`Chip`（开或关，或自己的弹层），按钮上直接显示当前值 |
| 开或关，马上生效 | `Switch` |
| 勾选几项，或随表单一起提交 | `Checkbox` |
| 输入一行字、多行字 | `Input`、`Textarea` |
| 边打边算的数字或日期 | `DraftInput`（能停在 `0.` 或空框，不会被改写） |
| 一个时刻（24 小时制，可以留空） | `TimeInput` |
| 控件带名称、说明、恢复默认、出错提示 | 外面包 `Field` |
| 给别的 AI 用的提示词：语言、复制、看和改模板 | `components/ai/PromptBox` |
| 把 AI 的回答粘回来，错误指到第几行 | `components/ai/AnswerBox`；JSON 的行号用 `lib/pastedJson` 找 |
| 没保存的输入，刷新、关面板后还在 | `lib/drafts` 的 `useDraft` |
| 切换同一页的内容 | `TabBar`；换页面的子页签由骨架的页头放 |

### 内容
| 要做什么 | 用什么 |
|---|---|
| 一个有标题的区块 | `Card`（右侧操作、“全部 →”、正在更新、内部滚动、放大都是它的参数） |
| 页面最上面的一句答案 + 2–4 个关键数字 | `Conclusion` |
| 一排筛选、条数、一键清除 | `FilterRow` |
| 能选中、排序或很长的列表 | `DataList` + `useListColumns` |
| 选中一行的详情 | `PreviewPane` + `usePreview`，宽窄用同一份内容 |
| 十几行以内、不用选中的小表 | `Table` |
| 平时收起的一行：点开才画里面的内容 | `Details` |
| 名称和值，一对一行 | `FactList` |
| 涨跌的数 | `SignedValue`，自带 + / − 和颜色 |
| 买入、卖出 | `TradeSide`，自带 ▲ / ▼ |
| 一行开头的日期小方块 | `DateTile` |
| 一个月里哪天有什么 | `MonthCalendar`：每格放得下几条写几条，其余写数量，方向键走日期 |
| 类别、状态的小标签 | `Tag` |
| 要读的长文字，分成几节 | `Article`：一行最多约 44 个汉字，要点、粘住的目录、各节都是它的参数 |
| 术语解释、指标说明 | `InfoTip`，触屏点一下能看到 |
| 居中的大窗口、侧面滑出的面板 | `LargeView`、`Sheet` |

### 图
| 要画什么 | 用什么 |
|---|---|
| 一只标的的走势或 K 线，带标记 | `TrendChart` |
| 几条线比高低 | `CompareChart`，名称写在线尾，不用图例 |
| 几组数的分布 | `BoxChart` |
| 每行一个带正负的数 | `SignedBars` |
| 一个整体分成几份 | `StackedBar`，表格里用 `thin` |
| 每行左右两个方向的个数 | `VersusBars`，数字可以点 |
| 一段价格里的几条线、几段和现价 | `RangeBar` |
| 表格一行里的分布 | `BoxBar`，不带图表库 |
| 行里的小走势线 | `Sparkline` |

图表按文件引入：前三种会带上 ECharts，其余不会。数字由服务器给，前端只画，不重算。

## 硬规则

**文字**
- 只用有名字的字号：`text-price`（个股价格）、`text-answer`（结论句）、`text-display`、`text-figure`（大数字、关键数字）、`text-heading`（页面标题）、`text-block`（区块标题）、`text-body`（正文）、`text-table`（表格）、`text-caption`（说明、表头、坐标轴）。`text-caption` 是全站最小的字。触屏会自动放大，页面不用管。
- 区块标题换行，不截断；名称列可以换行，数字列不换行；被截断的字点一下能看全。
- 结论句是翻译文件里的整句模板加参数，中英文各写一句，不在代码里拼。

**颜色**
- 除涨跌、买卖和图表系列外，用黑白灰。涨跌一律带 + / −，买卖带 ▲ / ▼，不能只靠颜色区分。
- 在图和列表里区分不同系列，用 `lib/colors.ts` 的 `SERIES`（`--series-1` 到 `--series-5`）。同一系列的线和点用同一种颜色，旁边写上名字。
- 只用有名字的颜色（`text-muted-foreground`、`bg-muted`、`text-up` 等），读者换配色、换深色时才会一起变。图表的颜色由图表组件从同一套变量取。
- 不写只在浅底上成立的颜色（`bg-white`、`bg-black/10`、`text-indigo-700`）；新加颜色变量时，`index.css` 里浅色和深色各写一个值。

**间距和形状**
- 卡片的内边距、圆角、间距和控件高度由组件和骨架决定（`px-block-x`、`gap-blocks`、`rounded-block`、`h-control`），不另设。
- 组件内部的小间距只用 2、4、6、8、10、12、14、16、18、22 像素。
- 卡片用底色区分，不画边框；弹层用阴影。

**动画**
- 只有五种时长，配 `ease-settle`：`duration-press`（100 毫秒，悬停、按下）、`duration-pop`（150，弹出和收起）、`duration-page`（200，换页内容淡入）、`duration-panel`（250，侧面板滑入）、`duration-arrive`（300，新的一行落下）。motion 和 ECharts 用 `lib/motion.ts` 里的 `moving`、`chartMotion`，是同一组值。
- 切换范围、排序、筛选、数字刷新不加位移动画。系统设为减少动态时全部关闭。

## 窗口规则

**排法看可用宽度，控件大小看鼠标还是手指，两件事分开判断。** 都不在页面里判断：宽度由骨架用容器查询决定（`index.css` 的 `page-mid`、`page-wide`、`page-roomy`、`page-huge`，只给骨架用），大小由 CSS 开关（`pointer: coarse`）决定。

| 内容可用的宽度 | 排法 |
|---|---|
| 小于 700 | 一列；详情从侧面滑出；自选进抽屉 |
| 700–1000，或竖屏 | 标的页图在上并固定、主题在下；详情从侧面滑出；总览和研究两列 |
| 1000–1360 | 标的页左图右主题；列表加预览；自选默认收起 |
| 1360–2400 | 再加常驻的自选；总览三列 |
| 2400 以上 | 标的页同时开两个主题；预览更宽 |

- 表里的宽度按窗口写；骨架按内容区算，常驻的自选栏不算在内。只有少读一份数据这种样式做不到的事，才在骨架里面的组件用 `usePageWide()`，或用 `useReaches()` 量一个盒子。
- 变宽时加内容，不拉伸；变窄时先收自选，再把右栏挪到下面，最后变一列。
- 高度不足 760 时缩小价格、标题和图，不隐藏内容。
- 表格放不下时先藏次要列（`DataList` 的 `priority`），再在自己的框里横向滑。整页不能左右滑。
- 触屏不能有只有悬停才看得到的内容。
- 每个页面的浏览器测试都跑公共检查：`expect(await problemsByWindow(page)).toEqual({})`（`frontend/e2e/layout.ts`），在下面这些宽度里查文字被切、相邻两格贴在一起、按钮文字折成两行、触屏按钮小于 40、整页横向滚。触屏的一遍另开 `hasTouch`、`isMobile` 的页面。
- 完工前中英文都看：2560、2000、1440、1366、1100；平板 1180×820、820×1180、分屏 590；切换点两侧 699/701、999/1001、1359/1361。

## 五种状态

每一块数据都要写全。标题一直在，占位和内容一样高，数据到了页面不跳。

| 状态 | 怎么写 | 注意 |
|---|---|---|
| 加载中 | `ReadState` 的 `skeleton`；结论用 `ConclusionSkeleton` | 数据回来了但服务器还在取，传 `pending`，不能显示成“没有数据” |
| 没有数据 | `ReadState` 的 `empty` | 写清为什么没有、下一步能做什么 |
| 读取失败 | `ReadState` 自带原因和重试 | 已有内容时刷新失败，内容留着，只加一行提示 |
| 行情延迟 | 页面顶上 `QuoteNotice kind="delayed"` | 写明延迟多久、数据时间 |
| 休市 | 页面顶上 `QuoteNotice kind="closed"` | 写明是哪一天的收盘价、下次何时开市 |

```tsx
<Card id="recent" title={t("…")} updating={useUpdating(query)}>
  <ReadState read={query} skeleton="list"
    empty={(data) => !data.rows.length && { title: t("…"), reason: t("…") }}>
    {(data) => <DataList label={t("…")} rows={data.rows} rowId={rowId} columns={columns} />}
  </ReadState>
</Card>
```

换股票、换筛选时，旧回答不能盖住新选择：保留旧内容用 `keepAcross`，写入后再跳转先问 `stillAt`（`check-reads` 会查）。

## 加一个新页面

1. 选骨架，从目录页抄这种骨架的示例；没有把握时，看一个用同一种骨架的现有页面。
2. 把示例的假数据换成接口的读取，按上面两张表选组件，五种状态写全。页面本身和首屏的区块用 `lib/parts` 的 `part`，不用 `React.lazy`；只负责转到别的页面的旧地址用 `leadsTo`；弹层可以懒加载。
3. 文字写进所属的 `locales`，中英文都写。
4. 在 `App.tsx` 加路由。可选模块通过自己的 `index.tsx` 声明路由、入口和区块，公共代码不写它的名字；没装这个模块时页面不留空位。
5. 在 `frontend/e2e/pages.json`（可选模块在自己的 `e2e/pages.json`）加一行，写这一页的浏览器测试；只验证行为的用例登记在 `english-only.json`。

页面文件里应该只剩读取、文字和组件。开始写 `className` 里的颜色、字号或断点时，多半是选错了组件，或者缺一个组件。

## check-ui：不许再手写

`frontend/check-ui.mjs` 随前端单元测试运行（约 3 秒），查 `src` 下除组件和目录页以外的代码：

| 规则 | 查什么 |
|---|---|
| `button` `input` `select` `textarea` `table` | 裸的 HTML 控件和表格 |
| `size` `radius` `color` `time` | 任意值（`text-[11px]`、`rounded-[3px]`、`duration-[220ms]`）、原色类（`text-red-600`）、写死的颜色 |
| `card` | 手拼的卡片：`rounded` + `border` + `bg-card` |
| `breakpoint` | 自己写的断点：`md:`、`min-[…]:`、`@[…]:`、`(min-width: …)`。骨架除外 |
| `has` | `has-[…:not(:empty)]:` 这种问“里面有没有东西”的样式，和写在 `body` 上的 `body:has(…)`（`index.css` 里也不许）：它在样式表里时，每加一个元素整页都重算样式。改成直接加类或写一个 data 属性；要标在 `body` 上用 `lib/bodyMark` |

以前留下的按文件和规则记着个数（`frontend/check-ui.json`，可选模块记在自己的目录里），**只许减少**：

```bash
./iirp frontend node check-ui.mjs                      # 哪里多了
./iirp frontend node check-ui.mjs src/pages/Home.tsx   # 一个文件或目录里还剩哪些
./iirp frontend node check-ui.mjs --update             # 改掉一些以后，把存量降下来，一起提交
./iirp frontend node check-ui.mjs --accept <文件>      # 代码原样搬到了新文件时，记下它带来的
```

确实该这样写的，在这一行、上一行或元素的上一行写 `ui-ok: <理由>`，理由不能空。规则的正反例在 `frontend/tests/samples/ui.tsx`，改规则时一起补。
