import type { Page } from "@playwright/test";
import { expect, samplePdf, signInAsAdmin, test } from "./fixtures";

const SENTENCE = "Compound interest is interest on interest.";

/** Close a review modal that Sources auto-opens for a previously finished job. */
async function dismissAutoReview(page: Page): Promise<void> {
  const review = page.getByRole("dialog", { name: /Duyệt job #\d+/ });
  try {
    await review.waitFor({ state: "visible", timeout: 4000 });
  } catch {
    return;
  }
  await review.getByRole("button", { name: "Đóng" }).first().click();
  await expect(review).toBeHidden();
}

test("admin creates a text source, starts a job and sees its status", async ({ page, seed }) => {
  await signInAsAdmin(page);
  await page.goto("/admin/sources");
  await dismissAutoReview(page);
  await expect(page.getByRole("heading", { name: "Nguồn & sinh" })).toBeVisible();

  await page.getByRole("button", { name: "Tạo nguồn" }).click();
  const drawer = page.getByRole("dialog", { name: "Tạo nguồn nội dung" });
  await drawer.getByLabel("Văn bản nguồn").fill(`${SENTENCE} Lãi kép là lãi tính trên lãi.`);
  await drawer.getByRole("button", { name: "Tạo nguồn" }).click();

  await expect(page.getByRole("heading", { name: /Sinh từ nguồn #\d+/ })).toBeVisible();
  const form = page.locator("section").filter({ has: page.getByRole("heading", { name: /Sinh từ nguồn/ }) });
  await form.getByLabel("Chủ đề").selectOption(String(seed.topicId));
  await form.getByRole("button", { name: "Tạo job" }).click();

  // Whether the job succeeds depends on the LLM gateway, which this smoke test does not
  // require. It only proves the job was accepted and its status is shown; the 2 s polling
  // rule is covered by the Vitest cases for jobs.ts.
  await expect(page.getByTestId("job-status").first()).toHaveText(
    /^(Đang chờ|Đang chạy|Xong|Lỗi)/,
    { timeout: 15_000 },
  );
});

test("admin uploads a PDF as multipart field `file` and sees the extracted preview", async ({
  page,
}) => {
  await signInAsAdmin(page);
  await page.goto("/admin/sources");
  await dismissAutoReview(page);

  await page.getByRole("button", { name: "Tạo nguồn" }).click();
  const drawer = page.getByRole("dialog", { name: "Tạo nguồn nội dung" });
  await drawer.getByRole("tab", { name: "Tải PDF" }).click();
  await drawer.getByLabel("Tệp PDF").setInputFiles({
    name: "bai-hoc.pdf",
    mimeType: "application/pdf",
    buffer: samplePdf(SENTENCE),
  });
  await drawer.getByRole("button", { name: "Tạo nguồn" }).click();

  // The preview comes from the server's text extraction, so it proves the upload worked
  // end to end (any field name other than `file` is a 422).
  await expect(page.getByRole("heading", { name: /Sinh từ nguồn #\d+/ })).toBeVisible();
  await expect(page.getByText(SENTENCE).first()).toBeVisible();
});

test("job form fills the full set preset and enforces the group rules", async ({ page }) => {
  await signInAsAdmin(page);
  await page.goto("/admin/sources");
  await dismissAutoReview(page);
  await page.getByRole("button", { name: "Tạo nguồn" }).click();
  const drawer = page.getByRole("dialog", { name: "Tạo nguồn nội dung" });
  await drawer.getByLabel("Văn bản nguồn").fill(`${SENTENCE} Lãi kép là lãi tính trên lãi.`);
  await drawer.getByRole("button", { name: "Tạo nguồn" }).click();

  const form = page.locator("section").filter({ has: page.getByRole("heading", { name: /Sinh từ nguồn/ }) });
  await form.getByRole("button", { name: "Bộ đầy đủ" }).click();
  await expect(form.getByLabel("Số câu dòng 4", { exact: true })).toHaveValue("2");
  await expect(form.getByText("Tổng 15 câu")).toBeVisible();

  await form.getByLabel("Số câu dòng 1", { exact: true }).fill("51");
  await expect(form.getByRole("button", { name: "Tạo job" })).toBeDisabled();
  await expect(form.getByRole("alert").first()).toContainText("1..50");
});

test("Paste & Generate remembers the topic it was last used with", async ({ page, seed }) => {
  await signInAsAdmin(page);
  await page.goto("/admin/sources");
  await dismissAutoReview(page);
  const box = page.getByRole("region", { name: "Paste & Generate" });
  await box.getByLabel("Văn bản dán", { exact: true }).fill(`E2E-${Date.now().toString(36)} ${SENTENCE}`);
  await box.getByLabel("Chủ đề của văn bản dán").selectOption(String(seed.topicId));
  await box.getByRole("button", { name: "Dán & sinh" }).click();

  // The topic is remembered only once the source and job requests succeed.
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem("quizz.admin.lastTopic")), { timeout: 15_000 })
    .toBe(String(seed.topicId));
  await page.reload();
  await expect(
    page.getByRole("region", { name: "Paste & Generate" }).getByLabel("Chủ đề của văn bản dán"),
  ).toHaveValue(String(seed.topicId));
});

test("Paste & Generate makes a full set and commits it grouped by concept", async ({ page, seed, admin }) => {
  test.skip(
    !process.env.E2E_FAKE_LLM,
    "needs the API started against `make fake-llm` (QUIZZ_LLM_BASE_URL=http://127.0.0.1:9101/v1) and E2E_FAKE_LLM=1",
  );
  await page.setViewportSize({ width: 1280, height: 900 });
  const tag = `E2E-${Date.now().toString(36)}`;
  await signInAsAdmin(page);
  await page.goto("/admin/sources");
  await dismissAutoReview(page);

  const box = page.getByRole("region", { name: "Paste & Generate" });
  await box.getByLabel("Văn bản dán", { exact: true }).fill(`${tag} Lãi kép là lãi tính trên cả gốc lẫn lãi đã cộng dồn.`);
  await box.getByLabel("Chủ đề của văn bản dán").selectOption(String(seed.topicId));
  await box.getByRole("button", { name: "Dán & sinh" }).click();

  // The job succeeds, so the review opens by itself: 15 questions in two concepts.
  const review = page.getByRole("dialog", { name: /Duyệt job #\d+/ });
  await expect(review).toBeVisible({ timeout: 30_000 });
  await expect(review.getByRole("region", { name: `Concept Lãi kép ${tag}` })).toBeVisible();
  await expect(review.getByRole("region", { name: `Concept Lạm phát ${tag}` })).toBeVisible();
  await expect(review.getByRole("button", { name: "Lưu 15 câu" })).toBeEnabled();

  // Bulk exclude, then include again; the saved count follows.
  await review.getByRole("button", { name: "Bỏ chọn tất cả" }).click();
  await expect(review.getByRole("button", { name: "Lưu 0 câu" })).toBeDisabled();
  await review.getByRole("button", { name: "Chọn tất cả", exact: true }).click();
  await expect(review.getByRole("button", { name: "Lưu 15 câu" })).toBeEnabled();

  // Rename the first concept before saving.
  await review.getByLabel("Tên concept").fill(`Lãi kép nâng cao ${tag}`);
  await review.getByRole("button", { name: "Lưu 15 câu" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Đã lưu 15 câu, 2 concept mới" })).toBeVisible();

  const response = await admin.get(`/api/admin/concepts?topic_id=${seed.topicId}`);
  expect(response.ok()).toBeTruthy();
  const titles = ((await response.json()) as { title: string }[]).map((concept) => concept.title);
  expect(titles).toEqual(expect.arrayContaining([`Lãi kép nâng cao ${tag}`, `Lạm phát ${tag}`]));
});
