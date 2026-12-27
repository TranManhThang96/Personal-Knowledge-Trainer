// Gateway OpenAI-compatible giả cho e2e: đọc các nhóm trong prompt của
// backend/app/llm.py (build_messages) rồi trả đúng số câu mỗi nhóm, chia vào hai concept.
//   node web/e2e/support/fake-llm.mjs     (hoặc: make fake-llm)
//   QUIZZ_LLM_BASE_URL=http://127.0.0.1:9101/v1 make api
//   E2E_FAKE_LLM=1 make e2e E2E_ARGS="e2e/admin-sources.spec.ts"
import { createServer } from "node:http";

const port = Number(process.env.FAKE_LLM_PORT ?? 9101);
const GROUP = /- (\w+), mastery_level (\d), level (\w+): tối đa (\d+) câu/g;

function contentFor(format, label) {
  switch (format) {
    case "flashcard":
      return { front: `Thẻ ${label}?`, back: `Đáp án ${label}` };
    case "vocab":
      return { word: `word-${label}`, part_of_speech: "noun", meaning: `nghĩa ${label}`, ipa: "", examples: [] };
    case "mcq":
      return {
        prompt: `Trắc nghiệm ${label}?`,
        options: ["Sai một", "Đúng", "Sai hai"],
        answer: "Đúng",
        explanation: `Vì ${label}`,
      };
    case "true_false":
      return { prompt: `Mệnh đề ${label}`, options: ["Đúng", "Sai"], answer: "Đúng", explanation: `Vì ${label}` };
    case "short_answer":
      return {
        prompt: `Giải thích ${label}`,
        reference_answer: `Đáp án mẫu ${label}`,
        key_points: ["ý một", "ý hai"],
        explanation: "",
      };
    default:
      return {
        situation: `Tình huống ${label}`,
        prompt: `Bạn làm gì với ${label}?`,
        reference_answer: `Đáp án mẫu ${label}`,
        key_points: ["ý một"],
        tradeoffs: ["đánh đổi một"],
        explanation: "",
      };
  }
}

// Prompt chấm bài từ backend/app/grading.py: system chứa "giám khảo chấm câu", user có
// JSON {"criteria": [...], "answer": "..."} trong code fence.
function gradingReply(messages) {
  const user = messages.find((message) => message.role === "user")?.content ?? "";
  const block = /```json\n([\s\S]*?)\n```/.exec(user)?.[1];
  const payload = block ? JSON.parse(block) : { criteria: [], answer: "" };
  const SCORES = { accuracy: 8, understanding: 7, explanation: 6, tradeoffs: 6, completeness: 5 };
  return {
    criteria: payload.criteria.map((name) => ({
      name,
      score: SCORES[name] ?? 6,
      rationale: `Lý do cho ${name}`,
    })),
    feedback: "Thiếu ý chính.",
  };
}

export function buildReply(prompt) {
  const tag = /E2E-[a-z0-9]+/.exec(prompt)?.[0] ?? "E2E-none";
  const concepts = [
    { title: `Lãi kép ${tag}`, summary: "Lãi tính trên lãi.", questions: [] },
    { title: `Lạm phát ${tag}`, summary: "Giá chung tăng.", questions: [] },
  ];
  for (const [, format, mastery, level, count] of prompt.matchAll(GROUP)) {
    for (let n = 0; n < Number(count); n += 1) {
      concepts[n % 2].questions.push({
        format,
        mastery_level: Number(mastery),
        level,
        content: contentFor(format, `${tag}-${format}-${n}`),
      });
    }
  }
  return { concepts: concepts.filter((concept) => concept.questions.length > 0) };
}

const server = createServer((request, response) => {
  if (request.method !== "POST" || !request.url?.endsWith("/chat/completions")) {
    response.writeHead(404).end();
    return;
  }
  let raw = "";
  request.on("data", (chunk) => (raw += chunk));
  request.on("end", () => {
    const { messages = [] } = JSON.parse(raw || "{}");
    const respond = (content) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(
        JSON.stringify({
          id: "chatcmpl-fake",
          object: "chat.completion",
          created: 1,
          model: "fake",
          choices: [
            {
              index: 0,
              finish_reason: "stop",
              message: { role: "assistant", content: JSON.stringify(content) },
            },
          ],
        }),
      );
    };
    const system = messages.find((message) => message.role === "system")?.content ?? "";
    const prompt = messages.find((message) => message.role === "user")?.content ?? "";
    const isGrading = system.includes("giám khảo chấm câu");
    const content = isGrading ? gradingReply(messages) : buildReply(prompt);
    // Câu trả lời chứa [[cham]] thì chậm 1.5s để e2e thấy trạng thái đang chấm.
    if (isGrading && prompt.includes("[[cham]]")) {
      setTimeout(() => respond(content), 1500);
      return;
    }
    respond(content);
  });
});

if (import.meta.url === `file://${process.argv[1]}`) {
  server.listen(port, "127.0.0.1", () => console.log(`fake-llm: http://127.0.0.1:${port}/v1`));
}
