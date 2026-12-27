# SRS: cách tính lịch ôn

Hàm duy nhất quyết định lịch là `backend/app/srs.py:schedule(state, grade, now)`, bọc
thư viện [`fsrs`](https://github.com/open-spaced-repetition/py-fsrs) bản 6.3.4 (pin).
Đổi tham số ở đây, không rải logic sang router.

## Cấu hình

`Scheduler(learning_steps=(), relearning_steps=())`: `desired_retention = 0.9`, trọng số
mặc định của thư viện, fuzzing bật (chỉ áp cho khoảng ≥ 3 ngày). Không có learning step
nên mọi lượt chấm đều xếp lịch theo ngày: một câu gặp tối đa một lần mỗi ngày.

## Trạng thái

| Cột | Ý nghĩa |
|---|---|
| `state` | 1 Learning (chưa ôn lần nào), 2 Review, 3 Relearning (không dùng khi không có relearning step) |
| `step` | bước learning; `0` khi chưa ôn, `NULL` khi ở Review |
| `stability`, `difficulty` | tham số FSRS; `NULL` khi chưa ôn |
| `due_at`, `last_review` | lần đến hạn kế tiếp, lần ôn gần nhất |
| `reps` | số lượt ôn (mọi grade) |
| `lapses` | số lần chấm `again`; `> 0` thì câu vào **Câu sai** khi đến hạn |

Grade → rating: `again=1`, `hard=2`, `good=3`, `easy=4`. Câu quiz chỉ nhận `good` (đúng)
hoặc `again` (sai); `hard`/`easy` chỉ dành cho thẻ.

## Ví dụ (fuzzing tắt)

| Lượt | Lần gặp sau |
|---|---|
| Câu mới: `again` / `hard` / `good` / `easy` | 1 / 1 / 2 / 8 ngày |
| `good` rồi `good` đúng hạn | thêm 11 ngày |
| `good` rồi `again` đúng hạn | 1 ngày |

## Migration từ SM-2

Migration `0009` replay toàn bộ `review_logs` theo thời gian qua FSRS (fuzzing tắt) để
dựng lại `review_states`; dòng không có log giữ `due_at` và bắt đầu như câu mới ở lượt
ôn kế tiếp. Migration không import `app.*`. Backup trước khi upgrade: downgrade chỉ
khôi phục cột SM-2 với giá trị xấp xỉ (`ease = 2.5`).

## Lịch theo câu hỏi (bước 3)

Migration `0011` đổi `items` thành `questions`, `review_logs` thành `attempts` và
`review_states.item_id` thành `question_id`. Mọi câu hỏi thuộc một `concept_id`; lịch vẫn
tính riêng cho từng câu. Mỗi lượt làm ghi một `Attempt`:

- `flashcard`/`vocab`: người học chọn grade; attempt lưu grade và cập nhật FSRS ngay.
- `mcq`/`true_false`: server chấm theo `answer` (grade `good`/`again`) rồi cập nhật FSRS.
- `short_answer`/`scenario`: attempt lưu `answer = {"text": ...}` với `grade = NULL` và
  **chưa** có `review_states`/lịch. Khi người học xác nhận qua
  `POST /api/study/attempts/{attempt_id}/grade`, lịch được cập nhật đúng một lần; gọi lần
  hai trả 409. `correct` cũng NULL cho tới lúc đó.
- `exam`: nộp đề ghi một attempt cho mỗi câu (`confidence = NULL`, `exam_attempt_id`) và cập
  nhật `review_states` trong cùng transaction.

Attempt chưa chấm (`grade NULL`) không tính vào `reviews_today`, accuracy 7 ngày, chuỗi ngày
hay accuracy của chủ đề.

## Độ tự tin và điểm mù

Mỗi lượt ôn (`study`, `wrong_queue`) ghi `attempts.confidence`: 1 Không biết, 2 Đoán,
3 Khá chắc chắn, 4 Hoàn toàn chắc chắn. API từ chối (422) lượt ôn thiếu giá trị này. Đề kiểm
tra chưa hỏi độ tự tin nên attempt `exam` và dữ liệu cũ trước migration `0010` có
`confidence = NULL`. **Độ tự tin không ảnh hưởng lịch**: `schedule()` không nhận tham số này.

`backend/app/insights.py` tính từ `attempts` trong 30 ngày gần nhất
(`INSIGHTS_WINDOW_DAYS`), chỉ gồm attempt có cả `confidence` và `correct` khác NULL:

- **Chính xác** của chủ đề = tỷ lệ `correct = true` trong số attempt có `confidence` và kết quả.
- **Độ tự tin** = trung bình confidence quy đổi `1 → 0`, `2 → 35`, `3 → 70`, `4 → 95`.
- **Nhận định**: chính xác ≥ 75% và tự tin ≥ 70 → Tương đối vững; chính xác ≥ 75%, tự tin < 70
  → Thiếu tự tin; chính xác < 75%, tự tin ≥ 70 → Có dấu hiệu hiểu sai; còn lại Cần củng cố;
  chưa có lượt nào có độ tự tin → Đang học.
- **Điểm mù**: attempt có `confidence >= 3` và `correct = false`; nhóm theo khái niệm
  (`Question.concept_id`), trả `concept_id`, `concept_title`, số lần, lần gần nhất, confidence
  trung bình và danh sách `question_ids`; câu đã lưu trữ không hiện. Sắp theo số lần giảm dần
  rồi gần nhất.

Chủ đề xuất hiện khi có ít nhất một câu `published`. Cửa sổ tính từ `now - 30 ngày` (attempt
đúng 30 ngày + 1 phút trước bị loại). Endpoint: `GET /api/insights/knowledge`.


## Kế hoạch ngày (planner)

`backend/app/planner.py:plan_day` dựng hàng đợi cho `GET /api/study/queue?mode=normal|busy`.
Phần chọn câu là hàm thuần `select_plan`/`interleave` (test bằng dãy tường minh); phần SQL
chỉ lấy ứng viên. FSRS vẫn quyết định *khi nào* một câu đến hạn; planner quyết định *hôm nay
làm gì* với ngân sách thời gian.

| Thành phần | Quy tắc |
|---|---|
| Ngân sách | `mode=normal` → `users.daily_minutes` (mặc định 15); `mode=busy` → `users.busy_minutes` (mặc định 5) |
| Ước lượng/câu | flashcard 20s, vocab 20s, mcq 30s, true_false 30s, short_answer 90s, scenario 180s (`ESTIMATE_SECONDS`) |
| Thứ tự | (1) đến hạn: concept có blind spot 30 ngày gần nhất, rồi `lapses` giảm dần, rồi `due_at` tăng dần; (2) kiểm tra chéo; (3) câu chưa làm của concept đã giới thiệu, mastery thấp trước, cùng mastery theo `FORMAT_ORDER`; (4) concept mới |
| Cắt theo ngân sách | thêm lần lượt tới khi câu kế tiếp làm tổng vượt ngân sách thì dừng (không nhảy cóc). Luôn giữ ít nhất một câu nếu có ứng viên, kể cả khi một mình nó vượt ngân sách |
| Tạm dừng nạp mới | tổng ước lượng của **toàn bộ** câu đến hạn **>** ngân sách → không thêm concept mới, `paused_new=true`. Bằng đúng ngân sách thì không tạm dừng |
| Concept mới | tối đa `daily_new_concepts - introduced_today`, mỗi concept một câu mức mastery thấp nhất, theo `concepts.id` tăng dần |
| `introduced_today` | số concept có attempt đầu tiên trong ngày (theo `APP_TIMEZONE`), mọi context, kể cả `exam` |
| Interleaving | xếp lại tham lam: câu kế tiếp khác topic với câu trước, không được thì khác concept, không được thì giữ thứ tự ưu tiên |
| Không học bù | câu quá hạn nhiều ngày là câu đến hạn bình thường: xuất hiện một lần, tốn một suất ước lượng |

### Kiểm tra chéo và mastery

- Chuỗi đúng liên tiếp của một câu là dãy `attempts.correct = true` gần nhất, bỏ qua attempt
  chưa có `grade` (câu mở đang chờ người học xác nhận). Không lưu cờ riêng.
- Mastery của concept là `mastery_level` cao nhất trong các câu có chuỗi ≥ `CROSS_CHECK_STREAK`
  (= 2); tính cả câu đã `archived`; chưa có thì 0.
- Kiểm tra chéo: concept có mastery `m ≥ 1` và còn câu published chưa từng làm (chưa có
  `review_states`) ở mức `> m` thì đưa vào kế hoạch câu ở mức **cao hơn gần nhất** (spec ghi
  "mức cao nhất gần đó"; planner hiểu là nhích lên từng mức một). Mỗi concept chỉ góp tối đa
  một câu chưa làm mỗi ngày. Lý do trả về là `cross_check`; không tính vào concept mới và
  không đụng lịch FSRS của câu đã làm.

`GET /api/stats` trả `new_remaining = max(0, daily_new_concepts - introduced_today)`.

