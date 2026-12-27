import type { APIRequestContext, Page } from "@playwright/test";
import { expect, test } from "./fixtures";

const RIGHT = "Đáp án đúng";
const WRONG = "Đáp án sai";

async function send(
  api: APIRequestContext,
  method: "post" | "patch",
  path: string,
  data?: unknown,
) {
  const response = await api[method](path, { data });
  if (!response.ok()) {
    throw new Error(`${method} ${path} -> ${response.status()} ${await response.text()}`);
  }
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}

interface World {
  username: string;
  password: string;
  topicId: number;
  userId: number;
  suffix: string;
}

async function world(
  admin: APIRequestContext,
  limits: Record<string, number>,
): Promise<World> {
  const suffix = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const username = `plan-${suffix}`;
  const password = "e2e-pass-12345";
  const user = await send(admin, "post", "/api/admin/users", {
    username,
    password,
    role: "user",
  });
  await send(admin, "patch", `/api/admin/users/${user.id}`, limits);
  const topic = await send(admin, "post", "/api/admin/topics", {
    name: `Plan ${suffix}`,
  });
  return { username, password, topicId: topic.id, userId: user.id, suffix };
}

async function question(
  admin: APIRequestContext,
  w: World,
  title: string,
  format: "flashcard" | "mcq",
  mastery: number,
): Promise<{ id: number; concept_id: number }> {
  const content =
    format === "flashcard"
      ? { front: `${title} ${w.suffix}`, back: "Mặt sau" }
      : {
          prompt: `${title} ${w.suffix}`,
          options: [RIGHT, WRONG],
          answer: RIGHT,
          explanation: "Giải thích",
        };
  const created = await send(admin, "post", "/api/admin/questions", {
    topic_id: w.topicId,
    concept: { title: `${title} ${w.suffix}`, summary: "" },
    format,
    mastery_level: mastery,
    level: "easy",
    content,
  });
  await send(admin, "post", `/api/admin/questions/${created.id}/publish`);
  return created;
}

async function login(page: Page, w: World) {
  await page.goto("/login");
  await page.getByLabel("Tên đăng nhập").fill(w.username);
  await page.getByLabel("Mật khẩu", { exact: true }).fill(w.password);
  await page.getByRole("button", { name: "Đăng nhập" }).click();
  await expect(page.getByTestId("plan-card")).toBeVisible();
}

test("busy day: the toggle switches to the busy budget and the study plan shrinks", async ({
  page,
  admin,
}) => {
  const w = await world(admin, {
    daily_minutes: 15,
    busy_minutes: 1,
    daily_new_concepts: 4,
  });
  for (const n of [1, 2, 3, 4]) await question(admin, w, `Câu ${n}`, "mcq", 2);

  await login(page, w);
  const card = page.getByTestId("plan-card");
  await expect(card.getByText("Ngân sách 15 phút")).toBeVisible();
  // Neutral wording only: no warning about losing a streak.
  await expect(page.getByText(/mất chuỗi|sắp mất|streak/i)).toHaveCount(0);

  await page.getByRole("switch", { name: "Hôm nay bận" }).click();
  await expect(card.getByText("Ngân sách 1 phút")).toBeVisible();

  const normal = await (
    await page.request.get(`/api/study/queue?topic_id=${w.topicId}`)
  ).json();
  const busy = await (
    await page.request.get(`/api/study/queue?topic_id=${w.topicId}&mode=busy`)
  ).json();
  // 4 mcq x 30s = 2 minutes of work; one minute of busy budget keeps two.
  expect([normal.count, normal.estimated_minutes, normal.budget_minutes]).toEqual([
    4, 2, 15,
  ]);
  expect([busy.count, busy.estimated_minutes, busy.budget_minutes]).toEqual([2, 1, 1]);

  await page.goto(`/study?topic_id=${w.topicId}&mode=busy`);
  await expect(page.getByText("1/2", { exact: true })).toBeVisible();
});

test("with no backlog the plan keeps new concepts and shows no pause notice", async ({
  page,
  admin,
}) => {
  const w = await world(admin, {
    daily_minutes: 1,
    busy_minutes: 1,
    daily_new_concepts: 5,
  });
  const cards = [];
  for (const n of [1, 2, 3, 4]) {
    cards.push(await question(admin, w, `Ôn ${n}`, "flashcard", 1));
  }
  const fresh = await question(admin, w, "Khái niệm mới", "flashcard", 1);

  await login(page, w);
  const origin = new URL(page.url()).origin;
  // Meet four cards today. FSRS schedules them for tomorrow, so nothing is due:
  // no backlog, the fifth concept is still offered, and the notice stays hidden.
  for (const c of cards) {
    const ok = await page.request.post("/api/study/attempts", {
      data: { question_id: c.id, context: "study", confidence: 3, grade: "good" },
      headers: { Origin: origin },
    });
    expect(ok.ok()).toBeTruthy();
  }
  const plan = await (
    await page.request.get(`/api/study/queue?topic_id=${w.topicId}`)
  ).json();
  expect(plan.paused_new).toBe(false);
  expect(plan.items.map((i: { question_id: number }) => i.question_id)).toEqual([
    fresh.id,
  ]);
  await page.reload();
  await expect(page.getByTestId("plan-card")).toBeVisible();
  await expect(page.getByText(/chưa thêm khái niệm mới/)).toHaveCount(0);
});

test("insights lists concepts with mastery and a blind spot flag", async ({
  page,
  admin,
}) => {
  const w = await world(admin, {
    daily_minutes: 15,
    busy_minutes: 5,
    daily_new_concepts: 5,
  });
  const solid = await question(admin, w, "Vững", "flashcard", 1);
  const blind = await question(admin, w, "Điểm mù", "mcq", 2);

  await login(page, w);
  const origin = new URL(page.url()).origin;
  const post = (data: unknown) =>
    page.request.post("/api/study/attempts", {
      data,
      headers: { Origin: origin },
    });
  for (let round = 0; round < 2; round += 1) {
    const ok = await post({
      question_id: solid.id,
      context: "study",
      confidence: 3,
      grade: "good",
    });
    expect(ok.ok()).toBeTruthy();
  }
  const miss = await post({
    question_id: blind.id,
    context: "study",
    confidence: 4,
    answer: WRONG,
  });
  expect(miss.ok()).toBeTruthy();

  await page.goto("/insights");
  const row = page.getByTestId(`topic-${w.topicId}`);
  await expect(row).toBeVisible();
  await row.getByText(/2 khái niệm/).click();

  const solidRow = page.getByTestId(`concept-${solid.concept_id}`);
  const blindRow = page.getByTestId(`concept-${blind.concept_id}`);
  await expect(solidRow.getByText("Mức 1 · Nhận diện")).toBeVisible();
  await expect(solidRow.getByText("Điểm mù", { exact: true })).toHaveCount(0);
  await expect(blindRow.getByText("Điểm mù", { exact: true })).toBeVisible();
  await expect(blindRow.getByText("Chưa vững mức nào")).toBeVisible();
});
