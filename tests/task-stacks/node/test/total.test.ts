import assert from "node:assert/strict";
import { test } from "node:test";
import ms from "ms";
import { total } from "../src/total.js";

test("adds the prices", () => assert.equal(total([1, 2]), 3));
test("a package from the registry works", () => assert.equal(ms("1s"), 1000));
