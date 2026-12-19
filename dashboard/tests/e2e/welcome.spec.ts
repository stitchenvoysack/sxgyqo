import { expect, test, type Page } from "@playwright/test";
import { installCityFixture } from "./fixtures/city";

async function hosted(page: Page, enabled: boolean) {
  await page.route("**/api/v2/mode", route => route.fulfill({ json: {
    hosted: true, mode: "hosted", api_base: "/api/v2", profiles: [],
    csrf_cookie_name: "ae_csrf", csrf_header_name: "X-AE-CSRF",
    spectator: { enabled, broadcast_path: "/api/v2/public/season", season_title: "Public example" },
  } }));
}

test("opening the tour from City keeps the local run in its original tab", async ({ page }) => {
  await installCityFixture(page);
  await page.goto("/");
  await expect(page).toHaveURL(/\/runs\/city-fixture\/world/);
  await page.locator(".city-tools-menu summary").click();
  const link = page.getByRole("link", { name: /Manyworld tour/ });
  await expect(link).toHaveAttribute("href", "/welcome.html");
  const [tour] = await Promise.all([page.waitForEvent("popup"), link.click()]);
  await expect(tour.getByRole("button", { name: "Meet the citizens" })).toBeVisible();
  await tour.close();
  await expect(page.getByRole("group", { name: "Simulation clock" })).toBeVisible();
});

test("the standalone tour needs no server data and explains all three transfer outcomes", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", request => {
    if (["fetch", "xhr"].includes(request.resourceType())) calls.push(request.url());
  });
  await page.goto("/welcome.html");
  await expect(page.getByRole("heading", { level: 1 })).toHaveAccessibleName("A city run by AI agents.");
  await expect(page.getByLabel("Tenant UUID")).toHaveCount(0);
  await page.getByRole("button", { name: "Meet the citizens" }).press("Enter");
  await expect(page.getByRole("heading", { name: "Mina, baker" })).toBeFocused();
  await page.getByRole("button", { name: "Meet Leo", exact: true }).click();
  await expect(page.getByText("Can we still lend?")).toBeVisible();
  await page.getByRole("button", { name: /Meet Ada, Reporter/ }).click();
  await expect(page.getByText("What can I verify?")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Meet the citizens" })).toBeVisible();
  await page.getByRole("link", { name: "Test a rumor" }).click();
  await expect(page).toHaveURL(/#how$/);
  const ledger = page.locator(".mw-ledger");
  await expect(ledger).toContainText("No transfer");
  await page.getByRole("button", { name: "Move $400" }).click();
  await expect(ledger).toContainText("Settled");
  await expect(ledger.locator(".mw-balance strong")).toHaveText(["$400", "$400"]);
  await page.getByRole("button", { name: "Move $800" }).click();
  await expect(ledger).toContainText("Support pending");
  await expect(ledger.locator(".mw-balance strong")).toHaveText(["$800", "$0"]);
  await page.getByRole("button", { name: "Wait", exact: true }).click();
  await expect(ledger).toContainText("No transfer");
  expect(calls).toEqual([]);
});

test("small screens retain keyboard navigation, the residents, and both lighting states", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const panoramas: string[] = [];
  page.on("response", response => {
    if (/\/harbor[^/]*\.webp$/.test(response.url()) && response.ok()) {
      panoramas.push(response.url().split("/").pop()!);
    }
  });
  await page.goto("/welcome.html");
  const toggle = page.getByRole("button", { name: "Open menu" });
  await toggle.press("Enter");
  await expect(page.getByRole("link", { name: "How it works" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await page.getByRole("button", { name: "Night" }).click();
  await expect(page.locator(".mw-scene")).toHaveCSS("background-image", /harbor-night-mobile/);
  await expect.poll(() => panoramas).toEqual(["harbor-mobile.webp", "harbor-night-mobile.webp"]);
  await page.getByRole("button", { name: /Meet Mina, Baker/ }).click();
  await expect(page.getByRole("heading", { name: "Mina, baker" })).toBeInViewport();
  await page.getByRole("button", { name: "Day", exact: true }).click();
  await expect(page.getByRole("button", { name: "Day", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Example citizen")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await page.getByRole("link", { name: "Test a rumor" }).click();
  await page.getByRole("button", { name: "Move $800" }).click();
  await expect(page.locator(".mw-outcome")).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("button", { name: "Move $400" })).toBeInViewport();
});

test("the dashboard tour shows real local captures for each example", async ({ page }) => {
  await page.goto("/welcome.html#inside");
  for (const [name, filename] of [["Follow a citizen", "district"], ["Check who heard what", "vault"], ["Compare two futures", "compare"]]) {
    await page.getByRole("button", { name: new RegExp(name) }).click();
    const capture = page.locator("#mw-capture img");
    const path = new RegExp("/intro/" + filename + "\\.webp$");
    await expect(capture).toHaveAttribute("src", path);
    await expect(page.getByRole("link", { name: /Scripted run · Day 6 View full size/ })).toHaveAttribute("href", path);
    await capture.scrollIntoViewIfNeeded();
    await expect.poll(() => capture.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1600);
  }
});

test("quickstart switches shells and copies only the scripted setup", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/welcome.html#start");
  for (const [shell, activate] of [["macOS / Linux", "source .venv/bin/activate"], ["PowerShell", ".\\.venv\\Scripts\\Activate.ps1"]]) {
    await page.getByRole("button", { name: shell }).click();
    await page.getByRole("button", { name: "Copy commands" }).click();
    await expect(page.getByRole("status")).toHaveText("Copied");
    const text = await page.evaluate(() => navigator.clipboard.readText());
    expect(text).toContain(activate);
    expect(text).toContain("--require-hashes -r requirements.lock");
    expect(text).toMatch(/python run\.py --config runs\/flagship-unsealing\.yaml --serve$/);
  }
});

test("when the browser blocks copying, the setup commands are selected for manual copy", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
  await page.goto("/welcome.html#start");
  await page.getByRole("button", { name: "Copy commands" }).click();
  await expect(page.getByRole("status")).toContainText("copy");
  expect(await page.evaluate(() => window.getSelection()?.toString())).toBe(await page.locator("pre").textContent());
});

test("hosted access retains invitation and validation without a spectator", async ({ page }) => {
  await hosted(page, false);
  await page.goto("/#broadcast");
  await expect(page.getByRole("link", { name: "Watch broadcast" })).toHaveCount(0);
  await page.getByRole("link", { name: "Sign in" }).click();
  await expect(page.getByLabel("Tenant UUID")).toBeInViewport();
  await page.getByLabel("Tenant UUID").fill("invalid");
  await page.getByLabel("Email").fill("owner@example.test");
  await page.getByLabel("Password").fill("local example only");
  await page.locator("form").getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText("tenant UUID");
  await page.getByRole("button", { name: "Use invite" }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByLabel("New password")).toHaveValue("");
  const tenant = "12345678-1234-4234-a234-123456789abc";
  await page.route("**/auth/register", route => route.fulfill({ json: { tenant_id: tenant } }));
  await page.getByLabel("One-time invite token").fill("local-demo");
  await page.getByLabel("Display name").fill("Test member");
  await page.getByLabel("New password").fill("local example only");
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByLabel("Tenant UUID")).toHaveValue(tenant);
  await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");
  await expect(page.getByText(/Registration complete/)).toBeVisible();
});

test("the broadcast is optional and keeps its public, cookie-free boundary", async ({ page, context, baseURL }) => {
  await hosted(page, true);
  await context.addCookies([{ name: "test_session", value: "test", url: baseURL! }]);
  const requests: string[] = [];
  await page.route("**/api/v2/public/season", async route => {
    requests.push((await route.request().headerValue("cookie")) ?? "");
    await route.fulfill({ status: 503, json: {} });
  });
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Watch broadcast" })).toBeVisible();
  expect(requests).toHaveLength(0);
  await page.getByRole("link", { name: "Watch broadcast" }).click();
  await expect(page.getByText("Public Read-Only Spectator", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("503");
  // StrictMode may remount the spectator. Each request must omit the session.
  expect(new Set(requests)).toEqual(new Set([""]));
  await page.getByRole("link", { name: "Operator / Agent Sign In" }).click();
  await expect(page.getByLabel("Tenant UUID")).toBeInViewport();
  await page.goBack();
  await page.getByRole("link", { name: "Back to Manyworld" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toBeInViewport();
});
