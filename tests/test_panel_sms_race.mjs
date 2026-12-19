// 前端短信登录竞态回归：A 取消后 B 用同一手机号发码，A 的迟到响应不能覆盖 B 的会话。
// 运行：node --test tests/test_panel_sms_race.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const panelSource = readFileSync(
  join(here, "..", "packages", "signflow", "src", "signflow", "ui", "panel.js"),
  "utf8",
);
const instrumentedPanelSource = panelSource.replace(
  "      onMounted(async () => {",
  `      globalThis.__SIGNFLOW_TEST_HOOK__({
        state: {
          accounts,
          managedUid,
          managedDraft,
          manageLogin,
          smsPhone,
          smsCode,
          smsSession,
          smsSessionUid,
          smsSessionPhone,
          smsSending,
          smsSubmitting,
          smsNotice,
          loginError,
        },
        openCredentialLogin,
        sendSmsLoginCode,
        submitSmsLogin,
        resetCredentialLogin,
        updateSmsPhone,
        removeAccount,
        startQrLogin,
        qrStatus,
      });

      onMounted(async () => {`,
);
assert.notEqual(instrumentedPanelSource, panelSource, "panel.js 的测试注入点已变化");

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

function createHarness() {
  let captured = null;
  let unmounted = null;
  globalThis.__SIGNFLOW_TEST_HOOK__ = value => { captured = value; };
  globalThis.__AUTO_MAS_HOST__ = {
    vue: {
      computed: getter => ({ get value() { return getter(); } }),
      defineComponent: options => options,
      h: () => null,
      nextTick: callback => Promise.resolve().then(callback),
      onMounted: () => {},
      onUnmounted: callback => { unmounted = callback; },
      ref: value => ({ value }),
      watch: () => {},
    },
  };
  vm.runInThisContext(instrumentedPanelSource, { filename: "panel.js" });
  const component = globalThis.__AUTO_MAS_PLUGIN_MODULE__;
  assert.ok(component && typeof component.setup === "function");

  const requests = [];
  const openRequests = new Map();
  const notifications = [];
  const panel = {
    surface: "tools",
    locked: { value: false },
    busy: { value: false },
    t: key => key,
    notify: (level, message) => notifications.push({ level, message }),
    confirm: async () => ({ confirmed: false }),
    request: async (method, path, body) => {
      requests.push({ method, path, body });
      if (path === "/token/login/open") {
        const pending = deferred();
        openRequests.set(body.accountUid, pending);
        return pending.promise;
      }
      if (path === "/token/login/send") {
        return { ok: true, data: { sent: true, message: "sent" } };
      }
      if (path === "/token/qr/create") {
        return { ok: true, data: { ticket: "ticket-1", device: "device-1", qr_url: "qr://1" } };
      }
      if (path === "/token/login/submit") {
        return { ok: true, data: { message: "saved", uid: body.accountUid, field: "KuroToken" } };
      }
      if (path === "/accounts") return { ok: true, data: { accounts: [] } };
      if (path === "/metadata") return { ok: true, data: {} };
      if (path === "/sign/result") return { ok: true, data: {} };
      return { ok: true, data: {} };
    },
  };
  component.setup({ panel });
  assert.ok(captured, "panel test hook was not called");

  captured.state.accounts.value = [
    { uid: "a", name: "A", enabled: true, configured: [] },
    { uid: "b", name: "B", enabled: true, configured: [] },
  ];
  captured.state.managedDraft.value = { name: "A", tokens: {}, deviceId: "", deviceFp: "" };
  return { hook: captured, requests, openRequests, notifications, panel, unmounted };
}

function openSmsAs(harness, uid) {
  harness.hook.state.managedUid.value = uid;
  harness.hook.state.managedDraft.value = {
    name: uid.toUpperCase(),
    tokens: {},
    deviceId: "",
    deviceFp: "",
  };
  harness.hook.openCredentialLogin("KuroToken");
  harness.hook.updateSmsPhone("13800138000");
}

test("A 取消后 B 用同号发码，A 的迟到响应先回来也不能改写 B 的会话", async () => {
  const harness = createHarness();

  openSmsAs(harness, "a");
  const sendA = harness.hook.sendSmsLoginCode();
  harness.hook.resetCredentialLogin();

  openSmsAs(harness, "b");
  const sendB = harness.hook.sendSmsLoginCode();

  harness.openRequests.get("b").resolve({ ok: true, data: { sessionId: "session-b" } });
  await sendB;
  assert.equal(harness.hook.state.smsSession.value, "session-b");
  assert.equal(harness.hook.state.smsSessionUid.value, "b");

  harness.openRequests.get("a").resolve({ ok: true, data: { sessionId: "session-a" } });
  await sendA;
  assert.equal(harness.hook.state.smsSession.value, "session-b");
  assert.equal(harness.hook.state.smsSessionUid.value, "b");
  assert.equal(harness.hook.state.smsSessionPhone.value, "13800138000");

  harness.hook.state.smsCode.value = "123456";
  await harness.hook.submitSmsLogin();
  const submitted = harness.requests.find(item => item.path === "/token/login/submit");
  assert.equal(submitted.body.sessionId, "session-b");
  assert.equal(submitted.body.accountUid, "b");
});

test("A 的迟到响应先回来时保持 B 的发送中状态，且不写入 A 的会话", async () => {
  const harness = createHarness();

  openSmsAs(harness, "a");
  const sendA = harness.hook.sendSmsLoginCode();
  harness.hook.resetCredentialLogin();

  openSmsAs(harness, "b");
  const sendB = harness.hook.sendSmsLoginCode();
  assert.equal(harness.hook.state.smsSending.value, true);

  harness.openRequests.get("a").resolve({ ok: true, data: { sessionId: "session-a" } });
  await sendA;
  assert.equal(harness.hook.state.smsSession.value, "");
  assert.equal(harness.hook.state.smsSessionUid.value, "");
  assert.equal(harness.hook.state.smsSending.value, true);

  harness.openRequests.get("b").resolve({ ok: true, data: { sessionId: "session-b" } });
  await sendB;
  assert.equal(harness.hook.state.smsSession.value, "session-b");
  assert.equal(harness.hook.state.smsSending.value, false);
});

test("表单里的会话不属于当前账号时，前端拒绝提交", async () => {
  const harness = createHarness();
  openSmsAs(harness, "b");
  harness.hook.state.smsSession.value = "session-a";
  harness.hook.state.smsSessionUid.value = "a";
  harness.hook.state.smsSessionPhone.value = "13800138000";
  harness.hook.state.smsCode.value = "123456";

  await harness.hook.submitSmsLogin();
  assert.equal(harness.hook.state.loginError.value, "验证码会话已失效，请重新发送");
  assert.equal(harness.requests.some(item => item.path === "/token/login/submit"), false);
});

test("取消删除时保留抽屉里的未保存修改", async () => {
  const harness = createHarness();
  openSmsAs(harness, "a");
  harness.hook.state.managedDraft.value = {
    ...harness.hook.state.managedDraft.value,
    name: "改名但未保存",
  };

  await harness.hook.removeAccount({ uid: "a" });

  assert.equal(harness.hook.state.managedUid.value, "a");
  assert.equal(harness.hook.state.managedDraft.value.name, "改名但未保存");
  assert.equal(harness.requests.some(item => item.method === "DELETE"), false);
});

test("卸载面板时清掉扫码计时器并作废旧轮次", async () => {
  const harness = createHarness();
  const originalSetTimeout = globalThis.setTimeout;
  const originalClearTimeout = globalThis.clearTimeout;
  const timers = new Map();
  let nextTimer = 1;
  globalThis.setTimeout = callback => {
    const timer = nextTimer++;
    timers.set(timer, callback);
    return timer;
  };
  globalThis.clearTimeout = timer => { timers.delete(timer); };

  try {
    await harness.hook.startQrLogin("SklandToken");
    assert.equal(timers.size, 1);
    const latePoll = [...timers.values()][0];

    assert.ok(harness.unmounted, "组件没有注册 onUnmounted");
    harness.unmounted();
    assert.equal(timers.size, 0);

    // 卸载后才回来的轮询回调不能再排下一次。
    latePoll();
    await Promise.resolve();
    assert.equal(timers.size, 0);
  } finally {
    globalThis.setTimeout = originalSetTimeout;
    globalThis.clearTimeout = originalClearTimeout;
  }
});
