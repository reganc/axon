import { expect, test } from "@playwright/test";

const PIN = "246810";

// Works against a fresh database (sets the household up) and a used one.
test("sign in with a PIN and talk to Jarvis by typing", async ({ page }) => {
  // A leftover sign-in from an older server must not get in the way.
  await page.addInitScript(() => {
    if (!localStorage.getItem("axon.token")) localStorage.setItem("axon.token", "stale");
    // As Chrome 159 does; an effect that returned it crashed the page.
    const scroll = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (arg) {
      scroll.call(this, arg);
      return Promise.resolve() as unknown as void;
    };
  });
  await page.goto("/login");
  const setup = page.getByText("Set up your household");
  const existing = page.getByRole("button", { name: "E2E Adult", exact: true });
  await expect(setup.or(existing)).toBeVisible();
  if (await setup.isVisible()) {
    await page.getByLabel("Name").fill("E2E Adult");
    await page.getByLabel(/^PIN/).fill(PIN);
    await page.getByRole("button", { name: "Create profile" }).click();
  } else {
    await existing.click();
    await page.getByLabel(/^PIN/).fill("000000");
    await page.getByRole("button", { name: "Unlock" }).click();
    await expect(page.getByText("wrong PIN")).toBeVisible();
    await page.getByLabel(/^PIN/).fill(PIN);
    await page.getByRole("button", { name: "Unlock" }).click();
  }
  await expect(page.getByRole("button", { name: "Tap to talk" })).toBeEnabled();

  await page.getByLabel("Message to Jarvis").fill("hello there");
  await page.getByRole("button", { name: "Send" }).click();
  const log = page.getByRole("log");
  await expect(log.getByText("hello there")).toBeVisible();
  // No model runs in CI, so the honest answer is that he can't reach one.
  await expect(log.locator("p").nth(1)).not.toBeEmpty({ timeout: 20_000 });
  await page.getByLabel("Message to Jarvis").fill("and again");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(log.getByText("and again")).toBeVisible();
  await expect(log.locator("p").nth(3)).not.toBeEmpty({ timeout: 20_000 });
});

test("the assistant needs a profile, not just a token", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
});

test("the sign-in page offers browsers nothing to autofill", async ({ page }) => {
  await page.goto("/login");
  const existing = page.getByRole("button", { name: "E2E Adult", exact: true });
  await expect(page.getByText("Set up your household").or(existing)).toBeVisible();
  if (await existing.isVisible()) await existing.click();
  const pin = page.getByLabel(/^PIN/);
  await pin.fill("12ab34");
  await expect(pin).toHaveValue("1234");
  await expect(pin).toHaveCSS("-webkit-text-security", "disc"); // still hidden
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await expect(page.locator('form input:not([autocomplete="one-time-code"])')).toHaveCount(0);
});

test("a phone can install Jarvis and is told if reminders can't reach it", async ({ page, request }) => {
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  expect(manifest.display).toBe("standalone");
  for (const icon of manifest.icons) {
    const png = await request.get(icon.src);
    expect(png.headers()["content-type"]).toBe("image/png");
  }
  await page.goto("/login");
  await page.getByRole("button", { name: "E2E Adult", exact: true }).click();
  await page.getByLabel(/^PIN/).fill(PIN);
  await page.getByRole("button", { name: "Unlock" }).click();
  await page.getByRole("link", { name: "People" }).click();
  const toggle = page.getByLabel(/Send my reminders to Telegram/);
  await expect(toggle).toBeEnabled();
  await toggle.click(); // no llm-app in tests, so it can't be delivered
  await expect(page.getByText(/stay off/)).toBeVisible();
  await expect(toggle).not.toBeChecked();
});
