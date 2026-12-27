import type { APIRequestContext, Page } from "@playwright/test";
import { expect, signIn, test, type Seed } from "./fixtures";

const ANSWER = "Hơi nước bốc lên nhờ nhiệt, gặp lạnh thì ngưng tụ trên hạt nhân mây.";

async function post(
  api: APIRequestContext,
  path: string,
  data?: unknown,
): Promise<any> {
  const response = await api.post(path, { data });
  if (!response.ok()) {
    throw new Error(
      `POST ${path} -> ${response.status()} ${await response.text()}`,
    );
  }
  return response.json();
}

/** Một user + topic + câu short_answer published riêng cho test này (cùng topic với seed). */
async function seedOpenQuestion(
  admin: APIRequestContext,
): Promise<{ seed: Seed; prompt: string }> {
  const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const username = `e2e-open-${suffix}`;
  const password = "e2e-pass-12345";
  await post(admin, "/api/admin/users", {
    username,
    password,
    role: "user",
  });
  const topic = await post(admin, "/api/admin/topics", {
    name: `E2E mở ${suffix}`,
  });
  const prompt = `Vì sao trời có mây? ${suffix}`;
  const created = await post(admin, "/api/admin/questions", {
    topic_id: topic.id,
    concept: { title: `Mây ${suffix}`, summary: "" },
    format: "short_answer",
    mastery_level: 3,
    level: "expert",
    content: {
      prompt,
      reference_answer: "Hơi nước ngưng tụ trên hạt nhân mây.",
      key_points: ["Hơi nước bốc lên", "Gặp lạnh ngưng tụ"],
      explanation: "",
    },
  });
  await post(admin, `/api/admin/questions/${created.id}/publish`);
  return {
    seed: {
      username,
      password,
      topicId: topic.id,
      examTitle: `E2E đề ${suffix}`,
    },
    prompt,
  };
}

async function openCard(
  page: Page,
  context: { seed: Seed; prompt: string },
): Promise<void> {
  await signIn(page, context.seed);
  await page.goto(`/study?topic_id=${context.seed.topicId}&level=expert`);
  await expect(page.getByText(context.prompt)).toBeVisible();
  // Độ tự tin bắt buộc từ bước 2 (StudyCard/StudySession khoá nhập tới khi chọn).
  await page.getByRole("button", { name: /Khá chắc chắn/ }).click();
}

test("open answer without a working AI falls back to self-grading with the reference answer", async ({
  page,
  admin,
}) => {
  test.skip(
    !!process.env.E2E_FAKE_LLM,
    "fallback needs the API on a dead gateway (no E2E_FAKE_LLM)",
  );
  const context = await seedOpenQuestion(admin);
  await openCard(page, context);

  await page.getByLabel("Câu trả lời của bạn").fill(ANSWER);
  await page.getByRole("button", { name: "Gửi câu trả lời" }).click();

  await expect(page.getByText(/AI chưa chấm được câu này/)).toBeVisible({
    timeout: 15_000,
  });
  await expect(
    page.getByText("Hơi nước ngưng tụ trên hạt nhân mây."),
  ).toBeVisible();
  await expect(page.getByText("Gặp lạnh ngưng tụ")).toBeVisible();
  await expect(page.getByRole("region", { name: "AI chấm bài" })).toHaveCount(0);
  await page.getByRole("button", { name: /^Được/ }).click();
  await expect(page.getByText("Xong lượt ôn")).toBeVisible();
});

test("AI rubric is shown, the suggested grade is preselected and the learner confirms", async ({
  page,
  admin,
}) => {
  test.skip(
    !process.env.E2E_FAKE_LLM,
    "needs the API on `make fake-llm` (E2E_FAKE_LLM=1)",
  );
  const context = await seedOpenQuestion(admin);
  await openCard(page, context);

  await page.getByLabel("Câu trả lời của bạn").fill(ANSWER);
  await page.getByRole("button", { name: "Gửi câu trả lời" }).click();

  const rubric = page.getByRole("region", { name: "AI chấm bài" });
  await expect(rubric).toBeVisible({ timeout: 15_000 });
  await expect(rubric.getByText("6,5/10")).toBeVisible();
  await expect(rubric.getByRole("row", { name: /Độ chính xác/ })).toContainText(
    "8/10",
  );
  await expect(rubric.getByRole("row", { name: /Đánh đổi/ })).toHaveCount(0);
  await expect(rubric.getByText("Thiếu ý chính.")).toBeVisible();
  await expect(
    page.getByText("Hơi nước ngưng tụ trên hạt nhân mây."),
  ).toBeVisible();

  // Gợi ý "Được" được focus sẵn; người học chốt bằng Enter (không tự động nộp).
  const good = page.getByRole("button", { name: /^Được/ });
  await expect(good).toBeFocused();
  await expect(good).toHaveAttribute("aria-keyshortcuts", "3");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Xong lượt ôn")).toBeVisible();
});

test("open answer cannot be submitted twice while the AI is grading", async ({
  page,
  admin,
}) => {
  test.skip(
    !process.env.E2E_FAKE_LLM,
    "needs the API on `make fake-llm` (E2E_FAKE_LLM=1)",
  );
  const context = await seedOpenQuestion(admin);
  await openCard(page, context);
  let posts = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      request.url().endsWith("/api/study/attempts")
    )
      posts += 1;
  });

  await page.getByLabel("Câu trả lời của bạn").fill(`${ANSWER} [[cham]]`);
  const submit = page.getByRole("button", { name: "Gửi câu trả lời" });
  await submit.click();

  await expect(
    page.getByRole("button", { name: "Đang chấm…" }),
  ).toBeDisabled();
  await expect(page.getByLabel("Câu trả lời của bạn")).toBeDisabled();
  await expect(page.getByText(/AI đang chấm câu trả lời/)).toBeVisible();
  // Bấm lại / phím Enter khi đang chấm không tạo thêm request nào.
  await page
    .getByRole("button", { name: "Đang chấm…" })
    .click({ force: true });
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("region", { name: "AI chấm bài" }),
  ).toBeVisible({ timeout: 15_000 });
  expect(posts).toBe(1);
});
