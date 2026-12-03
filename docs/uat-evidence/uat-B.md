# UAT 测试报告 · 角色 B：量化投资发烧友（研究 / 因子型）

- 测试时间：2026-12-03（Asia/Shanghai）
- 被测服务：`http://127.0.0.1:8000`（FastAPI，后端 uvicorn，见 `scripts/start.sh`）
- 测试账号：`uat_quant`（member，`u_bc8d62e9aa20`）；**全程只使用该账号 token**，未查、未改 `uat_trader`（`u_9ccfea290100`）与 `uat_admin`（`u_5d99ea2c65b4`）的数据，未调用任何管理员接口（market sync / jobs / audit verify / universe import），未重启服务、未改仓库代码、未做 git 操作。
- 证据落盘目录：`/tmp/uatB_evidence/`（任务 / 回测 / 扫描 / 样本外 / 对比 / 归因 / 报告 HTML 原件）。
- 说明：本报告所有结论均来自 HTTP 实测；代码只读引用用于定位根因，文件:行号已标注。跑不通的地方贴了报错原文，未做粉饰。

---

## 1. 人格画像（3 行）

- 我自己写策略、上传库、跑因子 IC、做参数扫描和样本外验证，再把几组实验放在一起归因对比，最后把带证据的结论分享给导师/同事。
- 我最关心：schema 与默认值是否严谨、批量实验效率、可信度评级（DSR / PBO / holdout 干净度）、每个数字能不能三个月后原样复原。
- 我会读代码，但默认行为是"用系统"；如果某个流程在界面/接口上走不通，我先记为阻断，而不是自己改仓库绕过去。

---

## 2. 需求清单表

| 编号 | 需求 | 档位 | 为什么（B 角色视角） |
|---|---|---|---|
| B1 | 账号与数据隔离：成员只见自己的回测/实验/任务，读不到别人的 run，内置策略只读 | 必须 | 多人共用一套库，串号会直接污染研究结论；也是最基本的权限底线 |
| B2 | 策略创建 / 上传 / 版本管理：建策略、写代码、写 schema、写说明、看 git 历史与 diff | 必须 | 策略是代码，要可 diff、可回滚、可追溯到具体 commit |
| B3 | 回测执行与失败留痕：能跑通；跑挂时错误可定位（策略/参数/堆栈），失败有记录可复盘 | 必须 | 策略代码写错是常态，定位不了错误就没法迭代；不留痕等于白跑 |
| B4 | 因子有效性分析：IC / RankIC / t 值（含 NW 修正）/ 分层收益 / 单调性 / 衰减 | 重要 | 先判断"这个信号值不值得做成策略"，再谈参数和择时 |
| B5 | 参数扫描：批量组合回测、给出最优组合、DSR 等多重检验修正、重复提交命中缓存 | 必须 | 扫几十组是日常；既要快，也要能区分"真信号"和"试出来的运气" |
| B6 | 样本外 / walk-forward：滚动切分、每折训练/测试区间、样本外夏普与换手、保留率 / PBO | 必须 | 整段历史挑最优参数是前视；没有样本外验证的夏普不能对外讲 |
| B7 | 实验对比：多次回测同表对照，标清池子/基准/引擎/成本，不可比时给告警 | 重要 | 不同前提的曲线放在一张表里排名，等于把不同年份的体检报告混着比 |
| B8 | 可信度评级与归因：A/B/C 评级、checks/blockers、holdout 干净度、四因子归因、库级多重检验 | 必须 | 回答"这条结论现在能不能拿去做决策"，并看穿超额到底是 beta 还是 alpha |
| B9 | 结论可追溯 / 可复现：快照指纹、引擎版本、参数原文、代码版本 commit、result.json 路径；改代码后旧缓存不能冒充新结果 | 必须 | 三个月后要能复原这个数字；代码变了数字却没变，是最危险的一类缓存事故 |
| B10 | 报告分享交付：生成只读链接，匿名可看关键指标；错 token / 过期 / 撤销后应拒绝访问 | 重要 | 结论要能发给导师/同事看，同时不能靠猜 run_id 就翻到别人的报告 |

---

## 3. 逐场景实测表

### 场景 1 · 隔离自检

| 操作原文 | 真实结果（关键字段 / 数字 / 耗时） | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `GET /api/auth/me`（Bearer uat_quant token） | 200；`id=u_bc8d62e9aa20, username=uat_quant, role=member, expires_at=2026-12-10T08:13:39, auth_required=true` | `/tmp/uatB_evidence/s1_*` | 满足 | — |
| `GET /api/backtest/runs?limit=50` | 成员名下回测 `count=0` | 实测响应 | 满足（初始为空） | — |
| `GET /api/experiment/saved` | `[]` | 实测响应 | 满足（初始为空） | — |
| `GET /api/system/tasks` | `[]` | 实测响应 | 满足（初始为空） | — |
| `GET /api/backtest/runs/e760b3a07cfdebf8`（他人 run，DB 属主 `u_5d99ea2c65b4`，buy_hold/success） | HTTP **404**，`{"detail":"回测不存在"}`；未泄露任何指标 | `s1_foreign_run.txt`；DB 只读核对：该 run 存在且属主为 admin | 满足 | 越权读他人 run 被挡在 404 |
| `GET /api/strategy` | 共 **18** 个内置策略，全部 `owned=False, has_guide=True`，版本形如 `6970230-b47581` | `s1_strategies.txt` | 满足 | 数量与任务预期（18）一致 |
| `PUT /api/strategy/mom_20d/code`（尝试改内置策略代码） | HTTP **403**，`{"detail":"「mom_20d」是共享策略，不能直接修改。请先复制到我的策略再改。"}` | `s1_put_code_403.txt` | 满足 | 内置代码未被污染（事后核对 `strategies/mom_20d/` 未变） |
| `PUT /api/strategy/mom_20d/schema`、`PUT /api/strategy/mom_20d/info` | 均 HTTP **403**，同上文案 | `s1_put_schema.txt`、`s1_put_info.txt` | 满足 | schema/描述同样只读 |

### 场景 2 · 写一个自己的策略并上传（`uat_rev5`：5 日反转）

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/strategy`，逐 probe 非法 ID：`AB` / `a` / `ab 1` / `中文id` / `a.b` | 均 HTTP **400**，`{"detail":"非法策略 ID: …"}`；正则 `^[a-z0-9_\-]{2,40}$`（`repository.py:18`） | `s2_id_probe.txt`；代码 `repository.py:41-43` | 满足 | ID 约束在校验层拦住，报错是中文 |
| 合法 ID `ab-1`（连字符） | HTTP 200，创建成功（探针遗留，保留待复核） | `s2_probe_detail.json` | 满足 | — |
| `POST /api/strategy` body `{id:"uat_rev5", name:…, template:"mom_20d", description:…}` | HTTP 200；首版 commit `2257946`；返回 `guide_issues:["uat_rev5: 缺少 guide（中文说明）"]` | `s2_create.json` | 部分满足 | **创建不强制 guide**：缺 guide 不会被拒；`CreateRequest`（`router.py:13-17`）根本没有 guide 字段 |
| `PUT /api/strategy/uat_rev5/code`（反转实现：`-pct_change(lookback)`，截面升序取 top_n，成交额下限过滤） | HTTP 200；新 commit `d25be8c`；版本 `d25be8c-449e5a`；历史 2 条 | `s2_code_put.json` | 满足 | 代码保存即 git commit，语法检查（compile）在保存前做 |
| `PUT /api/strategy/uat_rev5/schema`（故意传 `lookback: type=integer, default="5"` 字符串，类型自相矛盾） | HTTP **200**，schema 被静默接受，**保存侧没有任何自洽性校验** | 实测；对比 `service.py:126-132` | 不满足（体验/健壮性） | 类型/default 不符、required 缺省等问题要拖到回测参数校验才暴露，离录入点远 |
| `PUT /api/strategy/uat_rev5/schema`（恢复正确 schema：lookback int=5[1,60]、top_n int=20[1,50]、min_amount number=3e7、rebalance enum monthly） | HTTP 200 | 实测 | 满足 | — |
| `PUT /api/strategy/uat_rev5/info`（名称/描述） | HTTP 200 | 实测 | 满足 | 注意：该次"更新策略描述"提交未出现在 versions 列表（见发现 #8 旁注） |
| `GET /api/strategy/uat_rev5/versions` | 真实 git 历史：commit / date / message 逐条返回（schema×2、code、create） | 实测 | 满足 | 历史可追溯 |
| `GET /api/strategy/uat_rev5/diff` | `{"diff":""}`（提交后工作区与 HEAD 一致，恒为空） | 实测；代码 `repository.py:226-231` | 部分满足 | **diff 只对比"工作区 vs HEAD"**，不支持"上一版 vs 当前版"；版本对照只能靠 `/file?commit=` |
| `GET /api/strategy/uat_rev5/file?commit=2257946` | 可取回首版模板代码 | 实测 | 满足 | 旧版本代码可回读 |
| guide 段录入 | **API 没有写 guide 的路由**（router 无 `PUT /guide`；`guide.py` 只做校验与摘要） | 代码 `strategy/router.py` 全量；`guide.py:14-56` | 不满足（审计/体验） | 自建策略 `has_guide=False`、详情一直报"缺 guide"，但研究者没有录入入口；说明书口径无法在系统内闭环 |

### 场景 3 · 跑通与跑挂

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/backtest/run`（uat_rev5，demo，2023-01-01~2026-11-30，默认参数） | 任务 `bd342664e0ad` **failed**，0.83s；`error="uat_rev5"`；**runs 表不留记录** | `s3_run_good.json`；后端日志 traceback：`service.py:57 get_strategy → repository.py:79 read_meta → FileNotFoundError: uat_rev5` | **不满足（阻断）** | 成员账号下**自己新建的私有策略无法进入回测**（详见发现 #1）；内置策略对照可跑通 |
| 对照：`POST /api/backtest/run`（内置 `reversal_1m`，demo，同区间） | 任务 `80981dddeac2` **success**，4.89s；run `ec233e3f8de9ec33`；945 交易日，年化 -2.14%，夏普 -0.121，最大回撤 -21.65%，年换手 13.57 | `s3_run_builtin.json` | 满足（内置路径） | 引擎/撮合/落盘链路本身可用 |
| `POST /api/backtest/run`（不存在的策略 `no_such_strategy`） | 任务 `cff5868d7f7c` **failed**；`error="no_such_strategy"`；runs 列表仍为 0 | `s3_ghost_task.json` | 部分满足 | 失败只进 tasks 表；error 仅异常字符串，**无堆栈、无策略/参数定位**（堆栈只写日志，见发现 #4） |
| 故意写 bug 版本：`raise RuntimeError("boom")` 后再跑 | 任务 `5fdd81736225` **failed**，error=`uat_rev5`；**根本没走到策略代码**（在策略解析阶段就失败） | `s3_run_buggy.json` | 不满足 | 策略级崩溃的留痕路径在成员账号下无法实测（被发现 #1 挡住）；代码侧：子进程会把 traceback 写回（`worker.py:50-56`），扫描行内错误确实带堆栈（见场景 5） |
| 失败 run 是否在 `GET /api/backtest/runs` 留痕 | 不留：上述 3 次失败在 runs 表均无对应行；列表 count=0 | DB 只读核对 + API 列表 | 不满足（审计缺口） | 进入执行阶段之前的失败对研究者"不可见"，复盘时只剩 tasks 一条短错误 |

### 场景 4 · 因子分析

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `GET /api/factors` | 共 **13** 个因子：mom_20/60/120、mom_skip_5、reversal_5、vol_20/60、rsi_14、dist_high_60、ma_gap_20、volume_ratio_20、amplitude_20、liquidity_20 | `s4_factors.txt` | 满足 | — |
| `POST /api/factors/analyze`，`factors=[mom_20, reversal_5, vol_20]`，`universe=index:000300`，2024-01-01~2026-11-30，`horizon=20, groups=5` | HTTP 200，**耗时 2.2s**；300 只，664 个截面日。IC：`ic_mean=0.0236, ic_std=0.25, IR=0.094, t_stat=2.43, t_stat_nw=0.75, positive_ratio=0.56`；分层 `rank_corr=-0.4, top_minus_bottom=-0.005, verdict=分层无效`；Q1 组年化 24.67%、夏普 0.752 | `s4_analyze_hs300.json` | 基本满足 | ① 输出**没有换手字段**；② IC 只有 Spearman Rank IC，无 Pearson IC；③ 有 NW 修正 t 值（`analysis.py:30-64`），口径严谨，但缺一句"这个因子值不值得做"的汇总结论 |
| 能否支撑"因子值不值得做成策略"的判断 | 能给出 IC 均值/IR/NW-t/分层单调性/月度 IC/直方图/衰减曲线；但结论需要研究者自己综合，页面/接口不汇总 | 同上；`factor/service.py:31-53` | 部分满足 | 证据链基本齐，缺面向决策的一句话判定 |

### 场景 5 · 参数扫描 + 缓存

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/backtest/sweep`（uat_rev5，`lookback=[3,5,10] × top_n=[10,20]`，demo，短区间） | 任务 `00e28a2f1e23` **failed**，0.83s，`result=null`（同样被发现 #1 挡住） | `s5_sweep_rev5.json` | 不满足（阻断连带） | 自建策略的扫描在成员账号下跑不起来 |
| 对照：`POST /api/backtest/sweep`（内置 `reversal_1m`，同网格，demo，2023-01-01~2026-11-30） | 成功，**耗时 23.8s**；6 组合，成功 `n_trials=4`；最优 `lookback=5, top_n=20`，夏普 0.061，run `466b5c180367d0fe`；DSR `0.4297`，`sr0_ann=0.152`，`n_trials=4`，`periods=945`，`n_trials_scope="本次扫描的成功组合数，不含历史/其它策略的尝试"`；DSR 注记"可疑：更像是从很多次尝试里挑出来的" | `s5_sweep_builtin.json` | 满足（内置路径） | 多重检验口径写进结果，这点到位 |
| 逐组合指标 | 成功 4 组：(5,10) sharpe 0.047/run `6aa5cb2420c41144`；(5,20) 0.061/`466b5c180367d0fe`；(10,10) -0.253/`2966019705dc1da8`；(10,20) -0.042/`04c7362ba583451a`；失败 2 组（lookback=3）：`ValueError: min_periods 5 must be <= window 3`，行内错误带 worker 堆栈 | 同上 | 满足 | 组合级错误信息可定位 |
| 重复提交同一组参数（原样再扫一次） | **耗时 8.95s**（23.8s → 8.95s）；4 个成功组合 **run_id 完全相同**，命中 run 级缓存 | `s5_sweep_builtin_repeat.json` | 满足 | 缓存生效；但信号截面仍要重算，提速主要来自撮合/结果复用 |
| 扫描报错组合的落库 | 见发现 #5：2 个报错组合在 runs 表留下永久 `running` 孤儿行 | DB 核对 `968b80cd0fa469a5`、`835f1a306d7eb392` | 不满足（真 bug） | 列表会显示"正在跑"但永远不会结束 |

### 场景 6 · 样本外 / walk-forward

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/backtest/walkforward`（uat_rev5，`top_n=[10,20]`，demo，n_splits=3，train 12 月 / test 4 月） | 任务 `050e49088631` **failed**，error=`uat_rev5`（发现 #1 连带） | `s6_wf_rev5.json` | 不满足（阻断连带） | — |
| 对照：`POST /api/backtest/walkforward`（内置 `reversal_1m`，同参数） | 成功，**6.54s**；`n_windows=3`；样本外总收益 -6.28%，样本外年化 -6.61%，`avg_train_score=-0.328`，`avg_test_sharpe=-0.255`，`retention=null`，正收益窗口 1；PBO `0.333`（n_folds=3，mean_oos_rank=0.333，注记"选参很可能在拟合噪声"） | `s6_wf_builtin.json` | 满足（内置路径） | 折区间、训练/测试得分、退化度逐折都有记录 |
| 每折区间与换手 | 折1：train 2023-01-01~2023-12-31 / test 2024-01-01~2024-04-30，test_sharpe 1.914，`test_turnover=5.67`；折2：train 2023-05-01~2024-04-30 / test 2024-05-01~2024-08-31，sharpe -1.407，换手 7.31；折3：train 2023-09-01~2024-08-31 / test 2024-09-01~2024-12-31，sharpe -1.272，换手 6.00 | 同上 | 满足 | **`annual_turnover` 字段有值**（上一轮修过的"turnover 恒为 None"未复现；`walkforward.py:129` 取 `annual_turnover`） |
| 样本外结果是否落库 / 可回溯 | **不落 runs、不写 result.json**，只存在任务 `result` 里 | 代码 `service.py:1162-1220`；DB runs 无对应行 | 不满足（审计缺口） | 事后无法从回测列表/报告回溯一次 walk-forward，也不能生成分享链接（见发现 #12） |

### 场景 7 · 实验对比

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/experiment/saved`（name="B角色：反转策略 demo 对照"，run_ids=[ec233e3f8de9ec33, 466b5c180367d0fe]） | HTTP 200，实验 `20261203082122344c` | `s7_save.json` | 满足 | — |
| `GET /api/experiment/saved` | 列表 1 条，`owner_id=u_bc8d62e9aa20`，只见到自己的 | `s7_saved.json` | 满足 | 实验归属隔离正常 |
| `GET /api/experiment/compare?run_ids=ec233…,466b…` | 两行对照，含 `universe / benchmark / engine / cost` 列 + 12 项指标（年化/夏普/Sortino/回撤/Calmar/波动/超额/信息比/换手/胜率/费用等）+ 归一化净值曲线 | `s7_compare.json` | 部分满足 | **接口不产出"不可直接比较"告警**：混池子/混基准/混引擎/混成本并排展示时不提示（代码 `experiment/router.py:36-70` 无 warning 字段），见发现 #11 |

### 场景 8 · 可信度与统计口径

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `GET /api/backtest/multiple-testing` | HTTP 200；`n_trials=276`，Bonferroni 命中 0，BH 显著 32，raw p<0.05 命中 107，`sharpe_std=0.4061`，零假设期望最大夏普 `1.165`；basis 注明"只统计标准池 + success + 非 vector，p 值单边正态近似，未做持有期重叠修正" | `s8_multitest.txt` | 满足（成员可访问） | 库级统计聚合**全体用户**标准池 run，成员可见全库口径（设计如此，但返回里口径边界只有 basis 一段文字） |
| `GET /api/backtest/holdout-status` | HTTP 200；`holdout_start=2026-01-01`，纯留出集 run 6，跨边界 187，`spent=true`，注记"留出集已被用于研究，不再是干净样本外" | `s8_holdout.txt` | 满足（成员可访问） | 同上，全局口径 |
| `GET /api/backtest/runs/ec233e3f8de9ec33` · credibility | 评级 **C**，score 56；blockers：①"基准是自建等权（ew_bh），不能说跑赢大盘"；②"对同池等权基准超额 -8.95%（跑不赢同池等权买了不动）"；checks 含样本长度/数据完整/基准覆盖/撮合口径/成交可行性/holdout/归因 α 显著性 | `s8_run_detail.json` | 满足 | 评级理由逐条可查，blockers 单列 |
| 同 run · holdout | `used=true, contaminated=true, days=238`，注记"区间包含留出集 2026-01-01~2026-11-30" | 同上 | 满足 | 留出集污染被明确标注 |
| 同 run · attribution | 可归因；`alpha_annual=-0.0572, alpha_t=-1.5, r2=0.811`，β：mkt 0.882 / smb -0.245 / hml 0.371 / mom -0.294；VIF 已给；注记"α 的 t 值按 NW(lag=3)，|t|≥2 才算分得清" | 同上 | 满足 | 归因口径透明 |
| `POST /api/backtest/runs/ec233…/attribution`（重算归因，不重跑回测） | HTTP 200，返回归因块（β/α/贡献度/MDE/VIF） | `s8_attribution.json` | 满足 | 归因可原地重算 |
| 能否回答"9 次扫描里哪个是真信号、哪个是挖出来的" | 单件武器齐：扫描内 DSR + n_trials_scope、库级 Bonferroni/BH、holdout 干净度、PBO/retention、α t 值。**但**：自建策略链路被 #1 阻断；扫描报错组合留孤儿行（#5）；库级多重检验只覆盖标准池，demo 池实验不进分母 | 综合 | 部分满足 | 方法学框架在，落地被阻断项和口径边界削弱 |

### 场景 9 · 结论可追溯 + 破坏性验证

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| 取最满意 run `ec233e3f8de9ec33`，复原数字所需的留痕 | `data_snapshot=5ab1b4c28da5d41a`；`engine_version=1.6.1`；`calc_era=1.6`；`strategy_version=6970230-c99a1d`；params 同时在 DB `params` 列与 `result.json`；成本配置完整；`result_path=ec233e3f8de9ec33/result.json`（磁盘 `data/runs/ec233e3f8de9ec33/result.json`，211KB）；`GET /api/market/fingerprint` 返回同一快照 `5ab1b4c28da5d41a` | `s8_run_detail.json`；磁盘文件；fingerprint 接口 | 满足 | 快照指纹 / 引擎版本 / 参数 / 代码版本 / 结果路径五要素齐全 |
| 代码版本回溯 | `GET /api/strategy/reversal_1m/versions` 有 commit/date/message；`/file?commit=` 可读旧版代码 | 实测 | 满足 | — |
| 破坏性验证（A）：只加一行注释，改 `uat_rev5` 代码 | 版本 `e1da020-449e5a` → `40598a0-fc0f0e`；新 commit `40598a0`；**代码内容指纹随之改变**（`repository.py:170-181`：commit + strategy.py 的 sha1[:6]） | 实测 | 满足（机制层） | — |
| 破坏性验证（B）：改代码后同参数重跑，是否命中旧缓存 / 有无提示 | **无法在成员账号下实测**：自建策略一提交就被发现 #1 阻断，拿不到成功基线 run。静态核对：`run_id = hash(ENGINE_VERSION, sid, version, params, universe, start, end, cost, benchmark, snapshot, engine, owner)`（`service.py:120-135`），version 含代码指纹，注释改动 → version 变 → run_id 变，**构造上不可能复用旧结果** | 代码 `service.py:129-135`、`repository.py:163-181` | 部分满足 | 缓存键设计是对的；但结果里**没有一条"代码已变更、本结果基于旧版本"之类的显式提示**，全靠 run_id/version 间接保证。建议在结果段回显 strategy.version 并与当前库版本比对提示 |
| 三个月后能否复原这个数字 | 能复原引擎口径、数据快照、参数与代码 commit；result.json 原样落盘 | 同上行 | 基本满足 | 风险点：若策略后续被删/改名，历史回测的 `applicability` 读不到 meta 时是降级返回（`service.py:983-1001`），不影响 result.json 本身 |

### 场景 10 · 分享与交付

| 操作原文 | 真实结果 | 证据 | 是否满足 | 差距与影响 |
|---|---|---|---|---|
| `POST /api/backtest/runs/ec233…/share?ttl_days=7` | HTTP 200；token `qNTgs5858TOzXV5cpeJAmw`，url `/report/ec233e3f8de9ec33?t=…`，`expires_at=2026-12-10T08:23:45`，views=0 | `s10_share.json` | 满足 | 链接绑定单条 run，带 TTL 与访问计数 |
| 匿名（不带登录态）带正确 token 访问 `GET /report/ec233…?t=…` | HTTP **200**，23,482 字节自包含 HTML；含"只读分享"角标；关键指标夏普 -0.121 在页内 | `s10_report_valid.html` | 满足 | 给同事看结论这条链路通 |
| 匿名**不带 token** 访问 | 期望 401，实际 HTTP **200**，返回完整报告 HTML | 实测；`/tmp/no_token.html` | **不满足（安全缺口）** | 知道 run_id 就能翻报告，门控可绕过（根因见发现 #3） |
| 匿名带**错误 token** 访问 | 期望 401，实际 HTTP **200** | 实测 | **不满足（安全缺口）** | 同上 |
| 撤销后再用原 token 访问 | `DELETE /api/backtest/share/qNTgs…` 200，shares 列表清空；但原 token 访问仍 HTTP **200** | 实测；撤销后 `shares=[]` | **不满足（安全缺口）** | 已撤销链接没有真正失效 |
| 过期 token | 未能实测（无法把链接放老 7 天）；代码 `share.py:53-54` 有过期判断（`expires_at < now` → None），口径在 | 代码 `share.py:42-57` | 待验证 | 过期逻辑写了，但被发现 #3 的门控绕过架空 |
| 能否把带证据的结论发给导师/同事 | 有效链接可用；但门控缺陷意味着分享的"只读、受限"承诺不成立 | 综合 | 部分满足 | 对外发报告前必须先修 #3 |

---

## 4. 审计 / 可追溯专章

### 4.1 场景 9 的答案：三个月后能不能复原这个数字？

**对一条成功的内置策略回测（run `ec233e3f8de9ec33`），复原链条基本完整：**

| 复原要素 | 落点 | 实测值 |
|---|---|---|
| 行情内容指纹 | run 记录 `data_snapshot` + `GET /api/market/fingerprint` | `5ab1b4c28da5d41a`（两处一致） |
| 引擎 / 口径世代 | `engine_version`、`calc_era` | `1.6.1` / `1.6` |
| 参数原文 | DB `runs.params` + `result.json.params` | `{lookback:20, top_n:10, min_amount:3e7, rebalance:monthly}` |
| 策略代码版本 | run 记录 `strategy_version` + 策略 git 历史 | `6970230-c99a1d`；旧 commit 代码可 `/file?commit=` 回读 |
| 成本 / 基准 / 区间 / 池子 | `result.json.cost / benchmark / start / end / universe` | demo，2023-01-01~2026-11-30，ew_bh，loop |
| 结果文件 | `data/runs/<run_id>/result.json`（原子写：先 `.tmp` 再 replace，`service.py:32-40`） | 211KB，可直接解析 |

**构造上的防呆是对的**：run_id 哈希里纳入引擎版本、策略代码指纹、数据快照、参数、成本、基准、owner；改任一输入 run_id 就变，旧缓存不能冒充新结果（`service.py:120-135`）。

**仍然存在的追溯缺口（属"审计缺失/不可追溯"，不是体验问题）：**

1. **自建策略的成功基线在成员账号下产生不了**（发现 #1），所以"自己的策略 → 可追溯回测"这条闭环本次没有实证；只能在内置策略上验证留痕。
2. **walk-forward / 扫描结果不进 runs、不写 result.json**（发现 #12）：一次样本外验证事后无法从列表或报告回溯，也没有独立分享入口。
3. **失败记录半留痕**：执行前失败（策略不存在/私有策略不可见）不写 runs，只在 tasks 表留一句短错误；扫描报错组合还会留永久 `running` 孤儿行（发现 #4、#5）。
4. 结果段**不回显"当前库代码版本 vs 产生本结果的代码版本"比对提示**；代码变了之后是否复用旧结果，只能靠人工核对 version 字段。

### 4.2 场景 3 的失败留痕：分清"审计缺失"与"体验不佳"

| 现象 | 归类 | 说明 |
|---|---|---|
| 任务 `error` 只存 `str(exc)`，堆栈不进 API 响应（只进后端日志） | **审计缺失** | 研究者在接口层拿不到可定位信息；复盘失败必须登服务器翻日志。代码 `tasks.py:158-164` 明确"traceback 进日志，不进 API 响应" |
| 执行前失败（策略不存在 / 私有策略解析不到）不留 runs 记录 | **审计缺失** | 回测列表里看不到这次失败；问题排查只能依赖 tasks 表，而 tasks 表不在常规研究视图里 |
| 扫描报错组合留下永久 `running` 行 | **真 bug（兼审计缺口）** | 内层 `except` 吞掉组合异常，不走失败回收，列表永远显示"正在跑" |
| 报错文案离录入点远（schema 类型/default 不符，保存时不拦，回测才爆） | 体验不佳（偏健壮性） | 不破坏已有结论，但拉长排障路径 |
| 策略子进程崩溃其实带回 traceback（worker 写回 out 文件），扫描行内错误也带堆栈 | 已具备的能力 | 对照 `s5_sweep_builtin.json` 失败行可见 worker.py 堆栈；单跑任务接口剥掉了这层信息 |

---

## 5. 结论：研究者能不能独立走完一轮？

**不能完整走完。** 内置策略的"因子 → 扫描 → 样本外 → 对比 → 归因 → 分享"后半轮在系统里是通的；但 B 角色最核心的起点——**"我自己写一个策略、上传、跑通自己的回测"——在成员账号下被阻断**（发现 #1）。连带后果：自建策略的扫描、walk-forward、以及围绕自建策略的对比/归因/分享全部无法实证。

分环节判断：

- **写策略 / 上传 / 版本管理**：接口可用，git 历史与代码指纹到位；但 guide 没有录入入口、schema 保存不做自洽校验（#6、#7）。
- **跑通 / 跑挂**：内置策略链路正常；私有策略一跑就 FileNotFoundError；失败留痕半缺失（#4、#5）。
- **因子分析**：IC/IR/NW-t/分层/单调性齐，2.2s 出结果；缺换手与一句话结论（#9）。
- **参数扫描**：组合指标、DSR、n_trials_scope、缓存复用都在；扫描报错组合留孤儿行（#5）。
- **样本外**：折区间、样本外夏普、换手、保留率、PBO 齐全，上一轮换手 bug 未复现；结果不落库不可回溯（#12）。
- **对比 / 可信度 / 归因**：评级、blockers、holdout 污染标注、四因子归因、库级多重检验都具备方法学框架。
- **分享**：有效链接可匿名看报告；但报告门控可被绕过，撤销/错 token/无 token 仍 200（#3）。

**卡点排序**：#1（私有策略无法回测，阻断主流程）→ #3（报告门控绕过，安全承诺不成立）→ #2（回测归属落库成 local，隔离在记录层失效）→ 其余为中低优先级的审计与体验问题。

---

## 6. 发现清单

| # | 严重度 | 类型 | 证据（run_id / task_id / 文件:行） | 修复成本 | 建议 |
|---|---|---|---|---|---|
| 1 | **阻断** | 真 bug | 任务 `bd342664e0ad`、`5fdd81736225`、`00e28a2f1e23`、`050e49088631` 均 error=`uat_rev5`；后端日志 `service.py:57 get_strategy → repository.py:79 read_meta → FileNotFoundError: uat_rev5`；对照内置 `80981dddeac2` 成功 | 低 | 工作线程入口按 `tasks.owner_id` 临时 `set_current_user(...)`（finally 复位），或策略解析/加载显式传入 owner，不要依赖请求线程的 ContextVar |
| 2 | **高** | 真 bug / 隔离缺口 | 成员提交的成功 run `ec233e3f8de9ec33`、`466b5c180367d0fe`、`6aa5cb2420c41144`、`2966019705dc1da8`、`04c7362ba583451a` 在 DB `user_id='local'`，而 tasks 表 `owner_id=u_bc8d62e9aa20`；成员 `GET /api/backtest/runs` count=0，查不到自己的回测 | 中 | 排查 worker 内 owner 传递（`run_backtest_task` 的 `owner` 取值）；落库前断言 owner 非空；补一条"成员回测后在自己列表可见"的回归测试 |
| 3 | **高** | 安全缺口 / 真 bug | `/report/ec233e3f8de9ec33` 无 token 200、`?t=wrong` 200、撤销后 200；代码 `backtest/router.py:135-144`：`shared=None` 时仍 `get_run(enforce=True)`，而匿名会话 `owner=None` 跳过归属过滤；设计口径见 docs/08、docs/36 A-M3 | 低 | `auth_required` 且无有效 shared 时直接 401，不进入读库；补"无 token/错 token/已撤销 → 401"回归测试 |
| 4 | 中 | 审计缺失 | 任务 `cff5868d7f7c` error=`no_such_strategy`；runs 表无对应行；`tasks.py:158-164` 只存 `str(exc)`，堆栈仅入日志 | 中 | 任务错误回传精简堆栈尾部 + 策略 id/参数快照；执行前失败也在 runs 留一条 `failed` 记录（或在 tasks 列表提供研究者可见入口） |
| 5 | 中 | 真 bug | 孤儿 running 行 `968b80cd0fa469a5`、`835f1a306d7eb392`（reversal_1m，lookback=3 报错），status=running、result_path 空；`service.py:771-792` 内层 catch 吞异常，未走 `_recover_run_on_failure` 回收 | 低 | 扫描组合失败时同样把对应 runs 行标记 failed；定期 recover 遗留 running |
| 6 | 中 | 体验 / 健壮性 | 矛盾 schema（integer + default 字符串）`PUT /schema` 200 静默接受；`service.py:126-132` 无保存侧校验 | 低 | 保存 schema 时跑一遍：default 类型/枚举/范围一致性、required 与 default 匹配；不一致返回 422 中文报错 |
| 7 | 中 | 审计 / 体验 | 自建策略无 guide 录入接口；`CreateRequest` 无 guide 字段，router 无 guide 路由；详情 `guide_issues` 一直报缺说明，列表 `has_guide=False` | 低 | 增 `PUT /api/strategy/{sid}/guide`，与 schema 参数一一对应校验（复用 `guide.py:14-56`）；或在创建流程把 guide 设为可选但给出明确补录入口 |
| 8 | 低 | 体验 | `/api/strategy/{sid}/diff` 仅工作区 vs HEAD，提交后恒为空；info 提交未出现在 versions 列表 | 低 | diff 支持"上一 commit vs HEAD"；核对 set_params_meta 的 commit 是否真正落库并计入 history |
| 9 | 低 | 体验 | 因子分析输出无换手字段；IC 仅 Spearman Rank IC；缺面向决策的一句话汇总 | 低 | 分层结果补组间换手；可选给 Pearson IC；在 analyze 返回末尾附"IC/NW-t/单调性"综合判定 |
| 10 | 低 | 审计缺口 | 库级 `multiple-testing` / `holdout-status` 聚合全体用户标准池 run，成员可见全库；返回仅有 basis 文字说明口径 | 低 | 在返回结构显式标注"全局库口径，非本人子集"；必要时支持按 owner 过滤 |
| 11 | 低 | 体验 | 实验对比不产出"不可直接比较"告警；混池/混基准/混引擎/混成本并排不提示；`experiment/router.py:36-70` 无 warning 字段 | 低 | compare 结果增加 `comparability` 段：universe/benchmark/engine/cost 不一致时逐条告警 |
| 12 | 低 | 审计缺口 | walk-forward 结果只存 task.result，不落 runs/result.json，事后不可从列表/报告回溯，不能生成分享链接；`service.py:1162-1220` | 中 | WF 结束后落一条独立记录（带 windows/summary/oos_curve），纳入回测列表与分享范围 |

### 附：本次 UAT 自建对象（保留待复核，未删除）

- 策略：`uat_rev5`（私有，最终已恢复为可用反转版本；git 历史含模板初版 / 实现 / 坏 schema / 注释破坏性验证 / boom 版本 / 恢复版）；探针策略 `ab-1`。
- 实验：`20261203082122344c`（B角色：反转策略 demo 对照）。
- 回测/扫描/样本外任务与对应证据 JSON：均在 `/tmp/uatB_evidence/`。
- 未触碰：`uat_trader`、`uat_admin` 名下任何数据；内置策略目录 `backend/strategies/` 只读未改。
