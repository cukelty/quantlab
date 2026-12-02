# 35 · 剩余问题整改方案

范围：`docs/34-full-audit.md` §5 里"没修/待拍板"的五项（#24–#28）。
明确不含 #3/#13（PIT 成分、单日快照噪声）——那是数据工程，另有排期，不在本次。

目标不是"把清单勾掉"，而是每一项都能回答三个问题：**改了什么、怎么证明改对了、失败怎么退。**

> **状态：已实施并通过评审（2026-12-02）。** 五项全部落地，`pytest` 207 passed，前端 `build` + `lint` 通过。
> 评审（安全/后端架构评审）纠正了两处原始判断，已按纠正改代码：
>
> 1. **`000792` 不是脏数据。** +306% 发生在 2021-08-10，前一段停牌 468 天（2020-04-29→2021-08-10），
>    复权因子 7.9118→7.9117 几乎不变，成交量是前 60 日中位数的 23 倍——这是真实复牌事件。
>    原 `audit_frame` 把它判成"数据本身有问题"是误判。
> 2. **引擎没有预热期。** `storage.load_panel` 用 `BETWEEN start AND end` 取数，窗口之前的数据不会进入计算。
>    因此门禁窗口就是 `[start, end]`，原方案里"向前多看 500 天"是在判断根本不会被加载的数据。
>
> 另吸收了评审对 W5 的三点意见：审计过滤必须在 SQL 层做（先 LIMIT 再过滤会让成员看到空页）；
> `client_order_id` 不能只用账户前 6 位；首个管理员建立时要把历史 `local/NULL` 数据划归给他。

> **二次评审补强（2026-12-02）**：评审返回时部分意见针对的是已修的旧版本（000792 已改 `resumption`、
> 预热已去掉、前端已删 Bearer、export 已过 `require_visible`），逐条核对后只对仍然成立的做补强：
>
> - 实盘审计：可见性判断从"展开全部订单 id"改为按账户走子查询，避免订单上千条时撞 SQLite 参数上限；补"全局 200 条之后仍能看到自己旧条目"的用例。
> - CSRF：不再复用 `cors_origins`（开发端口不该成为生产可信源），新增独立 `csrf_trusted_origins`；无 Origin 时用 `Sec-Fetch-Site` 拒绝 cross-site/same-site；Vite 代理保留原始 Host，开发态仍同源。
> - 登出：Bearer 和 cookie 两个 token 都作废，避免"登出了另一条会话还活着"。
> - 结论墙：共享编辑保留，删除改为管理员专属——文案声明覆盖不了破坏性操作。

---

## W1（#24）质量门禁改成按回测窗口判定

**现状**：`gate()` 只看 `datasets.quality`，而它是按**全部历史**体检出来的。
`000792` 因 2020–2021 年的一次复权后异动 + 468 天缺口被判 `broken`，导致 2022 年之后的回测也把它排除。
两个后果：用未来才知道的问题否决过去（方向偏保守但仍是信息泄漏）；补一次数据，历史回测结果会静默改变。

**方案**

1. `audit_frame()` 在返回 `issues`（给人看）之外，新增结构化 `spans`（给机器算）：

   ```json
   [{"kind": "gap", "start": "2020-05-12", "end": "2021-08-23",
     "severity": "warn", "note": "行情缺口 468 天"},
    {"kind": "extreme_move", "start": "2021-08-23", "end": "2021-08-23",
     "severity": "broken", "note": "复权后单日 +306%"}]
   ```

   - 有明确日期的（缺口、异动、复权因子跳变、坏 OHLC/收盘价）落成区间；
   - 没有日期的（无数据、样本过少）不落 span，保持"整段拦截"。

2. `datasets` 加列 `issue_spans TEXT`（JSON）；启动时 `ALTER TABLE` 幂等补齐；写 `datasets` 的两处（同步、体检）都写这一列。
   老数据没有 spans → 维持现状（broken 就拦），不做激进放开。

3. `gate(symbols, start, end)`：

   - `quality != broken`：放行；`warn` 且 span 与窗口相交才提示；
   - `broken` 且有 spans：**只有 severity=broken 的 span 与 `[start, end]` 相交才拦**，否则放行并在 `data_bias` 记一条"窗口外问题已忽略"；
   - `broken` 且无 spans（老数据/无日期问题）：照旧拦。

4. `backtest/service.py` 调 `gate` 时传入实际区间；`data_bias.quality` 增加 `window_scoped: true` 和 `ignored_outside_window` 列表。

**验收**

- 单测：构造"缺口在窗口外"的 span → 放行；"异动在窗口内" → 拦截；无 spans 的 broken → 拦截。
- 真实数据：`000792` 在 2019–2023 仍被拦，在 2022–2026 被放行；用 `buy_hold` 跑一次确认成员数变化且结果可解释。
- 回归：`pytest` 全绿；`docs/20` 的体检口径说明补一句"门禁按窗口"。

**风险（已按评审修正）**：本来的担心是"早期数据错误带进预热期"，但引擎只加载 `[start, end]`，
不存在预热期，该风险不成立。实际风险剩下两个：

- 复牌首日异动被误判成脏数据 → 已加"长缺口（≥60 天）+ 放量（≥前 60 日中位数 3 倍）"分类，记 `resumption`（warn），不再 broken；
- 生产库已有 815 条 dataset 记录没有 spans → 必须回填一次 `audit.audit_all()`，否则老记录仍按整段拦截。

---

## W2（#25）结论墙：明确声明为全局共享

**现状**：`data/meta/findings.json`，无用户维度。多人部署时成员会疑惑"为什么能看到别人的结论"。

**方案**：不改存储（结论是研究笔记，共享是合理设计），改**表达**：

- 结论墙页头加一行说明："全局共享：所有账号看到同一份结论，编辑会互相覆盖"；
- `README` 与 `docs/08` 的账户章节写明这条边界；
- 后端 `GET /api/findings` 返回体加 `"scope": "global"`，前端据此显示，而不是写死文案。

**验收**：页面可见说明；接口字段存在；无测试影响。

**风险**：几乎没有。真正的"按人隔离"需要建表 + 迁移，收益低，不做。

---

## W3（#26）会话改为 HttpOnly Cookie，保留 Bearer 兼容

**现状**：登录只返回 token，前端存 `localStorage`；中间件却支持 `ql_session` cookie（死代码）。
token 可被任意 XSS 读走；同时 `ql_session` 的存在说明原设计就想用 cookie。

**方案**

1. 登录：`Set-Cookie: ql_session=<token>; HttpOnly; SameSite=Lax; Path=/; Max-Age=<会话 TTL>`。
   `Secure` 在 https 下自动加（本地 http 不加，否则 cookie 不生效）。
2. 登出：`Delete-Cookie` + 作废会话。
3. 前端：不再把 token 写 localStorage，也不再发 `Authorization`；同源 `fetch` 自动带 cookie。
   老 token 仍可用 Bearer 访问（脚本/测试不受影响）。
4. CSRF：cookie 鉴权的**写请求**（POST/PUT/PATCH/DELETE）校验 `Origin`/`Referer`：
   - 有 Origin：必须命中 `cors_origins` 或与 `Host` 同源；
   - 无 Origin（curl）：放行（CSRF 只发生在浏览器）；
   - 不匹配 → 403。
   `SameSite=Lax` 是第一道，Origin 校验是第二道。
5. `auth/status` 不变；`/api/auth/login` 本身不受 CSRF 校验（此时还没有会话）。

**验收**

- 单测：登录响应带 `HttpOnly` cookie；带 cookie 的写请求缺 Origin 可通过、跨站 Origin 被 403；Bearer 流程不受影响。
- 手工：浏览器登录 → 刷新仍在线 → 登出后 401。
- `test_p4_auth` 全部通过（它们用 Bearer）。

**风险**：Vite dev 代理下 Origin 是 `localhost:5173`、后端 Host 可能是 `127.0.0.1:8000`。
缓解：Origin 校验同时接受 `settings.cors_origins`，而它默认就含 5173 两个地址。

---

## W4（#27）前端类型与 lint 真正生效

**现状（已实测）**：`tsconfig` 是 `strict:false`；`npm run build` 用 `tsc -b --noCheck` **跳过类型检查**。
关掉 `--noCheck` 后当前代码只有 **1 个类型错误**（`Applicability.tsx` 的 `color`）；开 `strict` 后 **2 个**（`VerdictCard.tsx` 的 `best` 可能为 null）。
所以这不是"173 个 any 的大工程"，是一个下午能收口的事。

**方案**

1. 修 3 个类型错误；`tsconfig` 开 `strict: true`、`noUnusedLocals`、`noUnusedParameters`（先量，若报错多则只开 strict）。
2. `build` 改为 `tsc -b && vite build`，让 CI 真正卡类型。
3. 加 ESLint flat config：`@eslint/js` + `typescript-eslint` recommended + `eslint-plugin-react-hooks`；
   `no-explicit-any` 先设 `warn`（173 处，不阻塞），`react-hooks/rules-of-hooks` 设 `error`。
4. `npm run lint` 入 CI；修掉 lint 报的**真问题**（hooks 依赖、未使用变量），纯风格项保持 warn。

**验收**：`npm run build`、`npm run lint` 均过；`tsc` 无错；CI 配置更新。

**风险**：`noUnusedLocals` 可能牵出一批历史变量，逐条删即可；若超过 50 条，降级为 warn，不硬卡。

---

## W5（#28）实盘按账户归属隔离，恢复成员可用

**现状**：上一轮为堵越权把实盘收成"管理员专属"。这解决了安全，但把成员的正常需求也堵了：
成员有自己的纸面账户，却不能生成自己的实盘清单。

**方案**：不新增 `user_id` 列，直接复用纸面账户的 owner（实盘单本来就挂在 `account_id` 上）。

1. `live.service` 每个入口先 `paper.require_visible(account_id)`；
   按 `client_order_id` 操作的，先查 `live_orders.account_id` 再校验。
2. `GET /audit`：非管理员只返回 `ref` 属于"自己可见账户或这些账户的订单"的条目；
   `audit/verify`（全链校验）与 `reconcile` 保持管理员专属——前者是全局完整性，后者是人工对账动作。
3. 前端恢复"实盘清单"菜单给所有登录用户；管理员额外看到全链校验入口。
4. 哈希链不动：过滤只发生在读取层，`hash` 仍覆盖全链。

**验收**

- 单测：成员 A 不能 preview/fill/export 成员 B 的账户；A 能操作自己的；管理员不受限。
- 审计过滤：B 的条目不出现在 A 的 `/audit` 结果里，但 `verify` 仍能证明全链完整。
- 手工：两个账号各建纸面账户，互看不到对方的单。

**风险**：`live_audit.ref` 对 `fill/cancel` 存的是订单 id，不是账户 id。
缓解：过滤时把"可见账户的全部订单 id"一并算进白名单（一次查询，账户数量很小）。

---

## 执行顺序

1. W3（鉴权）→ 因为后面手工验证都要登录态；
2. W5（实盘隔离）→ 依赖 W3 的 cookie 会话做双账号验证；
3. W1（门禁）→ 独立，但改动最深，留足测试时间；
4. W4（前端）→ 独立，最后收口；
5. W2（文案）→ 随手。

每步一个 commit，跑 `pytest` + `npm run build` + 对应手工验证；全部完成后再跑一次
`scripts/audit/prefix_invariance.py`，确认引擎行为没被 W1 改坏（策略侧应仍是 15/15 零差异）。

## 回滚

- W1：`gate` 保留旧签名兼容（`start/end` 缺省时行为与现在一致），出问题可只回退调用点；
- W3：Bearer 始终可用，回退只需前端恢复 localStorage；
- W5：把 `_require_access()` 换回管理员门禁即可；
- W4：`strict` 单独一个 commit，可单独 revert。

## 不做

- PIT 成分（#3/#13）：数据工程，另排；
- 结论墙按人隔离：共享是设计意图；
- 给 `live_*` 加 `user_id`：用账户 owner 已经够，迁移两张表的收益不成立。
