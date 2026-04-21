# 自走マーケティングOS セットアップガイド

このガイドに従えば、**dry_run → sandbox → production** の順に安全に全自動化を完了できます。

---

## 前提条件

- Python 3.9+
- macOS または Linux
- Google Ads アカウント（管理者権限）
- Meta Business Suite アカウント（広告マネージャー権限）
- Anthropic API Key（Claude利用）
- Canva Pro アカウント（Connect API利用、任意）

---

## Step 1: 基本セットアップ（所要: 5分）

```bash
cd 自走マーケティングOS

# 依存インストール
pip install -r requirements.txt

# 環境変数ファイル作成
cp .env.example .env

# dry_run で動作確認
python3 scripts/daily_loop.py
# → ブリーフィングが表示されればOK
```

---

## Step 2: Google Ads API 接続（所要: 1-3週間 ※審査待ち含む）

### 2-1. Developer Token 取得

1. [Google Ads Manager](https://ads.google.com/) にログイン
2. 左メニュー「ツールと設定」→「APIセンター」
3. Developer Token を申請（初回はテストアカウントトークン）
4. 本番申請: [申請フォーム](https://developers.google.com/google-ads/api/docs/access-levels)
   - 審査には通常 **1-3週間** かかる
   - 承認されるまではテストアカウントでのみ動作

### 2-2. OAuth2 認証情報作成

1. [Google Cloud Console](https://console.cloud.google.com/) を開く
2. プロジェクトを作成 or 既存を選択
3. 「APIとサービス」→「認証情報」→「OAuth 2.0 クライアント ID を作成」
   - 種類: **デスクトップアプリ**
   - `client_id` と `client_secret` を控える
4. 「OAuth同意画面」→ テスト段階ではスコープ `https://www.googleapis.com/auth/adwords` を追加

### 2-3. Refresh Token 取得

```bash
# google-ads ライブラリの認証ヘルパー
pip install google-ads
python -c "
from google_auth_oauthlib.flow import InstalledAppFlow
flow = InstalledAppFlow.from_client_config(
    {'installed': {
        'client_id': 'YOUR_CLIENT_ID',
        'client_secret': 'YOUR_CLIENT_SECRET',
        'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
        'token_uri': 'https://oauth2.googleapis.com/token',
    }},
    scopes=['https://www.googleapis.com/auth/adwords']
)
flow.run_local_server(port=8080)
print('Refresh Token:', flow.credentials.refresh_token)
"
```

ブラウザでGoogleアカウントにログインして承認。出力された Refresh Token を控える。

### 2-4. 設定ファイルに記入

```bash
# auth/google_ads.yaml を作成
cp auth/google_ads.yaml.example auth/google_ads.yaml
```

`auth/google_ads.yaml` を編集:
```yaml
developer_token: YOUR_DEVELOPER_TOKEN
client_id: YOUR_CLIENT_ID
client_secret: YOUR_CLIENT_SECRET
refresh_token: YOUR_REFRESH_TOKEN
login_customer_id: ""  # マネージャーアカウント経由時のみ
use_proto_plus: True
```

`.env` に Customer ID を記入:
```
GOOGLE_ADS_CUSTOMER_ID=1234567890
```

`config/system.yaml` を編集:
```yaml
channels:
  google_ads:
    enabled: true
    customer_id: "1234567890"
```

### 2-5. 接続テスト

```bash
python3 scripts/platforms/google_ads.py
# → available: True
# → fetched rows: N  (Nが0より大きければ成功)
```

---

## Step 3: Meta Ads API 接続（所要: 1-2日）

### 3-1. Meta App 作成

1. [Meta Developers](https://developers.facebook.com/) にログイン
2. 「マイアプリ」→「アプリを作成」→ 種類: **ビジネス**
3. 「Marketing API」をアプリに追加
4. ダッシュボードで `app_id` を控える

### 3-2. アクセストークン取得

1. [Graph API Explorer](https://developers.facebook.com/tools/explorer/) を開く
2. 対象アプリを選択
3. 必要な権限:
   - `ads_management`
   - `ads_read`
   - `business_management`
4. 「Generate Access Token」で短期トークン取得
5. 長期トークンに変換:

```bash
curl "https://graph.facebook.com/v19.0/oauth/access_token?\
grant_type=fb_exchange_token&\
client_id=YOUR_APP_ID&\
client_secret=YOUR_APP_SECRET&\
fb_exchange_token=SHORT_LIVED_TOKEN"
```

出力の `access_token` が長期トークン（60日有効）。

### 3-3. 広告アカウントID確認

1. [Meta Business Suite](https://business.facebook.com/) → 「設定」→「広告アカウント」
2. アカウントID（`act_` 付き）を控える

### 3-4. 設定ファイルに記入

`.env`:
```
META_ACCESS_TOKEN=EAAG...long_lived_token...
META_AD_ACCOUNT_ID=act_123456789
META_APP_ID=123456789
META_APP_SECRET=abcdef123456
```

`config/system.yaml`:
```yaml
channels:
  meta_ads:
    enabled: true
    ad_account_id: "act_123456789"
```

### 3-5. 接続テスト

```bash
python3 scripts/platforms/meta_ads.py
# → available: True
# → fetched rows: N
```

---

## Step 4: Claude API 接続（所要: 5分）

1. [Anthropic Console](https://console.anthropic.com/) でAPI Keyを作成
2. `.env` に記入:
```
ANTHROPIC_API_KEY=sk-ant-api03-xxxx
```
3. テスト:
```bash
python3 scripts/copy_gen.py --n 3 --axis benefit --max-chars 30
# → generated: 3（実APIからの生成結果が表示される）
```

---

## Step 5: Canva Connect API（任意、所要: 30分）

### 5-1. Canva Developer Portal

1. [Canva Developers](https://www.canva.dev/) にログイン
2. 「Create an app」→ Integration type: **Connect API**
3. `client_id` と `client_secret` を控える

### 5-2. OAuth認証

```bash
# ブラウザで認可
open "https://www.canva.com/api/oauth/authorize?\
client_id=YOUR_CLIENT_ID&\
response_type=code&\
scope=design:content:read design:content:write asset:read asset:write brandtemplate:content:read brandtemplate:meta:read&\
redirect_uri=http://localhost:8888/callback"
```

コールバックURLの `code` パラメータを使ってトークン取得:
```bash
curl -X POST https://api.canva.com/rest/v1/oauth/token \
  -d "grant_type=authorization_code" \
  -d "code=YOUR_AUTH_CODE" \
  -d "client_id=YOUR_CLIENT_ID" \
  -d "client_secret=YOUR_CLIENT_SECRET" \
  -d "redirect_uri=http://localhost:8888/callback"
```

### 5-3. テンプレート準備

1. Canva で広告テンプレを作成（推奨3パターン: Hero / Testimonial / PriceCard）
2. テンプレートのフィールド名を `{{headline}}`, `{{body}}`, `{{image}}` で設定
3. ブランドテンプレートとして公開
4. テンプレートIDを `config/system.yaml` に記入:

```yaml
canva:
  enabled: true
  template_ids:
    hero: "DAGxxxxxx"
    testimonial: "DAGxxxxxx"
    price_card: "DAGxxxxxx"
```

`.env`:
```
CANVA_CLIENT_ID=OCAxxxxx
CANVA_CLIENT_SECRET=xxxxx
CANVA_REFRESH_TOKEN=xxxxx
```

---

## Step 6: 通知設定（任意、所要: 10分）

### Slack

1. Slackワークスペースで [Incoming Webhook](https://api.slack.com/messaging/webhooks) を作成
2. `.env` に記入:
```
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/TXXXX/BXXXX/xxxxxx
```

### メール（Gmail）

1. Googleアカウントで [App Password](https://myaccount.google.com/apppasswords) を作成
2. `.env` に記入:
```
NOTIFY_EMAIL=you@example.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASSWORD=xxxx xxxx xxxx xxxx
```

`config/system.yaml` で有効化:
```yaml
notifications:
  slack_enabled: true
  email_enabled: true
```

---

## Step 7: 段階的本番化

### Day 0-3: dry_run（デフォルト）

```bash
python3 scripts/daily_loop.py
# → runs.jsonl に予定アクションが記録される
# → 実APIは一切叩かない
```

`data/runs/runs.jsonl` と `data/experiments/pending_actions.json` を人間がレビュー。

### Day 4-7: sandbox

```bash
# config/system.yaml の mode を変更
# mode: sandbox

python3 scripts/daily_loop.py
# → テストアカウントに対して実行
# → Google Ads / Meta Ads の管理画面で結果を確認
```

### Day 8-14: production（人間承認付き）

```bash
# mode: production
# safety.require_human_days: 7  ← 7日間は全アクション承認

python3 scripts/daily_loop.py
# → 本番アカウントに実行。Slack通知で確認。
```

### Day 15+: フル自動

```bash
# macOS: 自動起動
bash scripts/install_launchd.sh

# ログ確認
tail -f data/logs/daily.out.log
```

---

## コンバージョントラッキング（前提条件）

自走マーケティングOSが最適化する対象（CVR・CPA・ROAS）は、
各プラットフォームのコンバージョントラッキングが正しく設定されている必要があります。

### Google Ads

1. 管理画面「ツールと設定」→「コンバージョン」→ 新しいアクションを作成
2. ウェブサイト → グローバルサイトタグ（gtag.js）をLPに設置
3. 購入/申込みページで `gtag('event', 'conversion', ...)` を発火

### Meta Ads

1. Events Manager → ピクセルを作成
2. `fbq('init', 'YOUR_PIXEL_ID')` をLPに設置
3. 購入/申込みページで `fbq('track', 'Purchase', {value: ..., currency: 'JPY'})` を発火

### GTM経由（推奨）

Google Tag Manager を使って両方のタグを一括管理すると楽です。

---

## トラブルシューティング

| 問題 | 確認方法 |
|---|---|
| `available: False` | `pip install google-ads facebook-business` を確認 |
| `fetched rows: 0` | Developer Tokenの審査状態、アカウントID、期間指定を確認 |
| SafetyViolation | `config/system.yaml` の `safety.hard_budget_cap_jpy` を確認 |
| Slack通知が来ない | `.env` の `SLACK_WEBHOOK_URL`、yaml の `slack_enabled: true` |
| LLM token cap exceeded | `safety.llm_daily_token_cap` を引き上げるか翌日まで待つ |
| idempotency でスキップ | `data/runs/executed.jsonl` を確認。日次でリセットされる |
