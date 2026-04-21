# 自走マーケティングOS (v0.2 / Phase 6)

> AIエージェント組織が Google Ads + Meta Ads を自律駆動するシステム。
> Claude Agent SDK + Python自動化 + 静的ダッシュボードで構成。

[元マニュアル](https://marketing-os-manual.netlify.app/) の**再現実装 + 全自動化拡張版**。

---

## 🎯 何ができるか

| レイヤ | 機能 | 状態 |
|---|---|---|
| **判断** | ベイジアンA/B・Bandit・異常検知・ガードレール | ✅ 完成 |
| **観測** | Google Ads / Meta Marketing API からKPI取得 | ✅ 実装（要認証情報） |
| **実行** | pause/resume/予算変更/新規作成 を自動実施 | ✅ dry_run→sandbox→production |
| **生成** | Claude APIでコピー、Canvaでクリエイティブ | ✅ 実装（要認証情報） |
| **通知** | Slack Webhook / メール（SMTP） | ✅ 実装 |
| **スケジューラ** | macOS launchd / Linux cron | ✅ 実装 |

---

## 🚀 クイックスタート（3段階）

### 段階1: dry_run（認証不要・即動作）

```bash
# Python3のみ必要。外部ライブラリなしで動く
python3 scripts/daily_loop.py
python3 -m http.server 8765 --directory dashboard
# → http://localhost:8765/
```

全ステップ（fetch→判定→実行）がログ上で動くが、実APIは一切叩かない。

### 段階2: sandbox（テストアカウント）

```bash
# 依存インストール
pip install -r requirements.txt

# 認証情報
cp .env.example .env          # 編集してAPI Keyを入れる
cp auth/google_ads.yaml.example auth/google_ads.yaml
cp auth/meta_config.json.example auth/meta_config.json
cp auth/canva_config.json.example auth/canva_config.json

# モード変更
sed -i '' 's/mode: dry_run/mode: sandbox/' config/system.yaml
# Google/Metaの enabled: true に
# テストアカウントで実行
python3 scripts/daily_loop.py
```

### 段階3: production（本番・自走）

```bash
sed -i '' 's/mode: sandbox/mode: production/' config/system.yaml

# macOS: launchdで毎朝9時＋15分ごと
bash scripts/install_launchd.sh

# Linux: crontabに追加
crontab scripts/crontab.example
```

---

## 🏢 組織（8部署 / 39スキル）

| 部署 | 主務 | 実装 |
|---|---|---|
| 秘書 | TODO・ブリーフィング・notify | `notify.py` |
| CEO（統括AI） | ルーティング・executor | `daily_loop.py` / `executor.py` |
| 広告コピー生成部 | Claude API + Prompt Caching | `copy_gen.py` |
| データ管理部 | JSONL管理・スキーマ検証 | `lib.py` |
| クリエイティブ部 | Canva Connect API | `creative_gen.py` |
| 配信連携部 | Google/Meta API read+write | `platforms/{google_ads,meta_ads}.py` |
| 分析部 | ベイジアン・異常検知 | `stat_test.py` / `anomaly.py` |
| メモリ管理部 | 勝敗パターン・劣化検知 | `update_memory.py` |

---

## 📁 ディレクトリ構造

```
自走マーケティングOS/
├── CLAUDE.md / README.md
├── config/system.yaml             # mode / ガードレール / 目標KPI / 安全装置
├── .env.example / requirements.txt
├── auth/                          # OAuth/API認証（.gitignore対象）
│   ├── google_ads.yaml.example
│   ├── meta_config.json.example
│   └── canva_config.json.example
├── .claude/
│   ├── agents/                    # 8部署エージェント定義
│   ├── commands/                  # /おはよう 等のスラッシュコマンド
│   └── settings.example.json      # Hooks・権限の例
├── data/
│   ├── ads/{ads,copies,creatives}.jsonl
│   ├── results/daily.jsonl
│   ├── experiments/{experiments,latest_decisions,pending_actions}.json
│   ├── memory/patterns.jsonl
│   ├── todos/todos.jsonl
│   ├── runs/
│   │   ├── runs.jsonl             # 全エージェント行動トレース
│   │   ├── executed.jsonl         # idempotency key
│   │   └── cost_daily.jsonl       # LLM/API課金累計
│   └── logs/                      # launchd/cronログ
├── dashboard/
│   ├── index.html                 # KPI・A/B・actions・observability
│   ├── app.js / style.css
│   └── state.json                 # daily_loop.pyが生成
└── scripts/
    ├── lib.py                     # 共通ユーティリティ（認証・モード・コスト）
    ├── fetch_kpi.py               # KPI取得（platforms経由）
    ├── platforms/
    │   ├── __init__.py            # get_client()
    │   ├── google_ads.py          # google-ads SDK client (read+write)
    │   └── meta_ads.py            # facebook-business SDK client (read+write)
    ├── stat_test.py               # ベイジアンA/B（Beta-Binomial + MC）
    ├── anomaly.py                 # Z-score / IQR / WoW 3段検知
    ├── bandit.py                  # Thompson Samplingで予算配分
    ├── guardrails.py              # CPA/予算閾値で自動停止判定
    ├── executor.py                # ★判定→API実行（idempotency + safety）
    ├── copy_gen.py                # Claude API + Prompt Caching
    ├── creative_gen.py            # Canva Connect API
    ├── notify.py                  # Slack Webhook / SMTP
    ├── update_memory.py           # パターン登録・劣化検知
    ├── daily_loop.py              # 全部統合（--quick / --weekly / --full）
    ├── auto_pilot.py              # 連続実行モード
    ├── install_launchd.sh         # macOS 自動起動設定
    └── crontab.example            # Linux cron設定例
```

---

## 🧠 ワンコマンドワークフロー

| Slash Command | 処理 |
|---|---|
| `/おはよう` | KPI→判定→実行→ブリーフィング |
| `/週次レビュー` | 集計→テスト→学習→次週提案 |
| `/学習して` | 統計検証→パターン登録→劣化検知 |
| `/低成果広告改善 [ad_id]` | 特定→分析→コピー生成→A/B設計→配信 |
| `/ダッシュボード` | state更新 → HTTPサーバ起動 |

CLI直打ち例:
```bash
python3 scripts/daily_loop.py             # フル朝会
python3 scripts/daily_loop.py --quick     # 軽量ループ（15分毎用）
python3 scripts/daily_loop.py --weekly    # 週次レビュー
python3 scripts/copy_gen.py --n 5 --axis price_benefit
python3 scripts/creative_gen.py --copy-ids c_001 c_003
python3 scripts/executor.py --action-file my_actions.json
```

---

## 🛡️ ガードレール（4層構造）

1. **アプリ層**: `guardrails.py` でCPA・予算・インプレッション閾値判定
2. **Executor層**: `safety.max_pauses_per_day` `max_new_ads_per_day` で上限ガード
3. **OS層ハードキャップ**: `safety.hard_budget_cap_jpy` 超過で例外throw
4. **モード層**: `dry_run` → `sandbox` → `production` で段階的に権限拡張

### 人間承認が必須のアクション
- 予算30%以上の増額
- 新チャネル投下
- メモリパターンの削除
- 本番開始から `safety.require_human_days`（デフォ7日）以内の全アクション

---

## 📊 オブザーバビリティ

全エージェント行動を `data/runs/runs.jsonl` にトレース：
```json
{
  "ts": "2026-04-14T09:00:12+09:00",
  "agent": "ad_copy",
  "action": "copy_gen.call_claude",
  "input": {"axis_hint": "price_benefit"},
  "output": {"status": "ok", "text_head": "..."},
  "cost_usd": 0.023,
  "extra": {
    "tokens_in": 1500, "tokens_out": 380,
    "cache_read": 1200, "cache_write": 0,
    "api_latency_ms": 1842
  }
}
```

ダッシュボードで以下が見られる:
- 7日平均KPI（CTR・CVR・CPA・ROAS）
- キャンペーン別実績
- 異常検知アラート（severity別）
- ベイジアンA/B判定（P(A>B) / 95%CI / 期待リフト）
- Thompson Samplingによる予算配分
- 勝ち/負け/引退パターン
- **実行アクションと実行結果（★Phase 6）**
- **実行モード・LLMトークン消費・reconcile状態（★Phase 6）**

---

## 🔁 自動化の仕込み方

### macOS (launchd)
```bash
bash scripts/install_launchd.sh   # 毎朝9時 + 15分ごとに自動実行
launchctl list | grep marketing-os
```

### Linux (cron)
```bash
crontab scripts/crontab.example
```

### Claude Code Hooks（セッション開始時に朝会）
```bash
cp .claude/settings.example.json .claude/settings.local.json
```

### 連続プロセス（開発用）
```bash
python3 scripts/auto_pilot.py --loop --dev   # 30秒間隔（開発）
python3 scripts/auto_pilot.py --loop         # 24時間間隔（本番）
```

---

## 🗺️ ロードマップ

- [x] Phase 5: 判定ロジックMVP
- [x] **Phase 6: 全自動化（Google/Meta/Claude/Canva 実接続）**
- [ ] Phase 7: LP A/Bテスト連携（URL書換え）
- [ ] Phase 8: LTV連動ROAS最適化
- [ ] Phase 9: 多チャネル横断（YouTube / X / TikTok）
- [ ] Phase 10: 業種別プリセット（EC / SaaS / 不動産）

---

## 📜 ライセンス

MIT — 自由に改変・商用利用可。
