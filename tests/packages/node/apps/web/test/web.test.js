import express from "express"; import { expect, test } from "vitest"; import { Name } from "@shop/core"; import { cls } from "@shop/ui";
test("an express server on loopback, with two workspaces", async () => {
  const app = express(); app.get("/", (_, res) => res.send(cls("a", Name.parse("b"))));
  const server = app.listen(0, "127.0.0.1"); await new Promise((r) => server.once("listening", r));
  const body = await (await fetch(`http://127.0.0.1:${server.address().port}/`)).text();
  server.close(); expect(body).toBe("a b");
});
