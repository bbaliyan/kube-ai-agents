import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";
import pg from "pg";
import { chromium } from "playwright-core";

test("the database keeps a row", async () => {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await client.connect();
  try {
    await client.query("CREATE TABLE cart (price int)");
    await client.query("INSERT INTO cart VALUES (1), (2)");
    assert.deepEqual((await client.query("SELECT sum(price)::int AS total FROM cart")).rows, [{ total: 3 }]);
  } finally {
    await client.end();
  }
});

test("the browser runs the script of a page", async () => {
  const server = createServer((_, response) => {
    response.setHeader("Content-Type", "text/html");
    response.end("<p></p><script>document.querySelector('p').textContent = 1 + 2</script>");
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN!, args: ["--no-sandbox"] });
  try {
    const page = await browser.newPage();
    await page.goto(`http://127.0.0.1:${(server.address() as AddressInfo).port}`);
    assert.equal(await page.textContent("p"), "3");
  } finally {
    await browser.close();
    server.close();
  }
});
