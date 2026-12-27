# Pipeline nội dung AI

Nguồn: spec mục 9.1–9.2. Code: `backend/app/extract.py`, `chunking.py`, `llm.py`,
`embeddings.py`, `dedupe.py`, `generation.py`, `jobs.py`, `generation_runner.py`,
`admin/candidates.py`.

## Luồng

1. Admin tạo nguồn: dán văn bản, tải PDF hoặc nhập URL. `api` trích văn bản ngay trong
   request và trả `preview` 500 ký tự.
2. Admin tạo job: chọn nguồn, chủ đề và **bảng nhóm** `{format, mastery_level, level, count}`
   (preset "bộ đầy đủ" điền sẵn). `api` ghi `generation_jobs` rồi trả ngay.
   **Paste & Generate** (trang Nguồn & sinh) gộp hai bước: dán văn bản → `POST
   /api/admin/sources/text` → `POST /api/admin/jobs` với preset → mở màn duyệt khi job xong.
3. Runner **trong process `api`** claim job, chia văn bản thành chunk, gọi LLM tuần tự và ghi
   `generation_candidates` (mỗi câu một dòng, kèm concept nháp). Không có question nào được
   tạo ở bước này.
4. Runner gắn embedding và điểm trùng cho candidate, rồi đánh job `succeeded`.
5. Admin poll job; khi xong, mở modal duyệt: candidate nhóm theo `concept_key`; sửa tên và
   tóm tắt concept, chọn concept có sẵn hoặc tạo mới, sửa/bỏ từng câu, chọn/bỏ hàng loạt.
6. `POST /api/admin/jobs/{id}/commit` mới ghi `concepts` và `questions` (mặc định `draft`,
   tuỳ chọn `published`).

Không có tiến trình nền riêng. Một instance `api` giữ advisory lock và chạy runner; instance
khác vẫn phục vụ request.

### Tham số job

```json
{"groups": [{"format": "flashcard", "mastery_level": 1, "level": "easy", "count": 5}]}
```

| Quy tắc | Giá trị |
|---|---|
| `format` | `flashcard`, `vocab`, `mcq`, `true_false`, `short_answer`, `scenario` |
| `mastery_level` | 1..4 |
| `level` | `easy`, `medium`, `hard`, `expert` |
| `count` | 1..50 mỗi nhóm; tổng ≤ 50 và ≤ `QUIZZ_MAX_JOB_ITEMS` |
| Trùng | không được lặp bộ ba `(format, mastery_level, level)` |

Preset "bộ đầy đủ": 5 `flashcard` L1 `easy`, 5 `mcq` L2 `medium`, 3 `short_answer` L3
`medium`, 2 `scenario` L4 `hard`. Job cũ `{kind, levels}` được migration `0012` dịch sang
`groups` (flashcard → flashcard L1, vocab → vocab L1, question → mcq L2, giữ số lượng từng level).

## Trích văn bản

| Nguồn | Cách làm | Lỗi |
|---|---|---|
| Văn bản dán | `clean_text` bỏ NUL, chuẩn hoá `\r\n`, cắt khoảng trắng cuối dòng | rỗng → 422; quá 200.000 ký tự → 413 |
| PDF | `pypdf` trong threadpool | không có text layer → 422; tệp hỏng → 422; quá 20 MB → 413 |
| URL | `httpx` tải, `trafilatura` bóc nội dung chính | xem mục chống SSRF |

Byte NUL bị bỏ vì PostgreSQL không nhận `\x00` trong cột `text`.

## Chống SSRF cho URL

- Chỉ `http`/`https`; URL có userinfo bị từ chối.
- Phân giải DNS, từ chối mọi địa chỉ loopback/private/link-local/reserved/multicast, kể cả
  IPv4-mapped IPv6.
- Kết nối đúng IP đã kiểm tra, giữ `Host` và SNI gốc.
- `trust_env=False`; redirect tối đa 3 lần, kiểm tra lại mỗi lần; timeout 15 giây; trần 5 MB.
- Chỉ nhận `text/html` và `application/xhtml+xml`.

## Prompt và schema

Một lần gọi cho mỗi chunk. Prompt nêu chủ đề, danh sách nhóm (`format, mastery_level, level:
tối đa N câu`), thang level/mastery và schema `content` **chỉ của các format được yêu cầu**;
văn bản nguồn nằm giữa `<<<` và `>>>`. Client ép `response_format={"type": "json_object"}`;
nếu gateway trả 400 vì không hỗ trợ, thử lại một lần không kèm tham số rồi dựa vào prompt +
validate + retry.

Đầu ra:

```json
{"concepts": [{"title": "...", "summary": "...",
  "questions": [{"format": "mcq", "mastery_level": 2, "level": "medium", "content": {"...": "..."}}]}]}
```

- `content` validate bằng `parse_content(format, raw)`; câu vượt `count` của nhóm bị bỏ, concept
  mất hết câu thì bỏ; bộ ba `(format, mastery_level, level)` không được yêu cầu, sai schema hay
  `title` rỗng/quá 200 ký tự là lỗi.
- Lỗi thì retry một lần kèm lý do; sai nữa thì job `failed` với lý do đó, candidate của các
  chunk trước giữ nguyên (đã gắn điểm trùng).
- Chia chunk: mỗi nhóm chia `count` cho các chunk theo floor + phần dư dồn cho chunk đầu; nhóm
  có phần chia 0 bị bỏ khỏi chunk đó (5 câu qua 3 chunk → 2, 2, 1).
- Concept giữa các chunk gom theo `concept_key = sha256(fold(title))`; title/summary của lần
  xuất hiện đầu thắng, kể cả khi job bị reclaim và chạy lại.

## Chống trùng

Ba lớp, chạy khi sinh candidate và chạy lại lúc commit:

| Lớp | Cách | Hành vi |
|---|---|---|
| Hash chính xác | `(topic_id, content_hash)` | Trùng trong cùng topic: chặn |
| Cosine embedding | `questions.embedding <=> candidate.embedding`, cùng `format` | ≥ 0.97 cùng topic: chặn; ≥ 0.92: cảnh báo, cần `force` |
| Trigram | `similarity(questions.content_key, candidate.content_key)`, cùng `format` | Fallback khi không có embedding; ≥ 0.85 cảnh báo |

- Trùng chéo chủ đề chỉ cảnh báo, không chặn.
- Câu `archived` vẫn tham gia so khớp.
- Lỗi gateway embeddings không làm job thất bại: candidate không có vector và dùng trigram.
- `QUIZZ_EMBEDDING_MODEL` rỗng = tắt so khớp ngữ nghĩa.
- `content_key` theo format: `flashcard` → fold(front); `vocab` → fold(word)+POS; `mcq`/
  `true_false`/`short_answer` → fold(prompt); `scenario` → fold(situation)+fold(prompt). Cùng câu
  chữ ở format khác không bị coi là trùng.

## Hạ tầng extension

User app không phải superuser, nên extension được cài một lần vào schema riêng:

```sql
create schema if not exists extensions;
create extension if not exists vector schema extensions;
create extension if not exists pg_trgm schema extensions;
grant usage on schema extensions to <app_user>, <test_user>;
alter role <app_user> set search_path = "$user", public, extensions;
alter role <test_user> set search_path = "$user", public, extensions;
```

Dev/test: `make db-extensions`. Production: chạy `deploy/extensions.sql` bằng superuser trước
`alembic upgrade head`. Chiều vector cố định 1536 trong DDL.

## Hàng đợi

- Runner giữ `pg_try_advisory_lock(763001)` suốt đời; chỉ một instance xử lý job.
- Claim: `SELECT ... WHERE status='queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED`.
- Heartbeat mỗi 30 giây. Job `running` có heartbeat cũ hơn 5 phút bị đưa về `queued` và
  `attempts + 1`; đủ 3 lần thì `failed`.
- Shutdown: task bị cancel, connection giữ lock đóng, job đang chạy được reclaim sau đó.
- Job bị reclaim chạy lại từ chunk đầu; candidate đã ghi bị `ON CONFLICT DO NOTHING` chặn nên
  không nhân đôi, chỉ tốn lại token của các chunk đã xong.

## Giới hạn mặc định

| Giới hạn | Giá trị | Biến |
|---|---|---|
| Ký tự nguồn | 200.000 | `QUIZZ_MAX_SOURCE_CHARS` |
| PDF | 20 MB | `QUIZZ_MAX_PDF_BYTES` |
| Trang tải từ URL | 5 MB | `QUIZZ_MAX_URL_BYTES` |
| Timeout URL | 15 giây | `QUIZZ_URL_TIMEOUT_SECONDS` |
| Redirect | 3 | `QUIZZ_URL_MAX_REDIRECTS` |
| Item mỗi job | 50 | `QUIZZ_MAX_JOB_ITEMS` |
| Ký tự mỗi chunk | 8.000 | `QUIZZ_LLM_CHUNK_CHARS` |
| Poll job | 2 giây | `QUIZZ_WORKER_POLL_SECONDS` |
| Heartbeat | 30 giây | `QUIZZ_WORKER_HEARTBEAT_SECONDS` |
| Job chết | 300 giây | `QUIZZ_WORKER_STALE_SECONDS` |
| Số lần chạy | 3 | `QUIZZ_WORKER_MAX_ATTEMPTS` |
| Bật runner | `true` | `QUIZZ_GENERATION_ENABLED` |

## Commit

`POST /api/admin/jobs/{id}/commit`:

```json
{"publish": false,
 "concepts": [{"concept": {"id": 12} , "questions": [{"candidate_id": 1, "include": true, "force": false}]},
              {"concept": {"title": "Lãi kép", "summary": "..."}, "questions": [{"candidate_id": 2, "include": true,
               "format": "short_answer", "mastery_level": 3, "level": "medium", "content": {"...": "..."}}]}]}
```

- Chỉ nhận job `succeeded` (409 nếu chưa); concept có sẵn phải thuộc chủ đề của job (422).
- Validate lại content theo format; chấm trùng lại lúc commit: trùng chính xác tự vào
  `skipped` (`reason: duplicate`, `question_id`), cảnh báo tương tự cần `force` (422 kèm
  `candidate_id` và `matches`).
- Một transaction: concept mới chỉ được tạo khi có ít nhất một câu thực sự được lưu; `questions`
  chèn `ON CONFLICT DO NOTHING`; candidate thành `saved` + `question_id` (hoặc `discarded`).
  Một câu sai làm cả commit rollback.
- Candidate đã `saved` bị bỏ qua, nên gọi lại không nhân đôi và không tạo concept rỗng.
- `publish=true` chỉ áp cho câu vừa commit; không có đường tự publish.
- Trả `{saved, skipped, questions, concepts_created}`.

## Chạy lại và lỗi

- LLM lỗi mạng/SDK: job `failed`, admin tạo job mới.
- Chunk sai schema: retry một lần kèm lỗi; vẫn sai thì job `failed`, candidate của các chunk
  trước vẫn còn trong DB để duyệt.
- Embeddings lỗi: log warning, candidate dùng trigram.
- Job `queued`/`running` lúc upgrade `0012` chạy lại với `params` đã dịch sang `groups`.

## Chấm câu tự luận bằng AI

- Module `backend/app/grading.py`: `grade_answer(llm, *, format, content, answer, timeout)` gọi
  gateway qua `JsonLlm` (cùng `app.state.grader`, khởi tạo trong `create_app`), không đụng DB.
- Tiêu chí: `short_answer` → `accuracy, understanding, explanation, completeness`;
  `scenario` → `accuracy, understanding, tradeoffs, completeness`. Mỗi tiêu chí `0..10` +
  `rationale`; `total_score` = trung bình làm tròn 1 chữ số (half-up); dải grade trong
  `GRADE_BANDS`: `< 4` → `again`, `4 ≤ total < 6` → `hard`, `6 ≤ total < 8.5` → `good`,
  `≥ 8.5` → `easy`.
- Prompt: ngôn ngữ câu hỏi; chỉ dựa vào `reference_answer`/`key_points`/`tradeoffs`, không
  kiến thức ngoài; nghiêm khắc; câu trả lời người học chỉ là dữ liệu trong user message.
- Lỗi JSON/schema (thiếu/thừa/trùng tiêu chí, điểm ngoài `0..10`, NaN) → retry đúng một lần
  kèm lý do; vẫn sai hoặc `LlmError` → `evaluation=null`. `QUIZZ_GRADING_TIMEOUT_SECONDS`
  (mặc định 20s) là tổng cho cả lần gọi đầu + retry; hết giờ thì cancel request và trả `null`.
- `POST /api/study/attempts` cho câu mở commit attempt (chưa grade) trước, chấm ngoài
  transaction; thành công ghi `ai_evaluations` (`source='ai'`, `model=QUIZZ_LLM_MODEL`) và trả
  `attempt.evaluation`; mọi trường hợp trả `needs_self_grade=true`, `reference_answer`,
  `key_points`, `tradeoffs`. AI chỉ gợi ý — người học chốt qua `/grade` (ghi `source='human'`
  khi sửa điểm), lúc đó FSRS mới đổi.
