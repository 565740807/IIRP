"""Prompt templates of each supplement kind, saved like the event prompts.

A saved template (``prompt_template`` with the kind as its kind) is user data and stays
until the user restores the default; when the built-in default is newer, the view says
so. The ``dividends`` defaults work in two steps, as the event prompts do: the AI first
lists its understanding and asks, and returns JSON only after the user confirms.
``{{gaps}}`` is replaced by one line per chosen gap (``GAP_LINE``); in the ``index_dates``
defaults, by one line per chosen membership change (``CHANGE_LINE``).
"""
from datetime import datetime, timezone

from sqlalchemy import select

from iirp.db import session
from iirp.messages import UserError
from iirp.models import (
    DividendSupplement,
    IndexAnnouncement,
    PromptTemplate,
    SupplementNone,
    now,
)
from iirp.supplement.kinds import Kind, kind

MAX_TEXT = 20000

_FORMAT = ('{"dividends":[{"ticker":"ACN","ex_date":"2025-10-09","amount":1.63,"currency":"USD",'
           '"pay_date":"2025-11-14","kind":"regular","source":"…","url":"https://…",'
           '"uncertain":false,"note":"…"}],'
           '"none":[{"ticker":"…","from":"2025-06-01","to":"2025-12-31","source":"…",'
           '"url":"https://…","note":"…"}]}')

_ZH = f"""请帮我核对股票的现金分红（除息）记录，用来补上我的行情数据里缺的几次。这项工作需要联网搜索：如果你不能上网，请直接告诉我并停止。只写你能找到出处的信息，不要编造日期、金额或链接。

要核对的区间（按我已有数据的派息节奏估计）：
{{{{gaps}}}}

第一步：先确认，先不要输出 JSON。
用一个简短的表列出你的理解：每只股票在区间里的每一次除息日、每股金额、币种、发放日、常规还是特别分红，以及出处。然后把所有不确定的地方逐条编号提问：指的是哪家公司或哪类股票、除息日是美国上市交易所的还是其他市场的、金额是否已经按之后的拆股调整过等。有疑问就问，不要猜。等我回复。

第二步：我确认之后，只返回一个 ```json 代码块，里面是一个 JSON 对象，代码块外面不要写任何文字。字符串里除了 \\" 和 \\\\ 以外不要用反斜杠：网址、冒号、句点、$、% 等一律原样写。格式：
{_FORMAT}

字段说明：
- ticker：股票代码，大写。
- ex_date：美国上市交易所（NYSE / Nasdaq）的除息日，YYYY-MM-DD（2024-05-28 起通常与登记日是同一天）。不是公告日、登记日或发放日。
- amount：当时公告的每股现金金额，不要按之后的拆股调整。
- currency：实际支付的币种，例如 USD。
- pay_date：可选，发放日。
- kind：regular（常规分红）或 special（特别分红）。
- source、url：出处名称和可以打开的 http/https 链接。优先公司新闻稿、投资者关系页、SEC 申报附件，其次交易所或数据商页面。
- uncertain：可选，我确认之后这一条仍有疑问时写 true，并在 note 里说明原因；没有疑问就省略。
- note：可选，其他说明。
- none：可选。区间里确实没有派息时，写 ticker、from、to（YYYY-MM-DD）和出处，不要用 dividends 硬凑。

要求：每次除息一条，按日期从早到晚排列；查不到的直接省略。"""

_EN = f"""Help me check stocks' cash dividend (ex-dividend) records, to fill a few that my price data lacks. This needs web search: if you cannot browse the web, say so and stop. Write only what you can cite from a source you actually found; never invent dates, amounts or links.

Ranges to check (estimated from the payment rhythm in my data):
{{{{gaps}}}}

Step 1: confirm first; do not output any JSON yet.
List your understanding in a short table: each ex-dividend date of each stock in its range, the cash amount per share, the currency, the payment date, regular or special, and the source. Then ask numbered questions about everything you are unsure of: which company or share class is meant, whether an ex-date is the US listing's or another market's, whether an amount was already adjusted for later splits. Ask; do not guess. Wait for my reply.

Step 2: only after I confirm, return exactly one ```json code block containing one JSON object, with no text outside it. Inside strings, use no backslashes other than \\" and \\\\: write URLs, colons, periods, $ and % as they are. Format:
{_FORMAT}

Fields:
- ticker: the stock symbol, upper case.
- ex_date: the ex-dividend date on the US listing exchange (NYSE / Nasdaq), YYYY-MM-DD (since 2024-05-28 usually the same day as the record date). Not the declaration, record or payment date.
- amount: the cash amount per share as announced at the time, not adjusted for later splits.
- currency: the currency actually paid, for example USD.
- pay_date: optional, the payment date.
- kind: regular or special.
- source, url: the publisher and a working http/https link. Prefer the company's press release, investor relations page or SEC filing exhibits, then exchange or data provider pages.
- uncertain: optional; true if anything about this entry is still in doubt after my confirmation, with the reason in note. Omit it otherwise.
- note: optional, anything else.
- none: optional. When a stock truly paid nothing in a range, give ticker, from, to (YYYY-MM-DD) and the source instead of forcing an entry into dividends.

One entry per ex-dividend date, sorted by date. Leave out anything you cannot find."""

# A prompt names at most 20 gaps. A gap lacks about 2.5 payments on average (a few lack
# far more), each a table row in the first answer and a JSON entry of about 250
# characters in the second, each looked up on its own: 20 gaps keep an answer near 50
# entries (about 13 KB, some 4,000 tokens), which a chat AI writes in one reply.
DIVIDENDS = Kind("dividends", {"zh": _ZH, "en": _EN}, datetime(2026, 11, 4, tzinfo=timezone.utc),
                 (DividendSupplement, SupplementNone), batch=20)

# One line per chosen gap in {{gaps}}.
GAP_LINE = {
    "zh": "{symbol}（{name}）：{after} 之后、{before} 之前，按约 {cadence} 天的节奏预计缺 {missing} 次"
          "（约 {expected}）",
    "en": "{symbol} ({name}): after {after} and before {before}, about {missing} missing at a "
          "rhythm of about {cadence} days (around {expected})",
}
GAP_SEPARATOR = {"zh": "、", "en": ", "}


_INDEX_FORMAT = ('{"changes":[{"index":"sp500","ticker":"ABC","action":"add",'
                 '"announced_on":"2024-03-01","announced_session":"post",'
                 '"effective_on":"2024-03-18","source":"…","url":"https://…",'
                 '"uncertain":false,"note":"…"}]}')

_INDEX_ZH = f"""请帮我查标普 500 / 纳斯达克 100 指数成分股调整的公告日期。这项工作需要联网搜索：如果你不能上网，请直接告诉我并停止。只写你能找到出处的信息，不要编造日期或链接。

要查的成分变动（来自我保存的成分名单；名单里的日期可能是生效日，也可能是我看到新名单的日子，比生效晚最多一周）：
{{{{gaps}}}}

第一步：先确认，先不要输出 JSON。
用一个简短的表列出你的理解：每一次变动的公告日、公告是在美股常规交易时段之前、之中还是收盘之后发布的、生效日，以及出处。然后把所有不确定的地方逐条编号提问：指的是哪家公司或哪类股票、是否其实是改代码或换股而不是调整成分、名单里的日期与公告里的生效日是否对得上等。有疑问就问，不要猜。等我回复。

第二步：我确认之后，只返回一个 ```json 代码块，里面是一个 JSON 对象，代码块外面不要写任何文字。字符串里除了 \\" 和 \\\\ 以外不要用反斜杠：网址、冒号、句点、$、% 等一律原样写。格式：
{_INDEX_FORMAT}

字段说明：
- index：sp500（标普 500）或 nasdaq100（纳斯达克 100），照抄上面的写法。
- ticker：股票代码，大写，照抄上面的写法。
- action：add（调入）或 remove（移出），照抄上面的写法。
- announced_on：指数公司（S&P Dow Jones Indices 或 Nasdaq）发布这次调整的日期，美国东部时间，YYYY-MM-DD。不是生效日，也不是媒体转载的日期。
- announced_session：公告发布在当天美股常规交易时段的 pre（开盘前）、intraday（盘中）、post（收盘后）；查不到写 unknown。
- effective_on：公告里写的生效日（成为或不再是成分股的第一个交易日），YYYY-MM-DD。
- source、url：出处名称和可以打开的 http/https 链接。优先指数公司的新闻稿，其次交易所或公司公告、可靠的财经媒体。
- uncertain：可选，我确认之后这一条仍有疑问时写 true，并在 note 里说明原因；没有疑问就省略。
- note：可选，其他说明（例如因并购被替换、同时调入的其他公司）。

要求：每次变动一条，按公告日从早到晚排列；查不到的直接省略。"""

_INDEX_EN = f"""Help me find when changes to the S&P 500 and Nasdaq-100 were announced. This needs web search: if you cannot browse the web, say so and stop. Write only what you can cite from a source you actually found; never invent dates or links.

Changes to check (from my saved member lists; a list date is either the effective date or the day I saw a new list, up to a week after the change took effect):
{{{{gaps}}}}

Step 1: confirm first; do not output any JSON yet.
List your understanding in a short table: for each change, the announcement date, whether it came before, during or after the regular US session, the effective date and the source. Then ask numbered questions about everything you are unsure of: which company or share class is meant, whether it was really a ticker change or a share exchange rather than an index change, whether the list date fits the announced effective date. Ask; do not guess. Wait for my reply.

Step 2: only after I confirm, return exactly one ```json code block containing one JSON object, with no text outside it. Inside strings, use no backslashes other than \\" and \\\\: write URLs, colons, periods, $ and % as they are. Format:
{_INDEX_FORMAT}

Fields:
- index: sp500 (S&P 500) or nasdaq100 (Nasdaq-100), as written above.
- ticker: the stock symbol, upper case, as written above.
- action: add or remove, as written above.
- announced_on: the day the index provider (S&P Dow Jones Indices or Nasdaq) announced the change, US Eastern time, YYYY-MM-DD. Not the effective date, nor the day media repeated it.
- announced_session: when on that day it came out relative to the regular US session: pre (before the open), intraday, post (after the close); unknown if you cannot find it.
- effective_on: the effective date the announcement gives (the first trading day as a member, or no longer one), YYYY-MM-DD.
- source, url: the publisher and a working http/https link. Prefer the index provider's press release, then exchange or company announcements and reliable financial media.
- uncertain: optional; true if anything about this entry is still in doubt after my confirmation, with the reason in note. Omit it otherwise.
- note: optional, anything else (for example replaced after an acquisition, or added together with another company).

One entry per change, sorted by announcement date. Leave out anything you cannot find."""

# A prompt names at most 50 changes: one JSON entry each, of about 330 characters with
# its source and link (about 17 KB, some 5,000 tokens for 50), plus a table row each in
# the first answer, which a chat AI writes in one reply. A rebalance seldom changes more
# than ten members, so a batch holds several announcements to look up.
INDEX_DATES = Kind("index_dates", {"zh": _INDEX_ZH, "en": _INDEX_EN},
                   datetime(2026, 11, 4, tzinfo=timezone.utc), (IndexAnnouncement,), batch=50)

# One line per chosen change in {{gaps}}.
INDEX_NAME = {"zh": {"sp500": "标普 500", "nasdaq100": "纳斯达克 100"},
              "en": {"sp500": "S&P 500", "nasdaq100": "Nasdaq-100"}}
NAME = {"zh": "（{name}）", "en": " ({name})"}
DATE_KIND = {
    "zh": {"effective": "生效日", "observed": "看到新名单的日子，比生效晚最多一周"},
    "en": {"effective": "effective date", "observed": "day a new list showed it, up to a week "
                                                      "after it took effect"},
}
CHANGE_LINE = {
    "zh": {"add": "index={index}（{index_name}）、action=add（调入）、ticker={ticker}{name}："
                  "名单里的日期 {date}（{kind}）",
           "remove": "index={index}（{index_name}）、action=remove（移出）、ticker={ticker}{name}："
                     "名单里的日期 {date}（{kind}）"},
    "en": {"add": "index={index} ({index_name}), action=add, ticker={ticker}{name}: "
                  "list date {date} ({kind})",
           "remove": "index={index} ({index_name}), action=remove, ticker={ticker}{name}: "
                     "list date {date} ({kind})"},
}


def _template(found: Kind, language: str):
    if language not in found.defaults:
        raise UserError("supplement.prompt.language_unknown", language=language)
    return found.defaults[language]


def _view(found: Kind, language, row):
    default = _template(found, language)
    return {"kind": found.key, "language": language, "text": row.text if row else default,
            "is_default": row is None, "default_text": default,
            "default_changed": row is not None and row.updated_at < found.defaults_changed
            and row.text != default,
            "updated_at": row.updated_at.isoformat() if row else None}


def template_text(s, key, language):
    """The saved template, or the built-in default."""
    found = kind(key)
    row = s.get(PromptTemplate, (key, language))
    return row.text if row else _template(found, language)


def get_prompt(key, language):
    found = kind(key)
    with session() as s:
        return _view(found, language, s.get(PromptTemplate, (key, language)))


def save_prompt(key, language, text):
    found = kind(key)
    _template(found, language)
    if not isinstance(text, str) or not text.strip():
        raise UserError("supplement.prompt.empty")
    if len(text) > MAX_TEXT:
        raise UserError("supplement.prompt.too_long", max=MAX_TEXT)
    with session() as s, s.begin():
        row = s.scalar(select(PromptTemplate).where(
            PromptTemplate.kind == key, PromptTemplate.language == language).with_for_update())
        if row is None:
            row = PromptTemplate(kind=key, language=language)
            s.add(row)
        row.text, row.updated_at = text, now()
        s.flush()
        return _view(found, language, row)


def reset_prompt(key, language):
    found = kind(key)
    _template(found, language)
    with session() as s, s.begin():
        row = s.get(PromptTemplate, (key, language))
        if row is not None:
            s.delete(row)
    return _view(found, language, None)
