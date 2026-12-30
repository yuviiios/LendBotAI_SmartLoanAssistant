import process from "node:process";
import { test, expect } from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";

async function say(page, message, reply) {
  const input = page.getByPlaceholder("Type your message...");
  await input.fill(message);
  await input.press("Enter");
  await expect(page.locator(".message.bot").last()).toContainText(reply);
  if (process.env.RECORD_DEMO) await page.waitForTimeout(3500);
}

async function apply(page, {pan, amount, phone, address, expected, tenure = "24 months"}) {
  await page.goto("/?campaign=education");
  await say(page, "Hello", "education");
  await say(page, "I need " + amount + " for course fees", "Monthly EMI");
  await say(page, pan, "income");
  await say(page, "60000", "Which tenure");
  await say(page, tenure, "Application Summary");
  await say(page, "yes", "phone");
  await say(page, phone, "street address");
  await say(page, address, expected);
}

test("salary slip approval survives refresh and produces a PDF", async ({page}) => {
  await apply(page, {pan: "ABCDE1234F", amount: "300000", phone: "0000000001",
    address: "11 Demo Lane", expected: "salary slip"});
  await page.reload();
  const sample = page.getByRole("link", {name: "Download sample salary slip"});
  const downloaded = page.waitForEvent("download");
  await sample.click();
  const file = await downloaded;
  await page.locator('input[type="file"]').setInputFiles({
    name: file.suggestedFilename(), mimeType: "application/pdf", buffer: await readFile(await file.path())
  });
  const link = page.getByRole("link", {name: "Download Letter"});
  await expect(link).toBeVisible();
  await expect(page.locator("#application-progress li.complete")).toHaveCount(4);
  await expect(page.locator("#application-progress [aria-current]")).toHaveCount(0);
  const letter = await page.request.get(await link.getAttribute("href"));
  expect(letter.headers()["content-type"]).toBe("application/pdf");
  expect((await letter.body()).subarray(0, 5).toString()).toBe("%PDF-");
  if (process.env.RECORD_DEMO) {
    await writeFile(test.info().outputPath("sanction.pdf"), await letter.body());
    await page.waitForTimeout(2500);
  }
  await page.reload();
  await expect(link).toBeVisible();
  await expect(page.locator("#application-progress li.complete")).toHaveCount(4);
  await expect(page.locator("#application-progress [aria-current]")).toHaveCount(0);
});

test("instant approval", async ({page}) => {
  await apply(page, {pan: "ABCDE1234F", amount: "100000", phone: "0000000001",
    address: "11 Demo Lane", expected: "approved"});
  await expect(page.getByRole("link", {name: "Download Letter"})).toBeVisible();
  await expect(page.locator("#application-progress li.complete")).toHaveCount(4);
});

test("a first-time applicant compares, edits and completes everything in chat", async ({page}) => {
  await page.goto("/");
  await say(page, "Can I afford a loan with a 30k salary?", "How much");
  await say(page, "I need 1 lakh", "Monthly EMI");
  await say(page, "24 months", "selected 24 months");
  await expect(page.locator(".message.bot").last()).toContainText("24 months at");
  await page.getByRole("button", {name: "Start application"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("PAN");
  await say(page, "SYNTH1234X", "name");
  await say(page, "Sample Applicant", "phone");
  await expect(page.locator(".message.user").last()).toContainText("Sample Applicant");
  await expect(page.getByRole("log")).toContainText("SYNTH1234X");
  await expect(page.getByRole("button", {name: /(?:Show|Hide) PAN/})).toHaveCount(0);
  await expect(page.getByRole("log")).not.toContainText("[applicant details supplied]");
  await page.reload();
  await expect(page.getByText("What’s your 10-digit phone number?")).toBeVisible();
  await expect(page.getByRole("log")).not.toContainText("[applicant details supplied]");
  await expect(page.getByRole("log")).toContainText("Sample Applicant");
  await say(page, "phone is 0000000012, address is 12 Sample Road", "Application Summary");
  await say(page, "change tenure to 36 months", "36 months");
  await say(page, "yes", "application is approved");
  await page.reload();
  await expect(page.getByRole("link", {name: "Download Letter"})).toBeVisible();
  await expect(page.locator("#application-progress li.complete")).toHaveCount(4);
});

test("low score rejection", async ({page}) => {
  await apply(page, {pan: "LOWSC0000X", amount: "100000", phone: "0000000003",
    address: "7 Model Street", expected: "below 700"});
  await expect(page.getByRole("link", {name: "Download Letter"})).toHaveCount(0);
  await expect(page.locator(".handoff")).toContainText("Underwriting");
  await page.locator(".agent-trace summary").click();
  await expect(page.locator(".agent-trace")).toContainText("Credit score below 700");
  await expect(page.locator(".agent-trace")).not.toContainText("Sanction letter generated");
});

test("changing tenure survives refresh and updates the progress panel", async ({ page }) => {
  await page.goto("/");
  await say(page, "Need 2 lakh", "Monthly EMI");
  await say(page, "ABCDE1234F", "income");
  await say(page, "23k", "Which tenure");
  await say(page, "1.2 years", "14.4 months");
  await say(page, "12 months", "Application Summary");
  const before = await page.getByRole("region", { name: "Application review" }).getByText("Monthly EMI", { exact: true }).locator("+ dd").innerText();
  await say(page, "No", "change");
  await say(page, "Tenure", "12 months");
  await page.reload();
  await say(page, "24", "Application Summary");
  const emi = page.getByRole("region", { name: "Application review" }).getByText("Monthly EMI", { exact: true }).locator("+ dd");
  await expect(emi).not.toHaveText(before);
  const revised = await emi.innerText();
  await page.reload();
  await expect(emi).toHaveText(revised);
  await expect(page.getByRole("log")).toContainText("ABCDE1234F");
  await expect(page.getByRole("button", { name: "Confirm application" })).toBeVisible();
});

test("lost ownership blocks the stale chat and New Chat can greet and resume", async ({ page, context }) => {
  await page.goto("/");
  await say(page, "Hello", "borrow");
  await context.clearCookies();
  await page.reload();
  await expect(page.getByRole("alert")).toContainText("Select New Chat");
  await expect(page.getByPlaceholder("Type your message...")).toBeDisabled();
  await page.getByRole("button", { name: "New Chat" }).click();
  await say(page, "Hello", "borrow");
  await say(page, "Need 2 lakh", "Monthly EMI");
  await page.reload();
  await expect(page.getByRole("log")).toContainText("Need 2 lakh");
});

test("an over-limit request returns to sales and reaches a verified PDF", async ({ page }) => {
  await page.goto("/");
  await say(page, "I want loan of 12 L", "Monthly EMI");
  
  await say(page, "36 months", "Shall I check");
  await say(page, "apply", "income");
  await say(page, "1.3 L", "PAN");
  await say(page, "ABCDE1234F", "Application Summary");
  await say(page, "confirm application", "Pune");
  await say(page, "yes", "4,00,000");
  await say(page, "okay", "Take your time");
  await say(page, "how to make it approved?", "verified salary");
  await page.reload();
  await page.getByRole("button", {name: "Review revised terms"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("Application Summary");
  await say(page, "yes", "salary slip");
  const slip = await page.request.get(await page.getByRole("link", {name: "Download sample salary slip"}).getAttribute("href"));
  await page.locator('input[type="file"]').setInputFiles({name:"payroll.pdf", mimeType:"application/pdf", buffer:await slip.body()});
  const link = page.getByRole("link", {name:"Download Letter"});
  await expect(link).toBeVisible();
  await expect(page.locator("#application-progress li.complete")).toHaveCount(4);
  await expect(page.locator("#application-progress [aria-current]")).toHaveCount(0);
  const pdf = await page.request.get(await link.getAttribute("href"));
  expect((await pdf.body()).subarray(0,5).toString()).toBe("%PDF-");
  await page.locator("summary").filter({hasText:"Agent trace"}).click();
  await expect(page.getByText("Verification matched the salary slip")).toBeVisible();
  const trace = page.locator(".agent-trace");
  await expect(trace).toContainText("Master Agent closed the application");
  await expect(trace).toContainText("Sales proposed revised terms");
  await expect(trace).toContainText("Mock credit bureau and offer mart checked");
  await expect(trace.getByLabel("Underwriting calculation")).toHaveCount(3);
  await expect(trace).toContainText("Half of verified salary is ₹30,000");
  await page.reload();
  await trace.locator("summary").click();
  await expect(trace.getByLabel("Underwriting calculation")).toHaveCount(3);
  await expect(trace).toContainText("Sanction letter generated");
  if (process.env.RECORD_DEMO) {
    await page.waitForTimeout(3000);
    const download = page.waitForEvent("download");
    await link.click();
    expect((await download).suggestedFilename()).toMatch(/\.pdf$/);
    await page.waitForTimeout(2500);
  }
});


test("marriage request keeps history and waits for income", async ({page}) => {
  await page.goto("/");
  await say(page, "Hey", "borrow");
  await say(page, "I need 1750000 loan for marriage", "Monthly EMI");
  await expect(page.locator('[aria-label="Repayment estimate"]').first()).toBeVisible();
  await say(page, "18 months", "selected 18 months");
  await say(page, "yes", "monthly income");
  await expect(page.locator(".message.user")).toHaveCount(4);
  await say(page, "150000", "PAN");
  await page.reload();
  await expect(page.locator(".message.user")).toHaveCount(5);
  await expect(page.getByRole("log")).not.toContainText("couldn’t process");
});

test("repayment guidance uses the customer's budget without selecting a term", async ({page}) => {
  await page.goto("/");
  await say(page, "I need 185500", "Monthly EMI");
  await page.getByRole("button", {name: "Help me decide"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("comfortable paying");
  await say(page, "7000", "shortest available within your EMI budget");
  await expect(page.getByRole("button", {name: "Start application"})).toHaveCount(0);
  await expect(page.getByRole("button", {name: "32 months", exact: true})).toBeVisible();
});

test("comparison cards stay with the quoted reply after a refresh", async ({page}) => {
  await page.goto("/");
  await say(page, "I need 1 lakh", "Monthly EMI");
  await say(page, "24 months", "selected 24 months");
  await say(page, "Compare 36 or 48 months", "Which terms");
  const cards = page.locator(".message.bot").last().getByLabel("Repayment estimate");
  await expect(cards).toHaveCount(2);
  await page.reload();
  await expect(cards.nth(0)).toContainText("36 months");
  await expect(cards.nth(1)).toContainText("48 months");
  await expect(page.getByRole("complementary", {name: "Application overview"})).toContainText("24 months");
});

test("a stale tab restores the latest chat and keeps the unsent message", async ({page, context}) => {
  await page.goto("/");
  await say(page, "I need 1 lakh", "Monthly EMI");
  await say(page, "24 months", "selected 24 months");
  const session = await page.evaluate(() => sessionStorage.getItem("lendbot-session"));
  const staleTab = await context.newPage();
  await staleTab.addInitScript(id => sessionStorage.setItem("lendbot-session", id), session);
  await staleTab.goto("/");
  await expect(staleTab.getByPlaceholder("Type your message...")).toBeEnabled();

  await say(page, "36 months", "selected 36 months");
  const unsent = "What is the interest rate?";
  await say(staleTab, unsent, "This chat changed in another tab");
  await expect(staleTab.getByRole("log")).toContainText("selected 36 months");
  await expect(staleTab.getByPlaceholder("Type your message...")).toHaveValue(unsent);
  await expect(staleTab.getByRole("complementary", {name: "Application overview"})).toContainText("36 months");
  await staleTab.getByPlaceholder("Type your message...").press("Enter");
  await expect(staleTab.locator(".message.bot").last()).toContainText("annual interest rate");
});


test("a rejected payslip restores the revised offer and keeps one outcome in history", async ({ page }) => {
  await apply(page, {pan: "ABCDE1234F", amount: "300000", phone: "0000000001",
    address: "11 Demo Lane", expected: "salary slip", tenure: "6 months"});
  const sample = await page.getByRole("link", {name: "Download sample salary slip"}).getAttribute("href");
  const slip = await page.request.get(sample);
  await page.locator('input[type="file"]').setInputFiles({
    name: "payroll.pdf", mimeType: "application/pdf", buffer: await slip.body()
  });
  const outcome = page.locator(".message.bot").filter({hasText: "The EMI exceeds half of your verified monthly salary"});
  await expect(outcome).toHaveCount(1);
  await expect(page.getByRole("button", {name: "Review revised terms"})).toBeVisible();
  await page.reload();
  await expect(page.locator("#application-progress")).toContainText("Review outcome");
  await expect(page.getByRole("link", {name: "Download sample salary slip"})).toHaveCount(0);
  await say(page, "Why?", "within your existing offer");
  await page.reload();
  await expect(outcome).toHaveCount(1);
});

test("New Chat clears the previous unsent draft", async ({page}) => {
  await page.goto("/");
  await say(page, "Hello", "How much");
  const input = page.getByPlaceholder("Type your message...");
  await input.fill("An unfinished draft");
  await page.getByRole("button", {name: "New Chat"}).click();
  await expect(input).toHaveValue("");
  await expect(input).toBeEnabled();
});


test("an interrupted chat request preserves the draft and can be retried", async ({page}) => {
  await page.goto("/");
  await say(page, "Hello", "How much");
  await page.route("**/api/chat", route => route.abort("timedout"), {times: 1});
  const input = page.getByPlaceholder("Type your message...");
  await input.fill("I need 100000");
  await input.press("Enter");
  await expect(page.locator(".message.bot").last()).toContainText("Please try again");
  await expect(input).toHaveValue("I need 100000");
  await input.press("Enter");
  await expect(page.locator(".message.bot").last()).toContainText("Monthly EMI");
});

test("budget planning survives refresh and fee interruptions without duplicating quotes", async ({page}) => {
  await page.goto("/");
  await say(page, "I need 3 lakh for education", "Monthly EMI");
  await say(page, "Help me decide", "comfortable paying");
  await expect(page.locator(".message.bot").last().getByLabel("Repayment estimate")).toHaveCount(0);
  await say(page, "What are the fees?", "processing fee");
  await expect(page.locator(".message.bot").last().getByLabel("Repayment estimate")).toHaveCount(0);
  await page.reload();
  const affordability = page.getByRole("form", {name: "Affordability input"});
  await expect(affordability).toBeVisible();
  await affordability.getByLabel("Comfortable monthly EMI").fill("12000");
  await affordability.getByRole("button", {name: "Find repayment options"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("shortest available within your EMI budget");
  const options = page.locator(".message.bot").last().getByLabel("Repayment estimate");
  await expect(options.first()).toContainText("30 months");
  await expect(page.getByRole("button", {name: "30 months", exact: true})).toHaveCount(1);
  await options.first().getByRole("button", {name: "30 months", exact: true}).click();
  await expect(page.getByRole("complementary", {name: "Application overview"})).toContainText("30 months");
  await expect(page.locator(".message.bot").last().getByLabel("Repayment estimate")).toHaveCount(0);
  await expect(page.getByRole("button", {name: "30 months", exact: true})).toHaveCount(0);
  await say(page, "What about 36 months?", "36 months");
  await expect(page.getByRole("complementary", {name: "Application overview"})).toContainText("30 months");
});

test("repayment controls adapt to custom tenure and application progression", async ({page}) => {
  await page.goto("/");
  await say(page, "I need 18 lakh", "Monthly EMI");
  const estimates = page.locator(".message.bot").last().getByLabel("Repayment estimate");
  await expect(estimates).toHaveCount(3);
  await expect(page.getByRole("button", {name: "60 months", exact: true})).toHaveCount(1);
  await expect(page.getByRole("region", {name: "Repayment estimate"}).last().getByRole("button")).toBeVisible();
  await page.getByRole("button", {name: "Enter custom tenure"}).click();
  const custom = page.getByRole("form", {name: "Custom repayment tenure"});
  await custom.getByLabel("Preferred tenure in months").fill("42");
  await custom.getByRole("button", {name: "Use tenure"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("selected 42 months");
  await expect(page.locator(".message.bot").last().getByLabel("Repayment estimate")).toHaveCount(1);
  await expect(page.getByRole("button", {name: "60 months", exact: true})).toHaveCount(0);
  await page.getByRole("button", {name: "Start application"}).click();
  await expect(page.locator(".message.bot").last()).toContainText("income");
  await expect(page.getByRole("button", {name: "Enter custom tenure"})).toHaveCount(0);
  await expect(page.getByRole("button", {name: "42 months", exact: true})).toHaveCount(0);
});

test("cold startup retries the same chat through a timeout and a loading page", async ({page}) => {
  const sessions = [];
  await page.route("**/api/chat/*", route => {
    sessions.push(route.request().url());
    if (sessions.length === 1) return route.abort("timedout");
    if (sessions.length === 2) return route.fulfill({contentType: "text/html", body: "Starting up"});
    return route.continue();
  });
  await page.goto("/?utm_medium=email&utm_campaign=education");
  await expect(page.getByRole("status")).toContainText("Reconnecting automatically");
  await expect(page.getByRole("textbox", {name: "Your message"})).toBeEnabled({timeout: 12000});
  expect(sessions).toHaveLength(3);
  expect(new Set(sessions).size).toBe(1);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByRole("heading", {name: "Planning for course fees?"})).toBeVisible();
  await say(page, "Hello", "education");
  await page.reload();
  await page.locator(".agent-trace summary").click();
  await expect(page.locator(".agent-trace")).toContainText("Marketing email · education");
});

test("manual reconnect restores the saved conversation when startup retries run out", async ({page}) => {
  await page.goto("/");
  await say(page, "Need 2 lakh", "Monthly EMI");
  await page.route("**/api/chat/*", route => route.fulfill({status: 503}));
  await page.reload();
  await expect(page.getByRole("alert")).toContainText("Try reconnecting", {timeout: 12000});
  await page.unroute("**/api/chat/*");
  await page.getByRole("button", {name: "Reconnect"}).click();
  await expect(page.getByRole("log")).toContainText("Need 2 lakh");
  await expect(page.getByRole("textbox", {name: "Your message"})).toBeEnabled();
});

test("rate and budget answers show a single set of affordable quotes", async ({page}) => {
  await page.goto("/?campaign=education&source=ad");
  await page.getByRole("button", {name: "Check interest rates"}).click();
  const reply = page.locator(".message.bot").last();
  await expect(reply).toHaveText("Lending assistantThe annual interest rate is 14% p.a.");
  await say(page, "I need 1 lakh for education. Can I keep the EMI under 5000?", "shortest available");
  await expect(reply.getByLabel("Repayment estimate")).toHaveCount(3);
  await expect(reply.getByRole("button", {name: "23 months"})).toContainText("4,982.38");
  await expect(reply.locator("div").first()).toContainText("processing fee");
  expect((await reply.innerText()).match(/processing fee/g)).toHaveLength(1);
  await expect(page.locator(".handoff")).toContainText("Master Agent");
  await page.locator(".agent-trace summary").click();
  await expect(page.locator(".agent-trace")).toContainText("Digital ad · education");
});

test("recovers a committed reply when the POST response is lost", async ({page}) => {
  await page.goto("/");
  await page.route("**/api/chat", async route => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    await route.abort();
  });
  await say(page, "I need 1 lakh for education", "Monthly EMI");
  await expect(page.getByRole("textbox", {name: "Your message"})).toHaveValue("");
  await expect(page.locator(".message.user")).toHaveCount(1);
});

test("a lower budget blocks the old EMI after refresh until the customer chooses", async ({page}) => {
  await page.goto("/");
  await say(page, "I need 1 lakh for education", "Monthly EMI");
  await say(page, "24 months", "4,801.29");
  await say(page, "Can I keep the EMI under 3000?", "exceeds");
  await page.reload();
  await expect(page.getByRole("button", {name: "Start application"})).toHaveCount(0);
  await expect(page.getByRole("button", {name: "Keep this EMI above budget"})).toBeVisible();
  await say(page, "apply", "exceeds");
  await page.getByRole("button", {name: "43 months", exact: true}).click();
  await expect(page.locator(".message.bot").last()).toContainText("selected 43 months");
  await say(page, "What is the interest rate?", "14% p.a.");
  await say(page, "yes", "income");
  await say(page, "Monthly income 60000 and PAN ABCDE1234F", "Application Summary");
  const review = page.getByRole("region", {name: "Application review"});
  await expect(review).toContainText("₹3,000");
  await expect(review).toContainText("43 months");
  await expect(review).not.toContainText("4,801.29");
});
