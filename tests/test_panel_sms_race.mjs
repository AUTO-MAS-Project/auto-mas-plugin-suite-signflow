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
          metadata,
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
          signTimeDraft,
          signFallbackDraft,
          signPendingChanges,
          signFailedFields,
          signSettingsSaveError,
          signSettingsTimeError,
          signSettingsFallbackError,
          signSettings,
          notes,
          notesLoading,
          tokenRows,
          tokenLoaded,
          tokenLoading,
        },
        api,
        runSign,
        setSignSwitch,
        setSignTime,
        retrySignSave,
        invalidateDerivedData,
        invalidateNotesCache,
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
  const saveCalls = [];
  let saveResult = { ok: true };
  const panel = {
    surface: "tools",
    locale: { value: "zh-CN" },
    locked: { value: false },
    busy: { value: false },
    configRevision: { value: 1 },
    values: {
      value: {
        sign: {
          enabled: true,
          time: "08:00",
          fallback_enabled: true,
          fallback_time: "22:00",
          notify: true,
          run_on_startup: true,
        },
      },
    },
    saveConfig: async (changes, phase) => {
      saveCalls.push({ changes, phase });
      return saveResult;
    },
    t: key => key,
    notify: (level, message) => notifications.push({ level, message }),
    confirm: async () => ({ confirmed: false }),
    requestLocal: async (method, requestPath, body) => {
      // Match paths like the host router, separately from the query string.
      const [path] = requestPath.split("?");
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

  captured.state.metadata.value = { features: { token: "ready" }, credentials: [] };
  captured.state.accounts.value = [
    { uid: "a", name: "A", enabled: true, configured: [] },
    { uid: "b", name: "B", enabled: true, configured: [] },
  ];
  captured.state.managedDraft.value = { name: "A", tokens: {}, deviceId: "", deviceFp: "" };
  return {
    hook: captured,
    requests,
    openRequests,
    notifications,
    panel,
    unmounted,
    saveCalls,
    setSaveResult: result => { saveResult = result; },
  };
}

test("manual check-in and subsequent reads send the active panel locale as query, not in the body", async () => {
  const { panel, hook } = createHarness();
  const calls = [];
  panel.requestLocal = async (method, path, body) => {
    calls.push({ method, path, body });
    return { ok: true, data: {} };
  };
  panel.locale.value = "en-US";
  await hook.runSign();
  assert.deepEqual(calls, [
    { method: "POST", path: "/sign/run?locale=en-US", body: { force: false } },
    { method: "GET", path: "/sign/result?locale=en-US", body: undefined },
    { method: "GET", path: "/accounts?locale=en-US", body: undefined },
  ]);

  // The same panel can change language; keep existing and repeated query values.
  panel.locale.value = "ja-JP";
  await hook.api("GET", "/metadata?tag=a%2Bb&locale=en-US&tag=x+y&locale=zh-CN");
  const [path, search] = calls.at(-1).path.split("?");
  assert.equal(path, "/metadata");
  const params = new URLSearchParams(search);
  assert.deepEqual(params.getAll("locale"), ["ja-JP"]);
  assert.deepEqual(params.getAll("tag"), ["a+b", "x y"]);
  assert.equal(calls.at(-1).body, undefined);
});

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
  assert.equal(harness.requests.some(item => item.path === "/accounts/delete"), false);
});

test("签到开关经宿主 saveConfig 提交 sign 分组字段", async () => {
  const harness = createHarness();
  harness.hook.setSignSwitch("enabled", false);
  await Promise.resolve();
  await Promise.resolve();

  assert.deepEqual(harness.saveCalls[0], {
    changes: [{ group: "sign", field: "enabled", value: false }],
    phase: "commit",
  });
  assert.equal(harness.hook.state.signSettingsSaveError.value, "");
});

test("签到时间格式非法时不提交，只保留输入错误", async () => {
  const harness = createHarness();
  harness.hook.setSignTime("time", "25:00");
  await Promise.resolve();

  assert.equal(harness.hook.state.signSettingsTimeError.value, "签到时间需为 HH:MM");
  assert.equal(harness.saveCalls.length, 0);
});

test("开启兜底时兜底时间早于签到时间会被拦下", async () => {
  const harness = createHarness();
  harness.hook.state.signTimeDraft.value = "08:00";
  harness.hook.state.signFallbackDraft.value = "07:00";
  harness.hook.setSignSwitch("fallbackEnabled", true);
  await Promise.resolve();

  assert.equal(harness.hook.state.signSettingsFallbackError.value, "兜底时间需晚于签到时间");
  assert.equal(harness.saveCalls.length, 0);
});

test("宿主只读时保存失败给出只读提示，不回写本地状态", async () => {
  const harness = createHarness();
  harness.setSaveResult({ ok: false, code: "read_only" });
  harness.hook.setSignSwitch("notify", false);
  await Promise.resolve();
  await Promise.resolve();

  assert.equal(harness.hook.state.signSettingsSaveError.value, "当前页面只读，修改尚未保存");
  assert.equal(harness.panel.values.value.sign.notify, true);
});

test("联动修改签到时间与兜底时间时两个字段一次提交", async () => {
  const harness = createHarness();
  harness.hook.state.signTimeDraft.value = "08:00";
  harness.hook.state.signFallbackDraft.value = "22:00";

  // 先把签到时间改晚，合法性依赖于兜底时间随之改晚：此时应先拦截不提交。
  harness.hook.setSignTime("time", "23:00");
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 0);
  assert.equal(harness.hook.state.signSettingsFallbackError.value, "兜底时间需晚于签到时间");

  // 再把兜底时间改晚，草稿组合恢复合法：签到时间与兜底时间一起提交，不能丢掉第一次的修改。
  harness.hook.setSignTime("fallbackTime", "23:30");
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 1);
  const fields = harness.saveCalls[0].changes.map(change => change.field).sort();
  assert.deepEqual(fields, ["fallback_time", "time"]);
  const values = Object.fromEntries(harness.saveCalls[0].changes.map(change => [change.field, change.value]));
  assert.equal(values.time, "23:00");
  assert.equal(values.fallback_time, "23:30");
  assert.equal(harness.hook.state.signSettingsSaveError.value, "");
});

test("开关保存失败后重试会重新提交失败的开关变更", async () => {
  const harness = createHarness();
  harness.setSaveResult({ ok: false, code: "save_failed", message: "保存失败" });

  harness.hook.setSignSwitch("notify", false);
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 1);
  assert.equal(harness.hook.state.signSettingsSaveError.value, "保存失败");

  harness.setSaveResult({ ok: true });
  const retry = harness.hook.retrySignSave;
  // 通过重试按钮语义重新提交待处理变更（retrySignSave 为闭包内函数，钩子未暴露时直接再次触发同一开关也计入验证）。
  if (typeof retry === "function") retry();
  else harness.hook.setSignSwitch("notify", false);
  await Promise.resolve();
  await Promise.resolve();
  const last = harness.saveCalls[harness.saveCalls.length - 1];
  assert.deepEqual(last.changes, [{ group: "sign", field: "notify", value: false }]);
});

test("兜底关闭时仍可编辑兜底时间，修正后再开启", async () => {
  const harness = createHarness();
  harness.panel.values.value.sign.fallback_enabled = false;
  harness.hook.state.signTimeDraft.value = "08:00";
  harness.hook.state.signFallbackDraft.value = "07:00";

  harness.hook.setSignSwitch("fallbackEnabled", true);
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 0);
  assert.equal(harness.hook.state.signSettingsFallbackError.value, "兜底时间需晚于签到时间");

  harness.hook.setSignTime("fallbackTime", "22:00");
  await Promise.resolve();
  harness.hook.setSignSwitch("fallbackEnabled", true);
  await Promise.resolve();
  await Promise.resolve();
  const last = harness.saveCalls[harness.saveCalls.length - 1];
  assert.deepEqual(last.changes, [{ group: "sign", field: "fallback_enabled", value: true }]);
});

test("确认删除账号走 POST /accounts/delete 并携带 uid", async () => {
  const harness = createHarness();
  harness.panel.confirm = async () => ({ confirmed: true });
  await harness.hook.removeAccount({ uid: "a" });
  await Promise.resolve();

  const deleted = harness.requests.find(item => item.path === "/accounts/delete");
  assert.deepEqual(deleted, { method: "POST", path: "/accounts/delete", body: { uid: "a" } });
});

test("开启兜底时把已修改且合法的时间草稿一并提交", async () => {
  const harness = createHarness();
  harness.panel.values.value.sign.fallback_enabled = false;
  harness.hook.state.signTimeDraft.value = "21:00";
  harness.hook.state.signFallbackDraft.value = "22:00";

  harness.hook.setSignSwitch("fallbackEnabled", true);
  await Promise.resolve();
  await Promise.resolve();

  assert.equal(harness.saveCalls.length, 1);
  const fields = harness.saveCalls[0].changes.map(change => change.field).sort();
  assert.deepEqual(fields, ["fallback_enabled", "time"]);
  const values = Object.fromEntries(harness.saveCalls[0].changes.map(change => [change.field, change.value]));
  assert.equal(values.fallback_enabled, true);
  assert.equal(values.time, "21:00");
});

test("撤销未成功的开关修改后重试不会写回旧意图", async () => {
  const harness = createHarness();
  harness.setSaveResult({ ok: false, code: "save_failed", message: "保存失败" });

  harness.hook.setSignSwitch("notify", false);
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 1);
  assert.equal(harness.hook.state.signSettingsSaveError.value, "保存失败");

  // 用户把开关拨回宿主原值：撤销该字段的待保存意图并清错。
  harness.hook.setSignSwitch("notify", true);
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 1);
  assert.equal(harness.hook.state.signSettingsSaveError.value, "");

  harness.setSaveResult({ ok: true });
  harness.hook.retrySignSave();
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, 1, "没有剩余失败变更时重试不应重复提交");
});

test("缓存失效会清理便笺与凭据的加载态和旧数据", async () => {
  const harness = createHarness();
  harness.hook.state.notes.value = [{ game: "原神" }];
  harness.hook.state.notesLoading.value = true;
  harness.hook.state.tokenRows.value = [{ uid: "a", items: [] }];
  harness.hook.state.tokenLoaded.value = true;
  harness.hook.state.tokenLoading.value = true;

  harness.hook.invalidateDerivedData();

  assert.equal(harness.hook.state.notes.value, null);
  assert.equal(harness.hook.state.notesLoading.value, false);
  assert.deepEqual(harness.hook.state.tokenRows.value, []);
  assert.equal(harness.hook.state.tokenLoaded.value, false);
  assert.equal(harness.hook.state.tokenLoading.value, false);
});

test("仅失效便笺缓存时同样结束加载态", async () => {
  const harness = createHarness();
  harness.hook.state.notesLoading.value = true;

  harness.hook.invalidateNotesCache();

  assert.equal(harness.hook.state.notesLoading.value, false);
  assert.equal(harness.hook.state.notes.value, null);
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

test("关闭兜底保存失败后重试按最终关闭状态校验并清除失败态", async () => {
  const harness = createHarness();
  const hostSign = harness.panel.values.value.sign;
  hostSign.time = "08:00";
  hostSign.fallback_enabled = true;
  hostSign.fallback_time = "09:00";
  harness.hook.state.signTimeDraft.value = "07:00";
  harness.hook.state.signFallbackDraft.value = "09:00";
  harness.setSaveResult({ ok: false, code: "save_failed", message: "保存失败" });

  harness.hook.setSignSwitch("fallbackEnabled", false);
  await Promise.resolve();
  await Promise.resolve();
  const failedCall = harness.saveCalls[harness.saveCalls.length - 1];
  assert.deepEqual(failedCall.changes, [
    { group: "sign", field: "fallback_enabled", value: false },
  ]);
  assert.equal(harness.hook.state.signSettingsSaveError.value, "保存失败");

  harness.setSaveResult({ ok: true });
  harness.hook.retrySignSave();
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();

  const last = harness.saveCalls[harness.saveCalls.length - 1];
  assert.notEqual(last, failedCall);
  const values = Object.fromEntries(
    last.changes.map(change => [change.field, change.value]),
  );
  assert.equal(values.fallback_enabled, false);
  assert.equal(values.time, "07:00");
  assert.equal(harness.hook.state.signSettingsSaveError.value, "");
  assert.deepEqual([...harness.hook.state.signPendingChanges.value], []);
  assert.deepEqual([...harness.hook.state.signFailedFields.value], []);
  assert.equal(harness.hook.state.signSettingsFallbackError.value, "");
});

test("重试时最终仍启用兜底不拿旧 pending 值掩盖非法草稿", async () => {
  const harness = createHarness();
  const hostSign = harness.panel.values.value.sign;
  hostSign.time = "08:00";
  hostSign.fallback_enabled = true;
  hostSign.fallback_time = "09:00";
  harness.hook.state.signTimeDraft.value = "08:00";
  harness.hook.state.signFallbackDraft.value = "09:00";
  harness.setSaveResult({ ok: false, code: "save_failed", message: "保存失败" });

  harness.hook.setSignTime("fallbackTime", "10:00");
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(harness.hook.state.signSettingsSaveError.value, "保存失败");

  // 用户清空兜底草稿后重试：不能静默提交旧 pending 的 10:00。
  harness.hook.state.signFallbackDraft.value = "";
  harness.setSaveResult({ ok: true });
  const before = harness.saveCalls.length;
  harness.hook.retrySignSave();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(harness.saveCalls.length, before);
  assert.equal(
    harness.hook.state.signSettingsFallbackError.value,
    "兜底时间需为 HH:MM",
  );

  // 修正为最新草稿后只提交最新值。
  harness.hook.state.signFallbackDraft.value = "10:30";
  harness.hook.retrySignSave();
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  const last = harness.saveCalls[harness.saveCalls.length - 1];
  assert.deepEqual(last.changes, [
    { group: "sign", field: "fallback_time", value: "10:30" },
  ]);
  assert.equal(harness.hook.state.signSettingsSaveError.value, "");
});

test("兜底开启且主时间草稿非法时不单独提交兜底时间", async () => {
  const harness = createHarness();
  const hostSign = harness.panel.values.value.sign;
  hostSign.time = "08:00";
  hostSign.fallback_enabled = true;
  hostSign.fallback_time = "09:00";
  harness.hook.state.signTimeDraft.value = "";
  const before = harness.saveCalls.length;

  harness.hook.setSignTime("fallbackTime", "07:00");
  await Promise.resolve();
  await Promise.resolve();

  assert.equal(harness.saveCalls.length, before);
  assert.deepEqual([...harness.hook.state.signPendingChanges.value], []);
});
