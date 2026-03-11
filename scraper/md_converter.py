"""
PDFから変換したテキストをMarkdownファイルとして保存・読み込みする

MD形式:
  フロントマター（---）にセッション情報
  ## 発言 NNN で各発言を記述
"""
import os
import re
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional

from pdf_parser import ParsedSession, ParsedStatement

MD_CACHE_DIR = os.path.join(os.path.dirname(__file__), "md_cache")
PROGRESS_FILE = os.path.join(os.path.dirname(__file__), "PROGRESS.md")


# -------------------------------------------------------------------
# MD ファイルへの保存
# -------------------------------------------------------------------

def session_to_filename(year_label: str, session_type: str, session_number: Optional[int], session_date: Optional[str]) -> str:
    """例: 令和6年_定例会_3回_2024-12-04.md"""
    parts = [year_label, session_type]
    if session_number:
        parts.append(f"{session_number}回")
    if session_date:
        parts.append(session_date)
    name = "_".join(parts).replace("/", "-").replace(" ", "")
    return f"{name}.md"


def save_session_as_md(
    session: ParsedSession,
    year_label: str,
    year: int,
    session_type: str,
    session_number: Optional[int],
    session_date: Optional[str],
) -> str:
    """ParsedSession を MD ファイルに保存し、ファイルパスを返す"""
    os.makedirs(MD_CACHE_DIR, exist_ok=True)
    filename = session_to_filename(year_label, session_type, session_number, session_date)
    filepath = os.path.join(MD_CACHE_DIR, filename)

    lines = []

    # フロントマター
    lines.append("---")
    lines.append(f"year_label: {year_label}")
    lines.append(f"year: {year}")
    lines.append(f"session_type: {session_type}")
    lines.append(f"session_number: {session_number or ''}")
    lines.append(f"session_date: {session_date or ''}")
    lines.append(f"pdf_url: {session.pdf_url}")
    lines.append(f"total_pages: {session.total_pages}")
    lines.append(f"statement_count: {len(session.statements)}")
    lines.append(f"converted_at: {datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')}Z")
    lines.append("---")
    lines.append("")

    # タイトル
    num_str = f" 第{session_number}回" if session_number else ""
    date_str = f" ({session_date})" if session_date else ""
    lines.append(f"# {year_label} {session_type}{num_str}{date_str}")
    lines.append("")
    lines.append(f"- PDF: {session.pdf_url}")
    lines.append(f"- 総ページ数: {session.total_pages}")
    lines.append(f"- 発言数: {len(session.statements)}")
    lines.append("")

    # 各発言
    for stmt in session.statements:
        lines.append(f"## 発言 {stmt.sequence_order:03d}")
        lines.append(f"- **役職**: {stmt.role_raw}")
        lines.append(f"- **氏名**: {stmt.name_raw}")
        lines.append(f"- **ページ**: {stmt.page_number}")
        if stmt.has_commitment:
            lines.append(f"- **約束キーワード**: {', '.join(stmt.commitment_keywords_found)}")
        lines.append("")
        lines.append(stmt.content)
        lines.append("")
        lines.append("---")
        lines.append("")

    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return filepath


# -------------------------------------------------------------------
# MD ファイルからの読み込み
# -------------------------------------------------------------------

@dataclass
class MdSession:
    year_label: str
    year: int
    session_type: str
    session_number: Optional[int]
    session_date: Optional[str]
    pdf_url: str
    total_pages: int
    statements: list[ParsedStatement]
    md_path: str


def load_session_from_md(filepath: str) -> MdSession:
    """MD ファイルを読み込み MdSession を返す"""
    with open(filepath, "r", encoding="utf-8") as f:
        text = f.read()

    # フロントマター解析
    fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not fm_match:
        raise ValueError(f"フロントマターが見つかりません: {filepath}")

    fm = {}
    for line in fm_match.group(1).splitlines():
        if ": " in line:
            k, v = line.split(": ", 1)
            fm[k.strip()] = v.strip()

    year_label = fm.get("year_label", "")
    year = int(fm.get("year", 0))
    session_type = fm.get("session_type", "")
    sn = fm.get("session_number", "")
    session_number = int(sn) if sn else None
    sd = fm.get("session_date", "")
    session_date = sd if sd else None
    pdf_url = fm.get("pdf_url", "")
    total_pages = int(fm.get("total_pages", 0))

    # 発言ブロック解析
    statements: list[ParsedStatement] = []
    body = text[fm_match.end():]
    blocks = re.split(r"\n## 発言 (\d+)\n", body)

    # blocks[0] は発言前のヘッダー、以降は [seq, content, seq, content, ...]
    i = 1
    while i < len(blocks) - 1:
        seq = int(blocks[i])
        block_text = blocks[i + 1]

        # メタ行を解析
        role_raw = ""
        name_raw = ""
        page_number = 1
        has_commitment = False
        commitment_keywords_found: list[str] = []

        meta_lines = []
        content_lines = []
        in_meta = True

        for line in block_text.splitlines():
            if in_meta and line.startswith("- **"):
                meta_lines.append(line)
                if "役職" in line:
                    role_raw = re.sub(r"- \*\*役職\*\*: ", "", line).strip()
                elif "氏名" in line:
                    name_raw = re.sub(r"- \*\*氏名\*\*: ", "", line).strip()
                elif "ページ" in line:
                    m = re.search(r"\d+", line)
                    page_number = int(m.group()) if m else 1
                elif "約束キーワード" in line:
                    has_commitment = True
                    kws_str = re.sub(r"- \*\*約束キーワード\*\*: ", "", line).strip()
                    commitment_keywords_found = [k.strip() for k in kws_str.split(",")]
            elif line == "---":
                break
            else:
                if in_meta and not line.startswith("- **"):
                    in_meta = False
                if not in_meta or (in_meta and line == ""):
                    if line != "" or content_lines:
                        content_lines.append(line)

        content = "\n".join(content_lines).strip()

        statements.append(ParsedStatement(
            role_raw=role_raw,
            name_raw=name_raw,
            content=content,
            page_number=page_number,
            sequence_order=seq,
            has_commitment=has_commitment,
            commitment_keywords_found=commitment_keywords_found,
        ))
        i += 2

    return MdSession(
        year_label=year_label,
        year=year,
        session_type=session_type,
        session_number=session_number,
        session_date=session_date,
        pdf_url=pdf_url,
        total_pages=total_pages,
        statements=statements,
        md_path=filepath,
    )


def md_file_exists(year_label: str, session_type: str, session_number: Optional[int], session_date: Optional[str]) -> Optional[str]:
    """変換済み MD ファイルが存在すればパスを返す"""
    filename = session_to_filename(year_label, session_type, session_number, session_date)
    filepath = os.path.join(MD_CACHE_DIR, filename)
    return filepath if os.path.exists(filepath) else None


# -------------------------------------------------------------------
# PROGRESS.md の更新
# -------------------------------------------------------------------

@dataclass
class ProgressEntry:
    year_label: str
    session_type: str
    session_number: Optional[int]
    session_date: Optional[str]
    pdf_url: str
    md_path: str
    statement_count: int
    converted_at: str
    db_saved: bool = False


def update_progress_md(entries: list[ProgressEntry]):
    """PROGRESS.md を全件で上書き更新"""
    lines = []
    lines.append("# PDF → MD 変換進捗")
    lines.append("")
    lines.append(f"最終更新: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    lines.append("")

    converted = [e for e in entries if e.md_path]
    db_saved = [e for e in converted if e.db_saved]

    lines.append(f"## サマリー")
    lines.append(f"- 変換済み（MDファイル作成）: **{len(converted)}件**")
    lines.append(f"- DB保存済み: **{len(db_saved)}件**")
    lines.append("")

    lines.append("## 変換済み一覧")
    lines.append("")
    lines.append("| 年度 | 種別 | 回 | 開催日 | 発言数 | DB保存 | MDファイル |")
    lines.append("|------|------|---|--------|--------|--------|------------|")
    for e in sorted(converted, key=lambda x: (x.year_label, x.session_date or "")):
        db_mark = "✅" if e.db_saved else "⏳"
        num = f"第{e.session_number}回" if e.session_number else "-"
        date = e.session_date or "-"
        md_name = os.path.basename(e.md_path)
        lines.append(f"| {e.year_label} | {e.session_type} | {num} | {date} | {e.statement_count} | {db_mark} | `{md_name}` |")

    lines.append("")

    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
