"""Thư viện mô phỏng tương tác, gồm 2 loại:

- Mô phỏng TỰ LÀM: file .html (tự chứa đủ CSS/JS) trong thư mục simulations/, khai báo bằng khoá "file".
- Mô phỏng NGOÀI (vd. PhET): nhúng qua link, khai báo bằng khoá "url" kèm "credit" (ghi nguồn bắt buộc).

Thêm mô phỏng mới: thêm 1 mục vào danh sách SIMULATIONS bên dưới.
"""

import os
import re

import streamlit as st
import streamlit.components.v1 as components

SIM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "simulations")

SIMULATIONS = [
    {
        "id": "boyle",
        "icon": "🧪",
        "title": "Định luật Boyle (quá trình đẳng nhiệt)",
        "file": "boyle.html",
        "height": 680,
        "description": (
            "Hai xi lanh nối thông nhau chứa cùng một lượng khí ở nhiệt độ không đổi. "
            "Kéo piston xi lanh lớn để nén/giãn khí, quan sát áp suất P, thể tích V thay đổi "
            "và chuyển động của các phân tử. Kiểm chứng P·V = hằng số, xem đồ thị P–V."
        ),
        "try_it": [
            "Kéo piston sang trái/phải: thể tích tăng thì áp suất thay đổi thế nào?",
            "Quan sát tích P·V ở góc màn hình: có đổi không?",
            "Bật 'Biểu đồ P–V' để thấy dạng đường hypebol.",
            "Bật 'Quỹ đạo' để xem phân tử va chạm thành bình dày hay thưa hơn khi bị nén.",
        ],
        # Từ khoá gợi ý (so khớp sau khi bỏ khoảng trắng, dấu $ \ _ { } và viết thường)
        "keywords": [
            "boyle", "boi-lơ", "bôi-lơ", "boilơ", "bôilơ", "mariotte", "ma-ri-ốt", "mariot",
            "đẳng nhiệt", "nhiệt độ không đổi", "p1v1", "pv=const", "pv=hằngsố", "pv=hằng số",
        ],
    },
]


PHET_CREDIT = (
    "Mô phỏng bởi PhET Interactive Simulations, Đại học Colorado Boulder "
    "(https://phet.colorado.edu), giấy phép CC BY 4.0."
)


def _phet(name: str) -> str:
    # Nếu chưa có bản dịch tiếng Việt, PhET tự hiển thị tiếng Anh.
    return f"https://phet.colorado.edu/sims/html/{name}/latest/{name}_all.html?locale=vi"


SIMULATIONS += [
    {
        "id": "phet_gas",
        "icon": "🎈",
        "title": "Tính chất của khí (PhET)",
        "url": _phet("gas-properties"),
        "page": "https://phet.colorado.edu/vi/simulations/gas-properties",
        "credit": PHET_CREDIT,
        "height": 640,
        "description": (
            "Bơm khí vào hộp, thay đổi nhiệt độ, thể tích, áp suất và xem các phân tử chuyển động. "
            "Bổ sung cho mô phỏng Boyle: thử thêm định luật Charles và Gay-Lussac."
        ),
        "try_it": [
            "Giữ nhiệt độ không đổi, thu nhỏ thể tích: áp suất thay đổi thế nào?",
            "Giữ thể tích không đổi, tăng nhiệt độ: áp suất thay đổi ra sao?",
        ],
        "keywords": ["khí lí tưởng", "khí lý tưởng", "gay-lussac", "gay lussac", "charles", "sac-lơ", "đẳng tích", "đẳng áp"],
    },
    {
        "id": "phet_pendulum",
        "icon": "⏱️",
        "title": "Phòng thí nghiệm con lắc (PhET)",
        "url": _phet("pendulum-lab"),
        "page": "https://phet.colorado.edu/vi/simulations/pendulum-lab",
        "credit": PHET_CREDIT,
        "height": 640,
        "description": "Thay đổi chiều dài, khối lượng, gia tốc trọng trường và đo chu kì dao động của con lắc đơn.",
        "try_it": [
            "Tăng chiều dài dây: chu kì thay đổi thế nào?",
            "Đổi khối lượng quả nặng: chu kì có đổi không?",
        ],
        "keywords": ["con lắc đơn", "chu kì dao động", "chu kỳ dao động", "dao động điều hoà", "dao động điều hòa"],
    },
    {
        "id": "phet_wave",
        "icon": "🌊",
        "title": "Sóng trên sợi dây (PhET)",
        "url": _phet("wave-on-a-string"),
        "page": "https://phet.colorado.edu/vi/simulations/wave-on-a-string",
        "credit": PHET_CREDIT,
        "height": 640,
        "description": "Tạo sóng trên dây, đổi tần số, biên độ, độ căng và quan sát sự truyền sóng, phản xạ.",
        "try_it": [
            "Tăng tần số: bước sóng thay đổi thế nào?",
            "Đầu dây cố định và đầu tự do khác nhau ra sao khi sóng phản xạ?",
        ],
        "keywords": ["sóng cơ", "bước sóng", "sóng dừng", "phản xạ sóng"],
    },
]


def _norm(s: str) -> str:
    return re.sub(r"[\s$\\_{}]+", "", (s or "").lower())


def find_for_text(text: str) -> list[dict]:
    """Trả về các mô phỏng liên quan tới nội dung `text` (rỗng nếu không có)."""
    t = _norm(text)
    found = []
    for sim in SIMULATIONS:
        if any(_norm(k) in t for k in sim["keywords"]):
            found.append(sim)
    return found


@st.cache_data(show_spinner=False)
def _read(file: str) -> str:
    with open(os.path.join(SIM_DIR, file), encoding="utf-8") as f:
        return f.read()


def render(sim: dict, height: int | None = None) -> None:
    """Nhúng mô phỏng vào trang (iframe). Mô phỏng ngoài có thêm ghi nguồn + nút mở tab mới."""
    h = height or sim["height"]
    if "url" in sim:
        components.iframe(sim["url"], height=h, scrolling=False)
        st.caption(f"ℹ️ {sim['credit']}")
        st.link_button("↗️ Mở mô phỏng trong tab mới (nếu khung bên trên bị trống)", sim.get("page") or sim["url"])
    else:
        components.html(_read(sim["file"]), height=h, scrolling=False)


def suggest_button(text: str, key: str) -> None:
    """Dưới câu trả lời của chatbot: nếu chủ đề khớp mô phỏng thì hiện nút mở/đóng mô phỏng ngay tại chỗ."""
    for sim in find_for_text(text):
        state_key = f"sim_open_{sim['id']}_{key}"
        is_open = st.session_state.get(state_key, False)
        label = ("❌ Đóng mô phỏng: " if is_open else f"{sim['icon']} Mở mô phỏng: ") + sim["title"]
        if st.button(label, key=f"{state_key}_btn"):
            st.session_state[state_key] = not is_open
            st.rerun()
        if is_open:
            st.caption(sim["description"])
            render(sim)


def render_tab() -> None:
    """Nội dung tab '🧪 Mô phỏng'."""
    st.markdown("### 🧪 Mô phỏng tương tác")
    st.caption("Tự tay thay đổi các đại lượng và quan sát kết quả - học Vật lý bằng cách 'chơi' với hiện tượng.")
    titles = {f"{s['icon']} {s['title']}": s for s in SIMULATIONS}
    choice = st.selectbox("Chọn mô phỏng", list(titles.keys()), key="sim_tab_choice")
    sim = titles[choice]
    st.info(sim["description"])
    with st.expander("💡 Gợi ý thử nghiệm", expanded=False):
        for item in sim["try_it"]:
            st.markdown(f"- {item}")
    render(sim)
