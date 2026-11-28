"""
Các hàm phục vụ RAG (Retrieval-Augmented Generation):
- Đọc văn bản từ PDF / TXT / trang web (link)
- Chia văn bản thành từng đoạn nhỏ (chunk)
- Tạo embedding bằng Gemini API
- Lưu / tải vector store (dùng numpy, không cần cài database phức tạp)
- Tìm các đoạn liên quan nhất tới câu hỏi (cosine similarity)
"""

import os
import re
import json
import time
from urllib.parse import urljoin
import numpy as np
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from google.genai import types
from google.genai import errors as genai_errors

import config


# ---------- 0. GỌI API CÓ THỬ LẠI (retry) KHI SERVER QUÁ TẢI ----------

def call_with_retry(func, *args, max_retries: int = 4, base_delay: float = 2.0, **kwargs):
    """
    Gọi func(*args, **kwargs); nếu gặp lỗi 503 (server quá tải) hoặc 429
    (gọi quá nhanh) thì tự động chờ rồi thử lại, thời gian chờ tăng dần
    (2s, 4s, 8s, 16s...). Sau max_retries lần vẫn lỗi thì mới raise ra ngoài.
    """
    last_error = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except genai_errors.ServerError as e:
            last_error = e
        except genai_errors.ClientError as e:
            # 429 = vượt rate limit tạm thời, cũng đáng để thử lại
            if getattr(e, "code", None) == 429:
                last_error = e
            else:
                raise  # lỗi khác (vd model không tồn tại) thì báo luôn, thử lại vô ích

        wait = base_delay * (2 ** attempt)
        time.sleep(wait)

    raise last_error


# ---------- 1. ĐỌC FILE ----------

def read_pdf(file_path: str) -> list[tuple[str, int]]:
    """Đọc PDF, trả về danh sách (text, số_trang) cho từng trang có nội dung."""
    reader = PdfReader(file_path)
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if text.strip():
            pages.append((text, i + 1))
    return pages


def read_txt(file_path: str) -> list[tuple[str, int]]:
    """Đọc file .txt, coi cả file là 1 'trang'."""
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        return [(f.read(), 1)]


# ---------- 1a. LẤY NỘI DUNG TỪ MỘT TRANG WEB (HTML) ----------

# Các thẻ HTML gần như chắc chắn KHÔNG phải nội dung chính (menu, quảng cáo,
# script...) - loại bỏ trước khi lấy text, để không lẫn rác vào tài liệu.
_NOISE_TAGS = (
    "script", "style", "noscript", "header", "footer", "nav", "aside",
    "form", "iframe", "svg", "button",
)


def fetch_url_as_text(url: str, timeout: int = 15) -> tuple[str, str]:
    """
    Tải 1 trang web (HTML) và bóc tách phần nội dung chính thành văn bản
    thuần, bỏ menu/quảng cáo/script. Trả về (tiêu_đề_trang, nội_dung_text).

    Chỉ dùng cho trang HTML công khai, không cần đăng nhập, không render
    bằng JavaScript (trang SPA tải nội dung bằng JS sẽ không lấy được).
    Raise ValueError/requests.RequestException với thông báo rõ ràng nếu
    không tải/đọc được, để nơi gọi hiển thị lỗi cho người dùng.
    """
    headers = {
        # Một số trang chặn request không có User-Agent giống trình duyệt thật.
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()

    content_type = resp.headers.get("Content-Type", "")
    if "html" not in content_type and not resp.text.strip().lower().startswith("<"):
        raise ValueError(
            "Link này không trả về trang HTML (có thể là file PDF/ảnh/định dạng khác - "
            "nếu là link PDF, hãy tải file về rồi tải lên bằng ô tải file bình thường)."
        )

    soup = BeautifulSoup(resp.text, "html.parser")

    title_tag = soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else url

    for tag in soup.find_all(_NOISE_TAGS):
        tag.decompose()

    # Ưu tiên lấy trong thẻ <article> hoặc <main> nếu có (thường là nội dung
    # chính của bài viết) - rơi về toàn bộ <body> nếu trang không có 2 thẻ này.
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = main.get_text(separator="\n")

    # Gộp bớt dòng trống thừa (nhiều trang để rất nhiều dòng trắng giữa các đoạn).
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()

    if len(text) < 200:
        raise ValueError(
            "Trang này gần như không có nội dung text đọc được (có thể do trang dùng "
            "JavaScript để tải nội dung, hoặc chặn truy cập tự động)."
        )

    return title, text


def safe_filename_from_url(url: str, title: str) -> str:
    """Tạo tên file .txt an toàn (không ký tự lạ) từ tiêu đề trang, kèm 1 phần
    rút gọn của URL để không trùng tên khi lưu nhiều link vào cùng DATA_DIR."""
    base = re.sub(r"[^\w\s-]", "", title, flags=re.UNICODE).strip()
    base = re.sub(r"\s+", "_", base)[:60] or "trang_web"

    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    host = re.sub(r"[^\w.-]", "", host)

    return f"{base}__{host}.txt"


# ---------- 1b. "CRAWL" NHIỀU BÀI CON TỪ 1 TRANG MỤC LỤC ----------
# Dùng cho kiểu trang "tổng hợp lý thuyết": 1 trang mục lục chứa link tới
# rất nhiều bài học con, mỗi bài là 1 trang HTML riêng. Lấy hết link khớp
# đúng 1 khuôn dạng URL (regex) trên trang mục lục, rồi tải từng bài bằng
# fetch_url_as_text() ở trên.

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


def crawl_lesson_links(index_url: str, link_pattern: str, timeout: int = 15) -> list[tuple[str, str]]:
    """
    Tải trang mục lục (index_url), tìm MỌI link <a href> mà URL (sau khi quy
    về dạng tuyệt đối) khớp với `link_pattern` (regex, ví dụ
    r"/vat-li-12-kn/ly-thuyet-bai-\\d+-.*\\.jsp$"). Trả về danh sách
    (tiêu_đề_bài, url) theo đúng thứ tự xuất hiện trên trang, đã loại bỏ
    link trùng lặp (nhiều bài có thể được link tới 2 lần trên cùng trang).
    """
    resp = requests.get(index_url, headers=DEFAULT_HEADERS, timeout=timeout)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    pattern = re.compile(link_pattern)
    seen = set()
    results = []
    for a in soup.find_all("a", href=True):
        abs_url = urljoin(index_url, a["href"].strip())
        if abs_url in seen:
            continue
        if not pattern.search(abs_url):
            continue
        seen.add(abs_url)
        title = a.get_text(strip=True) or abs_url
        results.append((title, abs_url))

    return results


def crawl_and_build(
    client,
    index_url: str,
    link_pattern: str,
    data_dir: str,
    embeddings_file: str,
    chunks_file: str,
    max_pages: int = 60,
    delay: float = 0.5,
    progress_callback=None,
) -> tuple[int, int, list[tuple[str, str]]]:
    """
    Quy trình đầy đủ: tìm link bài học trên trang mục lục -> tải từng bài ->
    lưu xuống data_dir (mỗi bài 1 file .txt) -> lập lại chỉ mục RAG 1 LẦN
    cho toàn bộ (không build lại sau mỗi bài, tránh gọi API embedding thừa).

    `progress_callback(done, total, current_title)` được gọi sau mỗi bài
    (dù thành công hay lỗi), để UI hiện tiến độ.

    Trả về (số bài lấy thành công, số đoạn tài liệu sau khi lập chỉ mục,
    danh sách lỗi dạng [(tiêu_đề_hoặc_url, thông_báo_lỗi), ...] - rỗng nếu
    không có lỗi nào).
    """
    links = crawl_lesson_links(index_url, link_pattern)[:max_pages]
    if not links:
        raise ValueError(
            "Không tìm thấy link bài học nào khớp mẫu đã cho trên trang mục lục này. "
            "Thử kiểm tra lại link hoặc mẫu link (regex)."
        )

    os.makedirs(data_dir, exist_ok=True)
    errors = []
    ok_count = 0

    for i, (title, url) in enumerate(links):
        try:
            page_title, text = fetch_url_as_text(url)
            fname = safe_filename_from_url(url, page_title or title)
            fpath = os.path.join(data_dir, fname)
            base, ext = os.path.splitext(fname)
            n = 2
            while os.path.exists(fpath):
                fpath = os.path.join(data_dir, f"{base}_{n}{ext}")
                n += 1
            with open(fpath, "w", encoding="utf-8") as out:
                out.write(text)
            ok_count += 1
        except Exception as e:
            errors.append((title or url, str(e)))

        if progress_callback:
            progress_callback(i + 1, len(links), title)
        time.sleep(delay)  # lịch sự với server, tránh gửi request quá nhanh liên tục

    num_chunks = build_vectorstore(client, data_dir, embeddings_file, chunks_file)
    return ok_count, num_chunks, errors


# ---------- 2. CHIA NHỎ VĂN BẢN (CHUNKING) ----------

def chunk_text(text: str, chunk_size: int = None, overlap: int = None) -> list[str]:
    """Chia 1 đoạn text dài thành các chunk ~chunk_size ký tự, có overlap để giữ ngữ cảnh."""
    chunk_size = chunk_size or config.CHUNK_SIZE
    overlap = overlap or config.CHUNK_OVERLAP

    text = " ".join(text.split())  # gộp khoảng trắng thừa
    if len(text) <= chunk_size:
        return [text] if text else []

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end]
        chunks.append(chunk)
        if end >= len(text):
            break
        start = end - overlap  # lùi lại một chút để đoạn sau không mất ngữ cảnh
    return chunks


# ---------- 3. TẠO EMBEDDING ----------

def embed_text(client, text: str, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
    """Gọi Gemini API để tạo embedding cho 1 đoạn text."""
    result = call_with_retry(
        client.models.embed_content,
        model=config.EMBED_MODEL,
        contents=text,
        config=types.EmbedContentConfig(task_type=task_type),
    )
    return result.embeddings[0].values


def build_vectorstore(client, data_dir: str, embeddings_file: str, chunks_file: str,
                       progress_callback=None) -> int:
    """
    Đọc toàn bộ file trong data_dir, chia chunk, tạo embedding, rồi lưu xuống
    embeddings_file/chunks_file. Trả về số chunk đã tạo.
    Dùng config.data_dir(username) / config.embeddings_file(username) /
    config.chunks_file(username) để mỗi học sinh có 1 bộ chỉ mục riêng.
    """
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(os.path.dirname(embeddings_file), exist_ok=True)

    all_chunks = []  # mỗi phần tử: {"text": ..., "source": ..., "page": ...}
    for filename in sorted(os.listdir(data_dir)):
        path = os.path.join(data_dir, filename)
        if filename.lower().endswith(".pdf"):
            pages = read_pdf(path)
        elif filename.lower().endswith(".txt"):
            pages = read_txt(path)
        else:
            continue

        for page_text, page_num in pages:
            for chunk in chunk_text(page_text):
                all_chunks.append({"text": chunk, "source": filename, "page": page_num})

    if not all_chunks:
        # Không còn file nào -> xoá sạch chỉ mục cũ, tránh dữ liệu cũ (đã xoá file) còn sót lại
        if os.path.exists(embeddings_file):
            os.remove(embeddings_file)
        if os.path.exists(chunks_file):
            os.remove(chunks_file)
        return 0

    embeddings = []
    for i, item in enumerate(all_chunks):
        vec = embed_text(client, item["text"], task_type="RETRIEVAL_DOCUMENT")
        embeddings.append(vec)
        if progress_callback:
            progress_callback(i + 1, len(all_chunks))
        time.sleep(0.3)  # tránh gọi API quá nhanh, vượt giới hạn free tier

    np.save(embeddings_file, np.array(embeddings, dtype=np.float32))
    with open(chunks_file, "w", encoding="utf-8") as f:
        json.dump(all_chunks, f, ensure_ascii=False, indent=2)

    return len(all_chunks)


# ---------- 4. TẢI VECTOR STORE ----------

def load_vectorstore(embeddings_file: str, chunks_file: str):
    """Trả về (embeddings: np.ndarray | None, chunks: list | None)."""
    if not (os.path.exists(embeddings_file) and os.path.exists(chunks_file)):
        return None, None
    embeddings = np.load(embeddings_file)
    with open(chunks_file, "r", encoding="utf-8") as f:
        chunks = json.load(f)
    return embeddings, chunks


# ---------- 4a. ĐỌC/GHI JSON DÙNG CHUNG (lớp học, bài tập, bài nộp...) ----------

def load_json(path: str, default=None):
    """Đọc 1 file JSON bất kỳ, trả về `default` (mặc định None) nếu chưa có file
    hoặc file hỏng. Dùng cho dữ liệu chung của trường (lớp/bài tập/bài nộp)."""
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def save_json(data, path: str) -> None:
    """Ghi 1 object bất kỳ (list/dict) ra file JSON, tự tạo thư mục nếu cần."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------- 4b. LƯU / TẢI LỊCH SỬ TRÒ CHUYỆN ----------

def load_chat_history(path: str) -> list:
    """Đọc lịch sử chat đã lưu từ lần trước (nếu có). Trả về [] nếu chưa có gì.
    path PHẢI là file riêng của đúng username đang đăng nhập (xem config.*_file(username))."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def save_chat_history(messages: list, path: str) -> None:
    """Lưu toàn bộ lịch sử chat hiện tại xuống file, để mở lại app vẫn còn."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(messages, f, ensure_ascii=False, indent=2)


def clear_chat_history(path: str) -> None:
    """Xoá file lịch sử chat đã lưu."""
    if os.path.exists(path):
        os.remove(path)


def load_tutor_state(path: str) -> dict:
    """Đọc 1 trạng thái nhỏ dạng dict đã lưu (chủ đề bài học hiện tại của Gia sư AI, ...)."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_tutor_state(state: dict, path: str) -> None:
    """Lưu 1 trạng thái nhỏ dạng dict, để tắt/mở lại app vẫn giữ đúng."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------- 5. TÌM KIẾM ĐOẠN LIÊN QUAN (COSINE SIMILARITY) ----------

def retrieve(client, query: str, embeddings: np.ndarray, chunks: list, top_k: int = None,
             allowed_sources: list = None):
    """
    Trả về top_k chunk có nội dung liên quan nhất tới câu hỏi.
    Nếu allowed_sources được truyền vào (danh sách tên file), CHỈ tìm trong các chunk
    thuộc đúng những file đó - dùng để giới hạn Gia sư AI trong đúng phạm vi 1 bài học.
    """
    top_k = top_k or config.TOP_K

    if allowed_sources:
        keep_idx = [i for i, c in enumerate(chunks) if c["source"] in allowed_sources]
        if not keep_idx:
            return []
        search_embeddings = embeddings[keep_idx]
        search_chunks = [chunks[i] for i in keep_idx]
    else:
        search_embeddings = embeddings
        search_chunks = chunks

    query_vec = np.array(embed_text(client, query, task_type="RETRIEVAL_QUERY"), dtype=np.float32)

    norms = np.linalg.norm(search_embeddings, axis=1) * np.linalg.norm(query_vec)
    norms[norms == 0] = 1e-10
    scores = search_embeddings @ query_vec / norms

    top_indices = np.argsort(scores)[::-1][:top_k]
    return [(search_chunks[i], float(scores[i])) for i in top_indices]
