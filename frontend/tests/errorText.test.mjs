import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { unwrap, testI18n } = await load("lib/api-client.ts", true);
await testI18n.changeLanguage("zh");

const said = (status, detail) => unwrap(Promise.resolve({ error: { detail }, response: { ok: false, status } }))
  .then(() => assert.fail("it failed"), (error) => error.message);

test("a refused value is told in the reader's language, once", async () => {
  const over = { type: "greater_than", msg: "Input should be greater than 0", ctx: { gt: 0 } };
  assert.equal(await said(422, [over, over]), "要大于 0");
  assert.equal(await said(422, [{ type: "less_than_equal", msg: "…", ctx: { le: "100" } }]), "不能大于 100");
  assert.equal(await said(422, [{ type: "decimal_parsing", msg: "Input should be a valid decimal" }]), "请填数字");
  assert.equal(await said(422, [{ type: "string_too_long", msg: "String should have…", ctx: { max_length: 3 } }]), "输入无效");
  assert.equal(await said(422, [{ type: "value_error", msg: { code: "ui.error.invalid_input" } }]), "输入无效");
});

test("a refusal without words here keeps the server's English for an English reader", async () => {
  await testI18n.changeLanguage("en");
  const long = { type: "string_too_long", msg: "String should have at most 3 characters", ctx: { max_length: 3 } };
  assert.equal(await said(422, [long]), long.msg);
  await testI18n.changeLanguage("zh");
  assert.equal(await said(422, [long]), "输入无效");
});

test("a server that is away is not the reader's input", async () => {
  assert.match(await said(502, undefined), /服务暂时没有回应（502）/);
  assert.match(await said(404, undefined), /检查输入/);
});
