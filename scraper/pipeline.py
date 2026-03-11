"""
データ収集パイプライン

フロー:
  1. クロール（PDF URL収集）
  2. PDF ダウンロード → テキスト化
  3. MD ファイルに保存（md_cache/）
  4. MD ファイルを読み込み → AI 抽出
  5. Supabase に保存
  6. PROGRESS.md を更新

使い方:
  python pipeline.py --year 令和6年          # 特定年度のみ
  python pipeline.py --all                   # 全年度
  python pipeline.py --url <pdf_url>         # 単体テスト
  python pipeline.py --md <mdfile>           # 既存MDからDB保存のみ
"""
import os
import sys
import re
import argparse
import time
from datetime import datetime
from dotenv import load_dotenv
from supabase import create_client, Client
from tqdm import tqdm

from crawler import crawl_all, crawl_year, YEAR_URLS, PdfEntry
from pdf_parser import fetch_pdf_bytes, parse_pdf, classify_statement_type
from ai_extractor import AIExtractor
from md_converter import (
    save_session_as_md,
    load_session_from_md,
    md_file_exists,
    update_progress_md,
    ProgressEntry,
    MD_CACHE_DIR,
)

load_dotenv()

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

ROLE_TYPE_MAP = {
    "議長": "議員", "副議長": "議員", "議員": "議員",
    "委員長": "議員", "副委員長": "議員", "委員": "議員",
    "町長": "町長", "副町長": "副町長",
    "教育長": "教育長",
    "課長": "課長", "課長補佐": "課長補佐",
    "参事": "参事", "主幹": "主幹", "主任": "主任",
    "所長": "所長", "センター長": "センター長",
    "書記長": "事務局", "事務局長": "事務局",
}


def detect_role_type(role_raw: str) -> str:
    if re.match(r"^[\d０-９]+番$", role_raw):
        return "議員"
    for key, val in ROLE_TYPE_MAP.items():
        if key in role_raw:
            return val
    return "その他"


class Pipeline:
    def __init__(self):
        self.sb: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
        self.ai = AIExtractor(GEMINI_API_KEY)
        self._person_cache: dict[str, str] = {}
        self._progress_entries: list[ProgressEntry] = []

    def _t(self, name: str):
        return self.sb.table(f"gikai_{name}")

    def _get_or_create_person(self, role_raw: str, name_raw: str) -> str | None:
        if not name_raw:
            return None
        cache_key = f"{role_raw}:{name_raw}"
        if cache_key in self._person_cache:
            return self._person_cache[cache_key]

        res = self._t("people").select("id").ilike("name", f"%{name_raw}%").execute()
        if res.data:
            pid = res.data[0]["id"]
            self._person_cache[cache_key] = pid
            return pid

        role_type = detect_role_type(role_raw)
        res = self._t("people").insert({
            "name": name_raw,
            "role_type": role_type,
            "role_detail": role_raw,
        }).execute()
        pid = res.data[0]["id"]
        self._person_cache[cache_key] = pid
        return pid

    def _is_already_in_db(self, pdf_url: str) -> bool:
        res = self._t("sessions").select("id").eq("pdf_url", pdf_url).execute()
        return len(res.data) > 0

    def _log_scrape(self, pdf_url: str, status: str, error: str = None):
        self._t("scrape_log").insert({
            "pdf_url": pdf_url,
            "status": status,
            "error_message": error,
        }).execute()

    # ------------------------------------------------------------------
    # STEP 1+2+3: PDF → テキスト化 → MD 保存
    # ------------------------------------------------------------------
    def pdf_to_md(self, entry: PdfEntry) -> str | None:
        """PDF をダウンロードしてテキスト化し MD ファイルに保存。ファイルパスを返す"""
        # 既に MD 変換済みならスキップ
        existing = md_file_exists(
            entry.year_label, entry.session_type,
            entry.session_number, entry.session_date
        )
        if existing:
            print(f"  [MD-SKIP] 変換済み: {os.path.basename(existing)}")
            return existing

        try:
            print(f"  [DL] {entry.pdf_url}")
            pdf_bytes = fetch_pdf_bytes(entry.pdf_url)

            print(f"  [PARSE] テキスト化中...")
            parsed = parse_pdf(pdf_bytes, entry.pdf_url)

            session_date = entry.session_date or parsed.session_date_hint
            if not session_date:
                session_date = f"{entry.year}-01-01"

            print(f"  [MD] MD ファイルに保存中...")
            md_path = save_session_as_md(
                session=parsed,
                year_label=entry.year_label,
                year=entry.year,
                session_type=entry.session_type,
                session_number=entry.session_number,
                session_date=session_date,
            )
            print(f"  [MD-OK] {os.path.basename(md_path)} ({len(parsed.statements)} 発言)")
            return md_path

        except Exception as e:
            print(f"  [MD-ERROR] {entry.pdf_url}: {e}")
            return None

    # ------------------------------------------------------------------
    # STEP 4+5: MD → AI 抽出 → DB 保存
    # ------------------------------------------------------------------
    def md_to_db(self, md_path: str) -> bool:
        """MD ファイルを読み込み AI 抽出して DB に保存"""
        md = load_session_from_md(md_path)

        if self._is_already_in_db(md.pdf_url):
            print(f"  [DB-SKIP] DB 登録済み: {md.pdf_url}")
            return True

        try:
            session_date = md.session_date or f"{md.year}-01-01"

            # sessions 保存
            sess_res = self._t("sessions").insert({
                "year": md.year,
                "year_label": md.year_label,
                "session_type": md.session_type,
                "session_number": md.session_number,
                "session_date": session_date,
                "pdf_url": md.pdf_url,
                "total_pages": md.total_pages,
                "processed_at": datetime.utcnow().isoformat(),
            }).execute()
            session_id = sess_res.data[0]["id"]

            in_general_q = False
            question_id = None
            prev_questioner_id = None

            for stmt in tqdm(md.statements, desc="  発言処理", leave=False):
                stmt_type = classify_statement_type(stmt.role_raw, in_general_q)

                if stmt_type == "議事進行" and "一般質問" in stmt.content:
                    in_general_q = True
                    stmt_type = classify_statement_type(stmt.role_raw, in_general_q)

                person_id = self._get_or_create_person(stmt.role_raw, stmt.name_raw)
                is_response = stmt_type == "答弁"
                ai_result = self.ai.full_extract(stmt.content, is_response=is_response)
                time.sleep(0.3)

                # statements 保存
                st_res = self._t("statements").insert({
                    "session_id": session_id,
                    "person_id": person_id,
                    "person_name_raw": stmt.name_raw,
                    "role_raw": stmt.role_raw,
                    "statement_type": stmt_type,
                    "content": stmt.content,
                    "page_number": stmt.page_number,
                    "sequence_order": stmt.sequence_order,
                    "themes": ai_result.themes,
                    "word_count": len(stmt.content),
                }).execute()
                statement_id = st_res.data[0]["id"]

                # 一般質問
                if stmt_type == "一般質問":
                    if person_id != prev_questioner_id:
                        title = self.ai.extract_question_title(stmt.content)
                        q_res = self._t("questions").insert({
                            "session_id": session_id,
                            "questioner_id": person_id,
                            "title": title,
                            "content": stmt.content,
                            "themes": ai_result.themes,
                        }).execute()
                        question_id = q_res.data[0]["id"]
                        prev_questioner_id = person_id

                # 答弁
                if stmt_type == "答弁" and question_id:
                    resp_res = self._t("responses").insert({
                        "question_id": question_id,
                        "responder_id": person_id,
                        "content": stmt.content,
                        "has_commitment": stmt.has_commitment,
                        "commitment_type": ai_result.commitments[0].type if ai_result.commitments else None,
                    }).execute()
                    resp_id = resp_res.data[0]["id"]

                    for c in ai_result.commitments:
                        if not c.text:
                            continue
                        self._t("commitments").insert({
                            "response_id": resp_id,
                            "question_id": question_id,
                            "session_id": session_id,
                            "commitment_text": c.text,
                            "commitment_keywords": c.keywords,
                            "status": "pending",
                            "ai_confidence": 0.8,
                        }).execute()

                # ベクトル埋め込み
                if len(stmt.content) > 50:
                    try:
                        embedding = self.ai.embed_text(stmt.content)
                        self._t("embeddings").insert({
                            "statement_id": statement_id,
                            "content_chunk": stmt.content[:2000],
                            "embedding": embedding,
                            "metadata": {
                                "session_date": session_date,
                                "person_name": stmt.name_raw,
                                "role": stmt.role_raw,
                                "statement_type": stmt_type,
                                "themes": ai_result.themes,
                                "year": md.year,
                            },
                        }).execute()
                        time.sleep(0.2)
                    except Exception as e:
                        print(f"    [WARN] 埋め込み失敗: {e}")

            self._log_scrape(md.pdf_url, "success")
            print(f"  [DB-OK] {len(md.statements)} 発言を保存")
            return True

        except Exception as e:
            print(f"  [DB-ERROR] {md.pdf_url}: {e}")
            self._log_scrape(md.pdf_url, "failed", str(e))
            return False

    # ------------------------------------------------------------------
    # 通しパイプライン: entry → MD → DB
    # ------------------------------------------------------------------
    def process_entry(self, entry: PdfEntry) -> bool:
        session_date = entry.session_date

        # STEP 1-3: PDF → MD
        md_path = self.pdf_to_md(entry)
        if not md_path:
            self._update_progress(entry, None, 0, session_date, db_saved=False)
            return False

        # MD から発言数取得
        md = load_session_from_md(md_path)
        if not session_date:
            session_date = md.session_date

        # STEP 4-5: MD → DB
        ok = self.md_to_db(md_path)

        # STEP 6: PROGRESS.md 更新
        self._update_progress(entry, md_path, len(md.statements), session_date, db_saved=ok)

        return ok

    def _update_progress(self, entry: PdfEntry, md_path: str | None, count: int, session_date: str | None, db_saved: bool):
        self._progress_entries.append(ProgressEntry(
            year_label=entry.year_label,
            session_type=entry.session_type,
            session_number=entry.session_number,
            session_date=session_date or entry.session_date,
            pdf_url=entry.pdf_url,
            md_path=md_path or "",
            statement_count=count,
            converted_at=datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            db_saved=db_saved,
        ))
        update_progress_md(self._progress_entries)

    # ------------------------------------------------------------------
    # バッチ実行
    # ------------------------------------------------------------------
    def run(self, entries: list[PdfEntry]):
        print(f"\n=== パイプライン開始: {len(entries)} 件 ===\n")
        ok, ng = 0, 0
        for entry in entries:
            print(f"[{entry.year_label}] {entry.session_type} {entry.session_number or ''}回 {entry.session_date or ''}")
            if self.process_entry(entry):
                ok += 1
            else:
                ng += 1
            time.sleep(2)

        print(f"\n=== 完了: 成功 {ok} / 失敗 {ng} ===")
        print(f"PROGRESS.md を更新しました: {os.path.abspath('PROGRESS.md')}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--year", help="処理対象年度（例: 令和6年）")
    parser.add_argument("--all", action="store_true", help="全年度処理")
    parser.add_argument("--url", help="単体PDF URLを直接処理（テスト用）")
    parser.add_argument("--md", help="既存MDファイルからDB保存のみ行う")
    args = parser.parse_args()

    pipeline = Pipeline()

    if args.md:
        # 既存MDファイルからDB保存のみ
        print(f"[MD→DB] {args.md}")
        pipeline.md_to_db(args.md)

    elif args.url:
        entry = PdfEntry(
            year_label="テスト", year=2024,
            session_type="定例会", session_number=None,
            session_date=None, label="テスト",
            pdf_url=args.url,
        )
        pipeline.process_entry(entry)

    elif args.year:
        if args.year not in YEAR_URLS:
            print(f"Error: 不明な年度 '{args.year}'")
            sys.exit(1)
        entries = crawl_year(args.year, YEAR_URLS[args.year])
        pipeline.run(entries)

    elif args.all:
        entries = crawl_all()
        pipeline.run(entries)

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
