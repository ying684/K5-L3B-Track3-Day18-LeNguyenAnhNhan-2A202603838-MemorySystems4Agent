# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- **Họ và tên:** Lê Nguyễn Anh Nhân
- **MSSV:** `2A202603838`
- **Link repo và commit nền:** [K5-L3B-Track3-Day18-LeNguyenAnhNhan-2A202603838-MemorySystems4Agent](https://github.com/ying684/K5-L3B-Track3-Day18-LeNguyenAnhNhan-2A202603838-MemorySystems4Agent) — nhánh `main`, phát triển trên commit nền `fab9df1` (các số liệu và log trong `lab/results/` được sinh trực tiếp từ trạng thái mã nguồn nộp bài hiện tại; khi commit chốt nộp sẽ giữ nguyên toàn bộ mã và log này).
- **Môi trường thực tế:**
  - Hệ điều hành: Windows (PowerShell 5.1, ép chuẩn xuất UTF-8 không BOM)
  - Python cho phần bắt buộc (offline): `Python 3.12.10` trong `.venv` riêng tại gốc repo, chỉ cài đúng `lab/config/requirements.txt` (`pytest==8.4.2`, `python-dotenv==1.0.1`, `tabulate==0.9.0`).
  - Môi trường riêng cho phần mở rộng B3 (live): venv tách biệt ngoài môi trường core theo đúng `docs/RULES.md`, gọi `openai / gpt-4o-mini` ở `temperature=0.0` thông qua biến môi trường từ `.env` (file `.env` nằm trong `.gitignore`, không đưa vào Git).

Các lệnh tái hiện đầy đủ từ thư mục gốc của repo:

```powershell
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 1. Kiểm tra file khóa và toàn bộ test (hạ tầng + autograder + cá nhân)
.\.venv\Scripts\python.exe lab/tools/check_frozen.py
.\.venv\Scripts\python.exe lab/tools/test_lab.py lab/tests/autograder -q
.\.venv\Scripts\python.exe lab/tools/test_lab.py lab/tests/student -q
.\.venv\Scripts\python.exe lab/tools/test_lab.py -q

# 2. Chạy benchmark chính hai lần liên tiếp để kiểm tra tính xác định
.\.venv\Scripts\python.exe lab/src/benchmark.py
.\.venv\Scripts\python.exe lab/src/benchmark.py

# 3. Chạy thực nghiệm đối chứng B1 (confidence threshold) và B2 (memory decay) ngay trong repo
.\.venv\Scripts\python.exe lab/src/benchmark.py --bonus

# 4. (Tùy chọn B3 — chạy bằng venv live riêng khi đã cấu hình API key trong .env)
$env:LAB_FORCE_OFFLINE = "0"
python lab/src/benchmark.py --live --live-convs 3
```

## Thiết kế CP1–CP3

Mình tách hệ thống nhớ thành ba lớp độc lập với ranh giới dữ liệu rõ ràng:

1. **Short-term memory trong phạm vi một phiên (`SessionState` và cửa sổ `messages` gần nhất):**
   Ở [agent_baseline.py](../../lab/src/agent_baseline.py), `BaselineAgent` chỉ lưu danh sách tin nhắn trong `self.sessions[thread_id]`. Khi gặp câu hỏi trong cùng `thread_id`, agent quét lại các lượt `user` của chính thread đó để trả lời, nhưng khi sang `thread_id` mới thì trạng thái hoàn toàn trống và tuyệt đối không ghi hay đọc bất kỳ file `User.md` nào. Ở [agent_advanced.py](../../lab/src/agent_advanced.py), phần hội thoại ngắn hạn nằm trong danh sách `messages` gần nhất (giới hạn bởi `keep_messages`) của `CompactMemoryManager`.
2. **Persistent profile (`User.md` qua `UserProfileStore`):**
   Trong [memory_store.py](../../lab/src/memory_store.py), `UserProfileStore` ánh xạ từng `user_id` sang một file `state/profiles/<folder>/User.md` riêng, ghi UTF-8 với `newline=""` để kích thước byte trên Windows khớp chính xác độ dài chuỗi UTF-8, và `edit_text` chỉ thay đúng lần xuất hiện đầu tiên (`count=1`). Mỗi dòng có cấu trúc lưu theo mẫu `- **Nhãn** (key): giá trị <!-- turn=...;count=...;conf=... -->`, đồng thời `parse_profile_markdown` vẫn giữ nguyên các dòng văn bản tự do nếu hồ sơ được ghi trực tiếp từ bên ngoài. Ở mỗi lượt, `AdvancedAgent` luôn đọc lại `User.md` từ ổ đĩa thay vì giữ bản sao trên RAM, nên khi khởi tạo lại instance mới trên cùng `state_dir`, agent lập tức khôi phục đầy đủ hồ sơ.
3. **Compact memory (`CompactMemoryManager` và `summarize_messages`):**
   Mình dùng chung một hàm đếm `estimate_tokens(text)` cho toàn bộ hệ thống: chuẩn hóa Unicode `NFC` và gộp khoảng trắng qua `normalize_text`, trả `0` nếu chuỗi rỗng, và tính `(len(cleaned) + 3) // 4` cho chuỗi khác rỗng. Khi tổng token của `summary` cộng toàn bộ `messages` trong thread vượt `threshold_tokens` và số tin nhắn lớn hơn `keep_messages`, `CompactMemoryManager.append` giữ nguyên `keep_messages` tin cuối làm phần recent và chuyển phần tin cũ vào `summarize_messages`. Để nhiều lần compact liên tiếp không làm rơi thông tin khai báo từ đầu cuộc trò chuyện, `summarize_messages` đọc lại dòng `Facts:` từ `summary` cũ, cập nhật thêm fact mới theo thứ tự thời gian rồi giữ tối đa `max_items=6` ý tóm tắt ngắn (cắt gọn 100 ký tự đầu mỗi câu).

**Xử lý đính chính (correction), câu hỏi, nhiễu và cô lập người dùng:**
- Trước khi trích xuất trong `extract_profile_updates_scored`, mình tách văn bản thành từng câu bằng `split_sentences`, loại bỏ ngay câu nghi vấn kết thúc bằng `?`, các đuôi hỏi (`phải không`, `đúng không`, `không nhỉ`...) và các câu mệnh lệnh yêu cầu truy xuất hồ sơ (`nhắc lại giúp/cho`, `hãy nhắc`, `cho mình biết`, `tóm tắt ngắn về mình`).
- Với các câu trần thuật phức hợp vừa phủ định thông tin cũ vừa nêu thông tin mới (như *"Mình không còn ở Đà Nẵng, giờ mình chuyển sang sống ở Huế"* hoặc *"Làm ca sĩ chỉ là câu đùa, nghề của mình vẫn là data scientist"*), mình tách tiếp câu theo ranh giới mệnh đề tương phản (`chứ không`, `nhưng thực ra`, `nhưng`, `chứ`, `dù`...) rồi lọc bỏ mệnh đề chứa dấu hiệu phủ định (`không còn`, `không phải`, `không sống`), hồi tưởng cũ (`lúc đầu mình nói`, `trước đây`, `ví dụ cũ`), chuyến đi ngắn hạn (`đi họp`, `bay ra họp`, `công tác`, `du lịch`) hoặc câu đùa (`câu đùa`, `nói đùa`, `giả sử`).
- Khi cập nhật vào `User.md`, các trường đơn trị (`name`, `location`, `profession`, `favorite_drink`, `favorite_food`, `pet`) được thay thế hoàn toàn bằng giá trị mới để dữ kiện cũ hết hiệu lực biến mất hẳn khỏi hồ sơ. Với `response_style`, hàm `merge_value` giữ lại các đặc tính tương thích (như bổ sung `"tự nhiên hơn"` bên cạnh `"ngắn gọn"`), nhưng tự động loại bỏ đặc tính xung đột trực tiếp (ví dụ khi đổi sang `"chi tiết hơn"` thì gỡ bỏ `"ngắn gọn"`). Ngoài ra, hàm `_offline_response` chỉ tổng hợp câu trả lời từ dữ kiện đã lưu chứ không lặp lại câu hỏi của người dùng, tránh việc vô tình nhắc lại tên thành phố cũ hay nghề đùa nằm trong câu hỏi.
- Về an toàn đường dẫn và cô lập: `UserProfileStore.path_for` chặn mọi `user_id` rỗng hoặc chứa `..`, `/`, `\`, `:`, ký tự null, tên thiết bị Windows (`CON`, `NUL`...), kiểm tra `target.resolve().is_relative_to(self.root_dir.resolve())`, và gắn thêm hậu tố băm SHA-256 cho các ID có chữ hoa hoặc ký tự đặc biệt để hai người dùng như `UserA` và `usera` không dùng chung thư mục trên hệ thống file không phân biệt hoa thường của Windows. Trong `AdvancedAgent`, bộ nhớ phiên được khóa theo `f"{user_id}::{thread_id}"`, nên hai người dùng khác nhau dù truyền cùng một tên `thread_id` vẫn tách biệt hoàn toàn lịch sử và tóm tắt.

## Hai bảng benchmark CP4

Kết quả dưới đây trích nguyên văn từ [lab/results/benchmark.txt](../../lab/results/benchmark.txt), chạy bởi [benchmark.py](../../lab/src/benchmark.py):

Standard Benchmark (conversations.json): 10 conversations, 101 turns, 14 recall questions

| Agent    |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline |                2874 |                     12797 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced |                2839 |                     33068 |                   1.00 |               5.00 |                     926 |             0 |

Long-Context Stress Benchmark (advanced_long_context.json): 1 conversations, 16 turns, 3 recall questions

| Agent    |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|----------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline |                2713 |                     22673 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced |                2744 |                     10051 |                   1.00 |               5.00 |                     610 |            11 |

**Công thức chỉ số và giao thức đo:**
- **Chuẩn hóa và chấm `Cross-session recall` (`recall_points`):** cả câu trả lời và từng phần tử trong `expected_contains` đều được chuẩn hóa `unicodedata.normalize("NFC", s).casefold()`. Nếu `expected_contains` rỗng hoặc không khớp mục nào thì điểm $R = 0.0$; khớp một phần cho $R = 0.5$; khớp toàn bộ cho $R = 1.0$.
- **Công thức `Response quality` (`heuristic_quality`, miền giá trị $[0, 5]$):** nếu câu trả lời rỗng ($t = 0$ token) thì trả `0.0`. Ngược lại, với $t = \text{estimate\_tokens}(\text{answer})$:
  $$Q = \min\bigl(5.0,\; 3.5R + C + D\bigr)$$
  trong đó điểm súc tích $C = 0.6$ nếu $1 \le t < 3$, $C = 1.0$ nếu $3 \le t \le 80$, và $C = \max(0.2,\; 1 - (t - 80)/160)$ nếu $t > 80$ để phạt câu trả lời quá dài; điểm trả lời trực tiếp $D = 0.0$ nếu xuất hiện mẫu từ chối thiếu dữ kiện (`"chưa có thông tin"`, `"không biết"`, `"chưa biết"`), ngược lại $D = 0.5$. Đây là hàm chấm quy tắc bề mặt cho chế độ offline (vì vậy câu từ chối lịch sự của Baseline khi không nhớ được `1.00` điểm nhờ cấu trúc ngắn gọn dù $R = 0.0$), không thay thế đánh giá ngữ nghĩa của người dùng hay mô hình ngôn ngữ.
- **Phạm vi cộng token và làm sạch state:** cả hai agent nhận cùng danh sách hội thoại theo đúng thứ tự. Mỗi hội thoại nạp các `turns` vào thread `train-<id>-<idx>`, rồi hỏi ngay các câu `recall_questions`, mỗi câu trong một thread mới tinh `recall-<id>-<idx>-<q_idx>`. Ba cột `Agent tokens only` (tổng token `user + assistant` một lần cho mỗi lượt), `Prompt tokens processed` (tổng ngữ cảnh thực nạp ở mỗi lượt; ở Advanced gồm `User.md + summary + recent`, tính tin `user` hiện tại đúng một lần) và `Compactions` đều cộng trên toàn bộ cả thread học lẫn thread hỏi lại. `Memory growth (bytes)` lấy kích thước `User.md` sau khi kết thúc suite trừ trước khi chạy. Mỗi cặp `(suite, agent)` khởi tạo một `tempfile.TemporaryDirectory()` riêng qua `dataclasses.replace(config, state_dir=...)`, không đụng tới thư mục `state/` ngoài repo; hai lần chạy liên tiếp cho đầu ra trùng khớp từng ký tự (`BENCH_DETERMINISTIC=True`).

## Phân tích và test CP5

**Vì sao Advanced nhớ qua phiên mới còn Baseline quên, và đánh đổi ngắn — dài:**
- Mỗi câu hỏi recall trong benchmark được đặt ở một thread mới chưa từng có lịch sử. `BaselineAgent` chỉ tra cứu trong phạm vi thread hiện tại nên mất toàn bộ ngữ cảnh các phiên trước (`Cross-session recall = 0.00`). Ngược lại, `AdvancedAgent` đọc lại `User.md` từ đĩa ở đầu mỗi lượt nên đạt `1.00` trên cả 14 câu Standard lẫn 3 câu Stress, kể cả sau các bước đính chính nơi ở (`Đà Nẵng` $\rightarrow$ `Huế` ở Standard; `Huế` $\rightarrow$ `Đà Nẵng` ở Stress) và nghề nghiệp (`backend engineer` $\rightarrow$ `MLOps engineer`).
- **Ở hội thoại ngắn (Standard):** mỗi cuộc hội thoại chỉ dài 10–11 lượt câu ngắn nên tổng ngữ cảnh trong thread chưa vượt ngưỡng `compact_threshold_tokens = 600` (`Compactions = 0`). Lúc này, `Advanced` chưa được hưởng lợi từ việc nén lịch sử nhưng lại phải gánh chi phí nạp toàn bộ file `User.md` (tăng dần tới `926` byte) vào prompt của tất cả `101` lượt hội thoại cộng `14` lượt hỏi lại. Kết quả là `Prompt tokens processed` của `Advanced` tăng lên `33,068` so với `12,797` của `Baseline` (tăng thêm `20,271` token, tương đương gấp `2.58` lần).
- **Ở hội thoại dài (Stress):** 16 lượt văn bản dày đặc làm ngữ cảnh tích lũy của `Baseline` phình theo bậc hai $\mathcal{O}(N^2)$, đẩy `Prompt tokens processed` lên `22,673` dù chỉ có 1 cuộc hội thoại. Trong khi đó, `Advanced` kích hoạt nén `11` lần, giữ cửa sổ `4` tin nhắn gần nhất kèm bản tóm tắt gọn và hồ sơ `610` byte, kéo tổng `Prompt tokens processed` xuống còn `10,051` — **giảm `55.67%`** (`12,622` token) so với `Baseline` mà vẫn giữ trọn `Cross-session recall = 1.00`.

**Chi phí lưu trữ, nguy cơ sai lệch bộ nhớ và giới hạn của mô phỏng offline:**
- *Tăng trưởng hồ sơ (`Memory growth`):* `User.md` chiếm `926` byte sau 10 phiên Standard và `610` byte sau phiên Stress (bao gồm cả phần chú thích metadata phục vụ cơ chế confidence/decay). Nếu người dùng trò chuyện qua hàng trăm phiên với nhiều sở thích phụ, kích thước `User.md` sẽ trở thành chi phí cố định cộng dồn vào mọi lượt nếu không giới hạn số mục hoặc áp dụng cơ chế thanh lọc.
- *Nguy cơ ghi sai fact và mất chi tiết khi nén:* bộ lọc mệnh đề dựa trên mẫu từ khóa vẫn có thể hiểu nhầm câu mỉa mai hoặc phủ định kép không chứa từ khóa chuẩn, và một khi fact sai lọt vào `User.md`, nó sẽ đi theo mọi phiên sau cho tới khi được đính chính. Ở chiều ngược lại, `summarize_messages` chỉ giữ dòng `Facts:` cùng câu đầu (tối đa 100 ký tự) của 6 tin cũ gần nhất; do đó các thông tin định lượng nằm sâu giữa đoạn văn (chẳng hạn độ cao `29,500 feet` của máy bay X-59 hay mốc xác suất El Niño `80%`–`90%` của WMO trong bài Stress) sẽ bị rơi sau nhiều chu kỳ nén.
- *Giới hạn của phép đo offline:* `estimate_tokens` theo độ dài ký tự chỉ là xấp xỉ tuyến tính chứ không phản ánh đúng cách tách subword BPE tiếng Việt của từng nhà cung cấp, còn `recall_points` so khớp chuỗi con nên nếu agent diễn đạt bằng từ đồng nghĩa (như *"kỹ sư MLOps"* thay cho `"MLOps engineer"`) sẽ bị chấm thiếu điểm, hoặc ngược lại một câu trả lời liệt kê cả nơi ở cũ lẫn mới vẫn có thể đạt `1.0` điểm chuỗi nếu không đi kèm bài kiểm tra phủ định.

**Bộ test cá nhân và lỗi thực tế đã phát hiện, khắc phục:**
- Trong [test_agents.py](../../lab/tests/student/test_agents.py), mình hoàn thiện 4 bài kiểm tra cốt lõi (`test_user_markdown_read_write_edit`, `test_compact_trigger`, `test_cross_session_recall`, `test_compact_reduces_prompt_load_on_long_thread`) và bổ sung 4 bài kiểm tra mở rộng ngoài dataset: (1) kịch bản nhân vật `Minh Châu` chuyển nơi ở `Cần Thơ` $\rightarrow$ `Quy Nhơn`, lọc nhiễu công tác `Hải Phòng` và đùa `làm ca sĩ`, gộp rồi đổi hẳn style từ `"ngắn gọn"` sang `"chi tiết hơn"`, kiểm tra rò rỉ với người dùng `Quốc Bảo` dùng chung `thread_id="shared"` và đọc hồ sơ tự do của `Gia Huy`; (2) kiểm chứng ngưỡng tin cậy `B1`; (3) kiểm chứng phân rã theo lượt kết hợp tần suất củng cố `B2`; (4) kiểm chứng luồng gọi provider `B3` qua mock không dùng mạng. Toàn bộ đạt `27 passed in 0.90s` ở [pytest-core.txt](../../lab/results/pytest-core.txt) và `8 passed in 0.86s` ở [pytest-student.txt](../../lab/results/pytest-student.txt).
- **Trường hợp gỡ lỗi thực tế:** sau khi hoàn thành CP1–CP5, cả 27 bài test autograder đều xanh ngay lần đầu, nhưng khi chạy `benchmark.py` thực tế thì `Cross-session recall` của `Advanced` chỉ đạt `0.96` ở Standard và `0.83` ở Stress. Khi in hồ sơ `User.md` ở thời điểm lỗi để chẩn đoán, mình tìm ra ba nguyên nhân gốc rễ:
  1. Câu yêu cầu truy xuất ở dạng mệnh lệnh kết thúc bằng dấu chấm (*"Nhắc lại giúp mình tên và style trả lời mình thích trong stress test này."*) không có dấu `?`, khiến cụm `"giúp mình tên "` khớp nhầm vào mẫu khai báo `"mình tên "` và ghi đè tên người dùng thành `"và style trả lời mình thích..."`.
  2. Câu nhận xét sau đó muốn câu trả lời `"còn tự nhiên hơn"` ghi đè hoàn toàn trường `response_style`, làm mất yêu cầu `"ngắn gọn"` đã thiết lập ở phiên đầu.
  3. Câu bình luận tin tức *"Mình thích tin này..., mà còn phải giảm externality..."* khi tách theo dấu phẩy đã để lọt vế sau vào trường `interests`.
  Mình sửa tổng quát ở `memory_store.py` bằng cách: bổ sung nhận diện câu mệnh lệnh truy xuất kết hợp chặn đại từ tân ngữ đứng sau `giúp/cho/hỏi` và từ nối đầu giá trị tên; nâng cấp `merge_value` để giữ các đặc tính style tương thích nhưng loại bỏ đặc tính đối lập khi đính chính thật; và kiểm tra tiền tố toàn cụm trước khi tách danh sách sở thích. Sau khi sửa và khóa lại bằng các assertion hồi quy trong `test_out_of_dataset_correction_noise_and_same_thread_user_isolation`, recall đạt trọn `1.00` trên cả hai bộ dữ liệu.

## Bonus và tự đánh giá

### B1 & B2 — Confidence threshold và Memory decay có kiểm soát

Kết quả chạy trực tiếp bằng lệnh `.\.venv\Scripts\python.exe lab/src/benchmark.py --bonus` (lưu tại [bonus-experiments.txt](../../lab/results/bonus-experiments.txt)):

B1 | synthetic statements, hedges, questions and jokes

|   Threshold | Name saved   | Hedged city saved   | Noise saved   |   Fields |
|-------------|--------------|---------------------|---------------|----------|
|        0.30 | True         | True                | False         |        2 |
|        0.70 | True         | False               | False         |        1 |
|        0.98 | False        | False               | False         |        0 |

B2 | conversations.json

| TTL   |   Recall |   Bytes | Final fields                                                                              |
|-------|----------|---------|-------------------------------------------------------------------------------------------|
| None  |   1.0000 |     926 | name, location, profession, response_style, interests, favorite_drink, favorite_food, pet |
| 40    |   0.8214 |     697 | name, location, profession, response_style, interests, favorite_drink                     |
| 15    |   0.7857 |     178 | name, favorite_drink                                                                      |

- **Phân tích B1 (`confidence_threshold`):** `extract_profile_updates_scored` chấm `0.90` cho câu khẳng định rõ ràng, `0.95` cho câu đính chính tường minh (`đính chính`, `giờ`, `hiện tại`, `chuyển sang`), nhưng hạ xuống `0.45` nếu mệnh đề chứa từ rào đón chưa chắc chắn (`có thể`, `chắc là`, `hình như`, `đang phân vân`). Ở ngưỡng mặc định `0.70`, tên `"Hải Đăng"` được lưu còn dự định chưa chắc `"Có thể mình chuyển sang sống ở Đà Lạt"` bị chặn lại; hạ ngưỡng xuống `0.30` khiến thông tin dự tính lọt vào hồ sơ, trong khi nâng quá cao lên `0.98` làm rơi luôn cả câu giới thiệu tên bình thường (câu hỏi và câu đùa bị chặn ở mọi ngưỡng).
- **Phân tích B2 (`decay_ttl_turns` kết hợp tần suất xác nhận `count`):** `prune_decayed_facts` loại bỏ các trường (trừ `name`) quá hạn `current_turn - last_turn > ttl_turns` nếu số lần người dùng nhắc lại `count < 2`. Khi thử nghiệm trên 10 cuộc hội thoại `conversations.json` (tổng 115 lượt tính cả recall): ở `TTL = 40`, dung lượng hồ sơ giảm từ `926` xuống `697` byte nhưng hai dữ kiện `favorite_food` (`mì Quảng`) và `pet` (`corgi tên Bơ`) mới chỉ khai báo một lần ở `conv-04` bị hết hạn trước các câu hỏi cuối, kéo recall giảm từ `1.0000` xuống `0.8214`. Ở `TTL = 15`, chỉ còn `name` và `favorite_drink` (`cà phê sữa đá` được nhắc lại 4 lần nên vượt ngưỡng củng cố) tồn tại (`178` byte, recall `0.7857`). Thực nghiệm này cho thấy nguy cơ rất thật của decay tự động là xóa nhầm những thông tin bền vững nhưng ít được lặp lại (như thú cưng hay món ăn ruột); do đó mình giữ `decay_ttl_turns=None` làm mặc định cho luồng chuẩn.

### B3 — Chế độ Live với LLM thật (`openai / gpt-4o-mini`)

Mình triển khai luồng gọi provider thông qua `build_chat_model(self.config.model)` và đọc `input_tokens` thực tế từ `usage_metadata` của model trong cả `BaselineAgent._reply_live` lẫn `AdvancedAgent._reply_live`, đồng thời chạy đối chiếu trực tiếp Offline vs Live trên 3 hội thoại đầu của Standard (có đính chính `Đà Nẵng` $\rightarrow$ `Huế`) và toàn bộ bài Stress 16 lượt (log đã loại bỏ hoàn toàn secret tại [live-mode.txt](../../lab/results/live-mode.txt)):

Standard Slice (first 3 conversations: facts + style + Huế correction): 3 conversations, 30 turns, 4 recall questions

| Agent              |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|--------------------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline (Offline) |                 780 |                      3460 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced (Offline) |                 706 |                      7540 |                   1.00 |               5.00 |                     698 |             0 |
| Baseline (Live)    |                1268 |                     10458 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced (Live)    |                1321 |                     17371 |                   1.00 |               5.00 |                     698 |             0 |

Long-Context Stress (advanced_long_context.json: 1 conversation, 16 turns, 3 recall questions): 1 conversations, 16 turns, 3 recall questions

| Agent              |   Agent tokens only |   Prompt tokens processed |   Cross-session recall |   Response quality |   Memory growth (bytes) |   Compactions |
|--------------------|---------------------|---------------------------|------------------------|--------------------|-------------------------|---------------|
| Baseline (Offline) |                2713 |                     22673 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced (Offline) |                2744 |                     10051 |                   1.00 |               5.00 |                     610 |            11 |
| Baseline (Live)    |                5130 |                     46115 |                   0.00 |               1.00 |                       0 |             0 |
| Advanced (Live)    |                4691 |                     17606 |                   1.00 |               5.00 |                     610 |            28 |

- **So sánh Offline vs Live, chi phí và rủi ro:**
  1. *Độ chính xác truy xuất:* `Advanced (Live)` đạt `Cross-session recall = 1.00` trên cả hai phép thử (nhớ đúng nơi ở mới `Huế` ở Standard Slice và `Đà Nẵng` + `MLOps engineer` + `3 bullet` ở Stress), trong khi `Baseline (Live)` vẫn bằng `0.00` ở thread mới.
  2. *Khác biệt giữa ước lượng token offline và hóa đơn API thực tế:* số `input_tokens` thật do `gpt-4o-mini` báo về cao gấp khoảng `2.0`–`3.0` lần ước lượng ký tự offline (`46,115` so với `22,673` ở Baseline Stress) vì dấu tiếng Việt tách thành nhiều BPE subword hơn trung bình 4 ký tự/token, cộng thêm `LIVE_SYSTEM_PROMPT`, khung ChatML của OpenAI và câu trả lời tự nhiên dài hơn của LLM ở mỗi lượt. Chính vì câu trả lời assistant dài hơn, `CompactMemoryManager` nén tới `28` lần ở chế độ Live (so với `11` lần Offline), giúp **cắt giảm `61.82%` lượng input token tính phí thực tế** (`46,115` xuống `17,606` token) và rút ngắn cả thời gian chạy (`52.32s` xuống `48.35s`).
  3. *Chi phí và rủi ro vận hành:* với đơn giá tham khảo của `gpt-4o-mini` (\$0.15 / 1M input tokens, \$0.60 / 1M output tokens), toàn bộ phiên kiểm chứng 106 lời gọi tốn khoảng `91,550` input tokens (~`\$0.014` tiền input), nhưng nếu nhân lên hàng chục nghìn hội thoại dài trên môi trường sản phẩm thì mức tiết kiệm `61.82%` của compact memory tạo khác biệt chi phí rất lớn. Đổi lại, chế độ Live có độ trễ mạng cao hơn hàng trăm lần so với chạy local (`38s`–`52s` so với `0.08s`), kết quả không hoàn toàn bất biến khi nhà cung cấp cập nhật model, dễ dịch thuật ngữ tiếng Anh sang tiếng Việt nếu thiếu chỉ dẫn hệ thống rõ ràng, và đòi hỏi kiểm soát nghiêm ngặt việc ẩn API key cũng như không gửi dữ liệu cá nhân thật lên dịch vụ ngoài.

### Bảng tự đánh giá

- **Điểm bắt buộc tự đánh giá:** **`100 / 100`**
- **Điểm bonus riêng tự đánh giá:** **`+10 / 10`**

| Mã | Tiêu chí | Điểm tối đa | Tự chấm | Bằng chứng đối chiếu |
|---|---|---:|---:|---|
| C1 | CP1 — Estimator dùng chung, ổn định | 5 | 5 | `estimate_tokens` trong `lab/src/memory_store.py`, test `cp1` |
| C2 | CP1 — CRUD hồ sơ và bảo vệ đường dẫn user | 10 | 10 | `UserProfileStore`, chống thoát thư mục & va chạm tên trên Windows, test `cp1` |
| C3 | CP1 — Compact giữ recent, kế thừa fact cũ, giảm tải prompt | 15 | 15 | `summarize_messages`, `CompactMemoryManager`, giảm `55.67%` prompt token ở Stress |
| C4 | CP2 — Baseline nhớ trong thread, quên thread mới, đếm đúng | 10 | 10 | `lab/src/agent_baseline.py`, không tạo `User.md`, test `cp2` |
| C5 | CP3 — Persistent recall qua instance mới, nạp đủ 3 nguồn vào prompt | 15 | 15 | `lab/src/agent_advanced.py`, đọc lại từ đĩa mỗi lượt, test `cp3` |
| C6 | CP3 — Correction thay fact cũ, lọc câu hỏi/công tác/đùa, tách user | 10 | 10 | Tách mệnh đề & khóa `user_id::thread_id`, test `cp3` + ca `Minh Châu`/`Quốc Bảo` |
| C7 | CP4 — Định nghĩa chỉ số recall NFC/casefold & công thức quality `0–5` | 10 | 10 | `recall_points`, `heuristic_quality` trong `lab/src/benchmark.py`, mục CP4 ở trên |
| C8 | CP4 — Giao thức benchmark thread mới, state tạm sạch, lặp lại 100% | 10 | 10 | `run_agent_benchmark`, `main`, hai lần chạy đối chiếu & `lab/results/benchmark.txt` |
| C9 | CP5 — 4 test cá nhân cốt lõi có assertion thật + 4 test mở rộng | 5 | 5 | `lab/tests/student/test_agents.py`, `lab/results/pytest-student.txt` (`8 passed`) |
| C10 | CP5 — Báo cáo đúng tên file, đủ 2 bảng, phân tích đánh đổi & giới hạn | 10 | 10 | `report/individual/2A202603838_LeNguyenAnhNhan.md`, đủ bộ log trong `lab/results/` |
| **Tổng bắt buộc** | | **100** | **100** | |
| B1 | Confidence threshold có tác dụng, đối chứng trước/sau | +3 | +3 | `extract_profile_updates_scored`, test B1, bảng `0.30 / 0.70 / 0.98` trong `bonus-experiments.txt` |
| B2 | Memory decay có kiểm soát theo lượt & tần suất, phân tích quên nhầm | +3 | +3 | `prune_decayed_facts`, test B2, bảng `TTL None / 40 / 15` trong `bonus-experiments.txt` |
| B3 | Live mode chạy provider thật, ẩn secret, đối chiếu offline/live & chi phí | +4 | +4 | `_reply_live`, `--live` với `openai / gpt-4o-mini`, `lab/results/live-mode.txt` |
| **Tổng bonus** | | **+10** | **+10** | |

*Giới hạn còn lại:* bộ trích xuất dữ kiện và nhận diện ý định hỏi lại ở chế độ offline dựa trên biểu thức chính quy tiếng Việt nên dù bao phủ tốt các cấu trúc khẳng định, đính chính, phủ định và câu đùa phổ biến, nó vẫn không thể hiểu các ẩn ý ngữ nghĩa sâu hoặc đại từ quy chiếu liên câu phức tạp như một bộ trích xuất dùng LLM có cấu trúc.

## AI, tài liệu tham khảo và khó khăn

- **Khai báo công cụ AI và cách tự kiểm chứng:** trong quá trình thực hiện bài lab, mình có sử dụng trợ lý lập trình AI (Antigravity và Codex) để rà soát hợp đồng giao diện các checkpoint, gợi ý khung biểu thức chính quy tách mệnh đề tiếng Việt và hỗ trợ viết các ca kiểm thử biên. Toàn bộ mã nguồn, số liệu và bảng biểu đều do mình trực tiếp chạy kiểm chứng lại trên máy bằng bộ test tự động (`55 passed`), chẩn đoán thực nghiệm trên file `User.md` khi gặp lỗi trượt recall ở lần chạy benchmark đầu tiên, đối chiếu hai lần chạy offline độc lập và kiểm tra đầu ra thực tế với `gpt-4o-mini` trước khi hoàn thiện báo cáo.
- **Tài liệu tham khảo:**
  - Đặc tả giao diện và công thức 6 chỉ số của đề bài: [docs/contracts.md](../../docs/contracts.md)
  - Hướng dẫn triển khai từng checkpoint: [docs/student_guide.md](../../docs/student_guide.md)
  - Quy định file khóa, bảo mật `.env` và nộp bài: [docs/RULES.md](../../docs/RULES.md), [docs/SUBMISSION.md](../../docs/SUBMISSION.md)
  - Ví dụ tham khảo kiến trúc bộ nhớ đa tầng: [docs/references/examples/README.md](../../docs/references/examples/README.md)
- **Khó khăn lớn nhất và quyết định thiết kế nắm vững:** điểm dễ sai nhất của bài không nằm ở thao tác đọc ghi file mà ở ranh giới giữa *câu cung cấp thông tin* và *câu truy xuất thông tin* trong tiếng Việt tự nhiên (khi người dùng dùng câu cầu khiến kết thúc bằng dấu chấm thay vì dấu hỏi), cũng như bài toán phân biệt *bổ sung thuộc tính tương thích* với *đính chính thay thế thuộc tính mâu thuẫn*. Quyết định tách câu thành mệnh đề nhỏ trước khi lọc nhiễu và chỉ kế thừa dòng `Facts:` cô đọng qua các chu kỳ `summarize_messages` giúp mình giải quyết đồng thời cả hai mục tiêu: giữ nguyên dữ kiện gốc qua hàng chục lần compact mà vẫn kéo chi phí prompt ở hội thoại dài giảm hơn một nửa.
