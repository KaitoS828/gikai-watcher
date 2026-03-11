# 広尾町議会ウォッチャー (Hiroo Gikai Watcher)

北海道広尾町の議会議事録を自動収集・AI分析して可視化するダッシュボードアプリケーション。
議員・役場職員の約束追跡、テーマ分析、議員活動スコア化などの機能を提供します。

---

## 機能一覧

- **ダッシュボード** — 統計カード、テーマ別ドーナツグラフ、最近の未解決約束リスト
- **議員・役場スコア** — 発言数・質問数・答弁数の一覧・活動量可視化
- **約束追跡** — 答弁で述べた約束を `pending / resolved / forgotten` で管理・進捗管理
- **テーマ分析** — 農業・漁業、福祉・介護など14カテゴリで発言を分類・集計
- **スクレイパーパイプライン** — 議会サイトのPDFを自動収集 → AI解析 → DB保存

---

## 技術スタック

| レイヤー | 技術 | バージョン |
|---------|------|-----------|
| フロントエンド | Next.js (App Router) | 16.x |
| UI | React | 19.x |
| スタイリング | Tailwind CSS | 4.x |
| グラフ | Recharts | 3.x |
| DBクライアント | Supabase JS | 2.x |
| スクレイパー | Python | 3.x |
| AI抽出 | Gemini API | 2.0 Flash |
| PDF解析 | pdfplumber | 0.11.x |
| HTML解析 | BeautifulSoup4 | 4.x |
| データベース | PostgreSQL (Supabase) | — |
| ベクトルDB | pgvector (Supabase) | 768次元 HNSW |

---

## ディレクトリ構成

```
hiroo-gikai-watcher/
├── frontend/       # Next.js 15 フロントエンド
├── scraper/        # Python スクレイパー・AI抽出パイプライン
├── supabase/       # DBスキーマ定義
└── backend/        # FastAPI バックエンド（未実装）
```

---

## スクレイパーの仕組み

```
広尾町議会サイト (PDF)
    ↓ crawler.py（BeautifulSoup）
  PDF URL収集（平成28年〜令和7年）
    ↓ pdf_parser.py（pdfplumber）
  発言単位に構造化（発言者・内容・ページ）
    ↓ ai_extractor.py（Gemini 2.0 Flash）
  テーマ分類 + 約束抽出 + ベクトル埋め込み（768次元）
    ↓ pipeline.py
  Supabase に保存
```

### AIによる抽出内容

- **テーマ分類（14カテゴリ）**：農業・漁業、移住・定住、福祉・介護、子育て・教育、インフラ・道路、観光・産業振興、財政・予算、環境・自然、防災・安全、行政改革・DX、住宅・土地、医療・健康、議会運営、その他
- **コミットメント（約束）抽出**：`検討中 / 実施予定 / 実施済 / 否定 / 情報提供` に分類
- **一般質問タイトル生成**（30字以内）
- **ベクトル埋め込み生成**（RAG用、768次元）

---

## データベース構成（Supabase）

| テーブル | 説明 |
|---------|------|
| `gikai_sessions` | 議会セッション（定例会・臨時会・委員会） |
| `gikai_people` | 議員・役場職員マスタ |
| `gikai_statements` | 発言（最小単位） |
| `gikai_questions` | 一般質問 |
| `gikai_responses` | 答弁 |
| `gikai_commitments` | 約束追跡（pending/resolved/forgotten） |
| `gikai_themes` | テーママスタ（14カテゴリ・色コード付き） |
| `gikai_embeddings` | RAG用ベクトル（768次元） |
| `gikai_scrape_log` | スクレイピング処理ログ |

---

## セットアップ

### 1. Supabase

`supabase/schema.sql` を Supabase の SQL エディタで実行し、テーブルを作成します。

### 2. スクレイパー

```bash
cd scraper
pip install -r requirements.txt
cp .env.example .env
# .env に SUPABASE_URL, SUPABASE_SERVICE_KEY, GEMINI_API_KEY を設定
```

**実行方法：**

```bash
python pipeline.py --all              # 全年度（平成28年〜令和7年）を処理
python pipeline.py --year 令和6年     # 特定年度のみ処理
python pipeline.py --url <pdf_url>    # 単体PDFのテスト
```

### 3. フロントエンド

```bash
cd frontend
npm install
cp .env.local.example .env.local
# .env.local に NEXT_PUBLIC_SUPABASE_URL, SUPABASE_SERVICE_KEY を設定
npm run dev
```

アクセス： http://localhost:3000

---

## 環境変数

### scraper/.env

```env
SUPABASE_URL=https://xxxxxxxxxxxxxxxxxxxx.supabase.co
SUPABASE_SERVICE_KEY=eyJ...
GEMINI_API_KEY=AIzaSy...
```

### frontend/.env.local

```env
NEXT_PUBLIC_SUPABASE_URL=https://xxxxxxxxxxxxxxxxxxxx.supabase.co
SUPABASE_SERVICE_KEY=eyJ...
```

---

## フロントエンド ページ構成

| ページ | パス | 機能 |
|--------|------|------|
| ダッシュボード | `/` | 統計・テーマグラフ・約束リスト |
| 議員・役場スコア | `/members` | 発言数・質問数・答弁数の一覧 |
| 約束追跡 | `/commitments` | 答弁約束の進捗管理 |
| テーマ分析 | `/themes` | 14カテゴリ別の発言分析 |
| AIチャット | `/chat` | RAGチャット（実装予定） |

---

## 今後の実装予定

- [ ] RAGチャット（ベクトル検索 + Gemini による対話型Q&A）
- [ ] バックエンドAPI（FastAPI）
- [ ] 約束の自動解決検出
- [ ] 議員別レポートページ

---

## ライセンス

MIT
