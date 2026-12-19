/* SignFlow 工具页工作台：账号、签到、便笺、抽卡与 Token 都在同一页维护。
 * 所有社区信息都收进工具页的 SignFlow 标签页，不再保留旧的整页面板；
 * 这里不打包宿主 Vue，只用 globalThis.__AUTO_MAS_HOST__ 提供的运行时；
 * 所有网络请求都走 panel.request / panel.requestLocal，避免插件自己记一套宿主地址。 */
globalThis.__AUTO_MAS_PLUGIN_MODULE__ = (function () {
  const { vue } = globalThis.__AUTO_MAS_HOST__;
  const { computed, defineComponent, h, nextTick, onMounted, onUnmounted, ref, watch } = vue;
  const QRCode = globalThis.__AUTO_MAS_HOST__.antd?.QRCode || null;

  const FALLBACK_FIELDS = [
    { platformId: "skland", field: "SklandToken", labelKey: "panel.platform.skland", actions: [] },
    { platformId: "miyoushe", field: "MiyousheToken", labelKey: "panel.platform.miyoushe", actions: [] },
    { platformId: "cloud_genshin", field: "CloudGenshinToken", labelKey: "panel.platform.cloudGenshin", actions: [] },
    { platformId: "kuro", field: "KuroToken", labelKey: "panel.platform.kuro", actions: [] },
    { platformId: "taygedo", field: "TaygedoToken", labelKey: "panel.platform.taygedo", actions: [] },
  ];
  const GAME_LABELS = {
    genshin: "原神",
    starrail: "崩坏：星穹铁道",
    zzz: "绝区零",
    wuthering: "鸣潮",
    arknights: "明日方舟",
    endfield: "明日方舟：终末地",
  };
  const LOGIN_ICONS = {
    qr: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM18 18h3v3h-3z"/></svg>',
    eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    eyeOff: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/><path d="m3 3 18 18"/></svg>',
  };

  function t(panel, key, fallback) {
    try {
      const value = panel.t(key);
      return value && value !== key ? value : fallback || key;
    } catch (_) {
      return fallback || key;
    }
  }

  function messageOf(error) {
    return error && error.message ? error.message : String(error || "");
  }

  function settingsSnapshot(settings) {
    if (!settings || typeof settings !== "object") return "";
    return [
      settings.enabled ? "1" : "0",
      String(settings.time || ""),
      settings.fallbackEnabled ? "1" : "0",
      String(settings.fallbackTime || ""),
    ].join("|");
  }

  // 与宿主 SignSettingsIn 保持一致，避免浏览器接受非 ASCII 数字。
  const SIGN_TIME_PATTERN = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;

  return defineComponent({
    name: "SignFlowPanel",
    props: { panel: { type: Object, required: true } },
    setup(props) {
      const metadata = ref(null);
      const metadataError = ref("");
      const accounts = ref([]);
      const accountsError = ref("");
      const managedUid = ref("");
      const managedDraft = ref(null);
      const manageSaving = ref(false);
      const revealedTokens = ref({});
      const lastResult = ref(null);
      const loading = ref(false);
      const signing = ref(false);
      const forceSign = ref(false);
      const signSettings = ref(null);
      const signSettingsError = ref("");
      const signSettingsSaving = ref(false);
      const signSettingsSaveError = ref("");
      const signSettingsTimeError = ref("");
      const signSettingsFallbackError = ref("");
      const savedSettingsSnapshot = ref("");
      const activeTab = ref("results");
      const cookieBusy = ref("");
      const newName = ref("");
      const accountCreating = ref(false);
      const accountMutating = ref("");
      const notes = ref(null);
      const notesError = ref("");
      const notesLoading = ref(false);
      const gachaGames = ref([]);
      const gachaGame = ref("arknights");
      const gachaUid = ref("");
      const gachaPool = ref("");
      const gachaAccount = ref("");
      const gachaData = ref(null);
      const gachaError = ref("");
      const gachaLoading = ref(false);
      const tokenRows = ref([]);
      const tokenError = ref("");
      const tokenAccount = ref("");
      const tokenLoading = ref(false);
      const tokenRefreshing = ref(false);

      const manageLogin = ref(null);
      const qrTicket = ref("");
      const qrDevice = ref("");
      const qrUrl = ref("");
      const qrStatus = ref("idle");
      const qrStatusText = ref("");
      const qrLoading = ref(false);
      const qrSaving = ref(false);
      const passwordPhone = ref("");
      const passwordValue = ref("");
      const passwordLoading = ref(false);
      const smsPhone = ref("");
      const smsCode = ref("");
      const smsSession = ref("");
      const smsSessionUid = ref("");
      const smsSessionPhone = ref("");
      const smsSending = ref(false);
      const smsSubmitting = ref(false);
      const smsNotice = ref("");
      const loginError = ref("");
      let qrTimer = null;
      let qrSession = 0;
      let qrPolling = false;
      let smsEpoch = 0;
      let settingsSavePromise = null;
      let settingsSaveQueued = false;
      let manageSession = 0;
      let accountsRequestId = 0;

      const surface = computed(() => props.panel.surface || props.panel.target?.kind || "tools");
      const editable = computed(() => surface.value === "tools" && !props.panel.locked.value && !props.panel.busy.value);
      const signSettingsDirty = computed(() => Boolean(signSettings.value) && settingsSnapshot(signSettings.value) !== savedSettingsSnapshot.value);
      const drawerBusy = computed(() => manageSaving.value || Boolean(cookieBusy.value));
      const accountDraftDirty = computed(
        () => Boolean(managedDraft.value) && (managedDirty.value || Boolean(cookieBusy.value)),
      );
      const credentialFields = computed(() => {
        const rows = metadata.value?.credentials;
        return Array.isArray(rows) && rows.length ? rows : FALLBACK_FIELDS;
      });
      const feature = name => metadata.value?.features?.[name] || "unavailable";
      const managedAccount = computed(() => accounts.value.find(account => account.uid === managedUid.value) || null);
      const managedDirty = computed(() => {
        const account = managedAccount.value;
        const draft = managedDraft.value;
        if (!account || !draft) return false;
        if (String(draft.name || "") !== String(account.name || "")) return true;
        if (String(draft.deviceId || "").trim() || String(draft.deviceFp || "").trim()) return true;
        if (Object.values(draft.tokens || {}).some(value => String(value || "").trim())) return true;
        return false;
      });
      const managedConfiguredCount = computed(() => {
        const account = managedAccount.value;
        const draft = managedDraft.value;
        if (!account || !draft) return 0;
        const configured = new Set(account.configured || []);
        for (const item of credentialFields.value) {
          if (String(draft.tokens?.[item.field] || "").trim()) configured.add(item.field);
        }
        return configured.size;
      });
      const enabledAccounts = computed(() => accounts.value.filter(account => account.enabled).length);
      const resultSummary = computed(() => {
        const results = lastResult.value?.results || [];
        const ok = results.filter(item => item.status === "成功" || item.status === "已签到").length;
        const skipped = results.filter(item => item.status === "跳过").length;
        const pending = results.filter(item => item.status === "待验证").length;
        return { total: results.length, ok, skipped, pending, failed: Math.max(0, results.length - ok - skipped - pending) };
      });
      const lastSignedLabel = computed(() => {
        const finishedAt = lastResult.value?.finishedAt;
        if (!finishedAt) return "—";
        try {
          return new Date(finishedAt).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
        } catch (_) {
          return "—";
        }
      });

      async function api(method, path, body, options = {}) {
        // 工具页写设置走 requestLocal：宿主会附带本机工具面板证明，普通 request 不带。
        const result = options.local === true && typeof props.panel.requestLocal === "function"
          ? await props.panel.requestLocal(method, path, body)
          : await props.panel.request(method, path, body);
        const data = result && typeof result === "object" && "data" in result ? result.data : null;
        if (!result || result.ok === false) {
          throw new Error((data && (data.message || data.detail)) || t(props.panel, "panel.errors.request", "请求失败"));
        }
        if (data && data.code && data.code !== 200) {
          throw new Error(data.message || t(props.panel, "panel.errors.request", "请求失败"));
        }
        return data || {};
      }

      function notify(message, bad) {
        if (bad) props.panel.notify("error", message);
        else props.panel.notify("success", message);
      }

      function labelFor(field) {
        const row = credentialFields.value.find(item => item.field === field);
        return row ? t(props.panel, row.labelKey, row.platformId) : field;
      }

      function actionsFor(field) {
        const row = credentialFields.value.find(item => item.field === field);
        return row && Array.isArray(row.actions) ? row.actions : [];
      }

      async function loadMetadata() {
        metadataError.value = "";
        try {
          metadata.value = await api("GET", "/metadata");
        } catch (error) {
          metadata.value = null;
          metadataError.value = messageOf(error);
        }
      }

      function prioritizeEnabledAccounts(items) {
        return [...items].sort(
          (left, right) => Number(Boolean(right.enabled)) - Number(Boolean(left.enabled)),
        );
      }

      function prioritizeConfiguredFields(items, configuredFields) {
        const configured = new Set(configuredFields);
        return [...items].sort(
          (left, right) => Number(configured.has(right.field)) - Number(configured.has(left.field)),
        );
      }

      async function loadAccounts() {
        // 多个写操作完成后的刷新可能乱序返回；只让最后一次请求更新列表，
        // 刷新失败时保留已有账号，避免管理弹窗被迟到的失败清空。
        const requestId = ++accountsRequestId;
        accountsError.value = "";
        try {
          const data = await api("GET", "/accounts");
          if (requestId !== accountsRequestId) return;
          accounts.value = prioritizeEnabledAccounts(
            Array.isArray(data.accounts) ? data.accounts : [],
          );
        } catch (error) {
          if (requestId !== accountsRequestId) return;
          accountsError.value = messageOf(error);
        }
      }

      async function loadLastResult() {
        try {
          lastResult.value = await api("GET", "/sign/result");
        } catch (_) {
          lastResult.value = null;
        }
      }

      async function loadSignSettings() {
        signSettingsError.value = "";
        signSettingsSaveError.value = "";
        signSettingsTimeError.value = "";
        signSettingsFallbackError.value = "";
        try {
          const body = await api("GET", "/settings", undefined, { local: true });
          const settings = body?.data && typeof body.data === "object" ? body.data : null;
          if (!settings) throw new Error(t(props.panel, "panel.settings.empty", "签到设置读取失败"));
          signSettings.value = settings;
          savedSettingsSnapshot.value = settingsSnapshot(settings);
        } catch (error) {
          signSettings.value = null;
          signSettingsError.value = messageOf(error);
        }
      }

      function validateSignSettings(current) {
        const time = String(current?.time || "");
        const fallbackTime = String(current?.fallbackTime || "");
        const timeError = SIGN_TIME_PATTERN.test(time)
          ? ""
          : t(props.panel, "panel.settings.timeInvalid", "签到时间需为 HH:MM");
        let fallbackError = "";
        if (current?.fallbackEnabled) {
          if (!SIGN_TIME_PATTERN.test(fallbackTime)) {
            fallbackError = t(props.panel, "panel.settings.fallbackTimeInvalid", "兜底时间需为 HH:MM");
          } else if (SIGN_TIME_PATTERN.test(time) && fallbackTime <= time) {
            fallbackError = t(props.panel, "panel.settings.fallbackAfterSign", "兜底时间需晚于签到时间");
          }
        }
        return { time, fallbackTime, timeError, fallbackError, valid: !timeError && !fallbackError };
      }

      function setSignSetting(field, value) {
        if (!signSettings.value || !editable.value) return;
        signSettings.value = { ...signSettings.value, [field]: value };
        signSettingsSaveError.value = "";
        const check = validateSignSettings(signSettings.value);
        signSettingsTimeError.value = check.timeError;
        signSettingsFallbackError.value = check.fallbackError;
        if (!check.valid) return;
        void saveSignSettings();
      }

      // 签到设置不经过宿主编辑器的草稿队列，改动即自动保存；保存期间的新改动排队，
      // 每次提交前取最新值，避免较慢的旧响应覆盖用户刚做的修改。
      async function saveSignSettings() {
        if (!editable.value || !signSettings.value) return;
        if (settingsSavePromise) {
          settingsSaveQueued = true;
          return settingsSavePromise;
        }
        const run = async () => {
          signSettingsSaving.value = true;
          try {
            while (true) {
              settingsSaveQueued = false;
              // 排队期间可能被宿主锁定或进入 busy：不再提交，保留 dirty 与未保存提示。
              if (!editable.value) {
                signSettingsSaveError.value = t(
                  props.panel,
                  "panel.settings.readonlyPending",
                  "当前页面只读，修改尚未保存",
                );
                return;
              }
              const current = signSettings.value;
              if (!current) return;
              const check = validateSignSettings(current);
              signSettingsTimeError.value = check.timeError;
              signSettingsFallbackError.value = check.fallbackError;
              if (!check.valid) return;
              try {
                const body = await api("POST", "/settings", {
                  enabled: Boolean(current.enabled),
                  time: check.time,
                  fallbackEnabled: Boolean(current.fallbackEnabled),
                  // 关闭兜底时后端仍校验 HH:MM；空值按默认回填，避免保存被拒。
                  fallbackTime: current.fallbackEnabled
                    ? check.fallbackTime
                    : (SIGN_TIME_PATTERN.test(check.fallbackTime) ? check.fallbackTime : "22:00"),
                }, { local: true });
                const saved = body?.data && typeof body.data === "object" ? body.data : current;
                const latestSnapshot = settingsSnapshot(signSettings.value);
                const currentSnapshot = settingsSnapshot(current);
                savedSettingsSnapshot.value = settingsSnapshot(saved);
                signSettingsSaveError.value = "";
                if (latestSnapshot === currentSnapshot) signSettings.value = saved;
                // 用户改到 B 又改回 A 时，A 的响应已经落库，不必再重复 POST。
                if (latestSnapshot === savedSettingsSnapshot.value) {
                  settingsSaveQueued = false;
                  return;
                }
              } catch (error) {
                signSettingsSaveError.value = messageOf(error);
                // 失败时若排队了更新版本，继续提交最新值；否则保留错误等用户重试。
                if (!settingsSaveQueued) return;
                continue;
              }
              if (!settingsSaveQueued && !signSettingsDirty.value) return;
            }
          } finally {
            signSettingsSaving.value = false;
            settingsSavePromise = null;
          }
        };
        settingsSavePromise = run();
        return settingsSavePromise;
      }

      // 弹窗打开时把焦点移入，键盘用户不必先 Tab 穿过整页。
      watch(manageLogin, value => {
        if (!value || typeof document === "undefined") return;
        void nextTick(() => {
          const node = document.querySelector(".sf-login-dialog input, .sf-login-dialog button");
          if (node) node.focus();
        });
      });
      watch(managedUid, value => {
        if (!value || typeof document === "undefined") return;
        void nextTick(() => {
          const node = document.querySelector(".sf-drawer .sf-drawer-body input.sf-input");
          if (node) node.focus();
        });
      });

      // 从只读/锁定态恢复后，自动补存此前被拦下的设置修改。
      watch(editable, canEdit => {
        if (canEdit && signSettingsDirty.value && !signSettingsSaving.value) {
          void saveSignSettings();
        }
      });

      async function loadCore() {
        loading.value = true;
        try {
          await loadMetadata();
          await Promise.allSettled([loadAccounts(), loadLastResult(), loadSignSettings()]);
        } finally {
          loading.value = false;
        }
      }

      async function createAccount() {
        if (!editable.value || accountCreating.value) return;
        const name = newName.value.trim();
        if (!name) return notify(t(props.panel, "panel.accounts.nameRequired", "先填写账号名称"), true);
        accountCreating.value = true;
        try {
          await api("POST", "/accounts", { name });
          newName.value = "";
          notify(t(props.panel, "panel.accounts.created", "账号已创建"));
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          accountCreating.value = false;
        }
      }

      async function enableAccount(account) {
        if (!editable.value || accountCreating.value || accountMutating.value) return;
        accountMutating.value = account.uid;
        try {
          await api("PATCH", `/accounts/${account.uid}`, { enabled: true });
          notify(t(props.panel, "panel.accounts.enabledDone", "账号已重新启用"));
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          accountMutating.value = "";
        }
      }

      async function restoreGames(account) {
        if (!editable.value || accountCreating.value || accountMutating.value) return;
        const disabled = Object.entries(account.games || {})
          .filter(([, enabled]) => enabled === false)
          .map(([key]) => key);
        if (!disabled.length) return;
        accountMutating.value = account.uid;
        try {
          await api("PATCH", `/accounts/${account.uid}`, {
            games: Object.fromEntries(disabled.map(key => [key, true])),
          });
          notify(t(props.panel, "panel.accounts.gamesRestored", "已恢复全部游戏签到"));
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          accountMutating.value = "";
        }
      }

      function openManage(account) {
        if (!editable.value) return;
        manageSession += 1;
        managedUid.value = account.uid;
        managedDraft.value = {
          name: account.name || "",
          tokens: {},
          deviceId: "",
          deviceFp: "",
        };
      }

      async function closeManage(force = false) {
        if (manageSaving.value && !force) return;
        if (!force && managedDirty.value) {
          const answer = await props.panel.confirm({
            title: t(props.panel, "panel.accounts.discardTitle", "放弃未保存的修改"),
            message: t(props.panel, "panel.accounts.discardMessage", "账号修改尚未保存，关闭后这些修改会丢失。"),
            confirmText: t(props.panel, "panel.accounts.discardConfirm", "放弃修改"),
            danger: true,
          });
          if (!answer?.confirmed) return;
        }
        resetCredentialLogin();
        manageSession += 1;
        managedUid.value = "";
        managedDraft.value = null;
      }

      function updateManagedField(field, value) {
        if (!managedDraft.value || !editable.value || drawerBusy.value) return;
        managedDraft.value = { ...managedDraft.value, [field]: value };
      }

      function updateManagedToken(field, value) {
        if (!managedDraft.value || !editable.value || manageSaving.value) return;
        managedDraft.value = {
          ...managedDraft.value,
          tokens: { ...managedDraft.value.tokens, [field]: value },
        };
      }

      function cookieActionAvailable(field) {
        return feature("cookie") === "ready" && actionsFor(field).includes("cookie");
      }

      async function acquireCookie(field) {
        if (!editable.value || !managedDraft.value || cookieBusy.value || manageSaving.value) return;
        // 记录弹窗会话与账号 UID：迟到的响应只能写入发起请求时的那个账号草稿，
        // 关闭弹窗、切换账号或页面进入只读后一律丢弃。
        const session = manageSession;
        const uid = managedUid.value;
        cookieBusy.value = field;
        try {
          const body = await api("POST", "/cookie/acquire", { field });
          const values = body?.values && typeof body.values === "object" ? body.values : {};
          const value = String(values[field] || "").trim();
          if (!value) throw new Error(t(props.panel, "panel.accounts.cookieEmpty", "未获取到 Cookie，请稍后重试"));
          if (session !== manageSession || uid !== managedUid.value || !managedDraft.value || !editable.value) return;
          updateManagedToken(field, value);
          notify(t(props.panel, "panel.accounts.cookieFetched", "已获取 Cookie，保存后生效"));
        } catch (error) {
          if (session !== manageSession || uid !== managedUid.value) return;
          notify(messageOf(error), true);
        } finally {
          cookieBusy.value = "";
        }
      }

      async function saveManagedAccount() {
        if (!editable.value || manageSaving.value || cookieBusy.value) return;
        const account = managedAccount.value;
        const draft = managedDraft.value;
        if (!account || !draft) return;
        const name = String(draft.name || "").trim();
        if (!name) return notify(t(props.panel, "panel.accounts.nameRequired", "先填写账号名称"), true);

        const tokens = {};
        for (const item of credentialFields.value) {
          const value = String(draft.tokens?.[item.field] || "").trim();
          if (value) tokens[item.field] = value;
        }
        const body = { name, tokens };
        const deviceId = String(draft.deviceId || "").trim();
        const deviceFp = String(draft.deviceFp || "").trim();
        if (deviceId) body.deviceId = deviceId;
        if (deviceFp) body.deviceFp = deviceFp;

        manageSaving.value = true;
        try {
          await api("PATCH", `/accounts/${encodeURIComponent(account.uid)}`, body);
          notify(t(props.panel, "panel.accounts.saved", "账号已保存"));
          closeManage(true);
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          manageSaving.value = false;
        }
      }

      async function clearCoinBlocked(account) {
        if (!editable.value || manageSaving.value || cookieBusy.value) return;
        manageSaving.value = true;
        try {
          await api("PATCH", `/accounts/${encodeURIComponent(account.uid)}`, { coinBlockedOn: "" });
          notify(t(props.panel, "panel.accounts.coinBlockedCleared", "米游币验证标记已清除"));
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          manageSaving.value = false;
        }
      }

      function credentialLoginKind(field) {
        if (field === "SklandToken" || field === "MiyousheToken") return "qr";
        if (field === "TaygedoToken") return "password";
        if (field === "KuroToken") return "sms";
        return "";
      }

      function credentialLoginLabel(field) {
        const kind = credentialLoginKind(field);
        if (kind === "qr") return t(props.panel, "panel.accounts.qrLogin", "扫码获取 Token");
        if (kind === "password") return t(props.panel, "panel.accounts.passwordLogin", "账密获取 Token");
        if (kind === "sms") return t(props.panel, "panel.accounts.smsLogin", "短信获取 Token");
        return t(props.panel, "panel.accounts.manualCredential", "手动粘贴凭据");
      }

      function orderedCredentialFields() {
        const order = ["SklandToken", "MiyousheToken", "CloudGenshinToken", "TaygedoToken", "KuroToken"];
        return [...credentialFields.value].sort((left, right) => {
          const leftIndex = order.indexOf(left.field);
          const rightIndex = order.indexOf(right.field);
          return (leftIndex === -1 ? 99 : leftIndex) - (rightIndex === -1 ? 99 : rightIndex);
        });
      }

      function resetCredentialLogin() {
        if (qrTimer) {
          clearTimeout(qrTimer);
          qrTimer = null;
        }
        qrSession += 1;
        qrPolling = false;
        qrTicket.value = "";
        qrDevice.value = "";
        qrUrl.value = "";
        qrStatus.value = "idle";
        qrStatusText.value = "";
        qrLoading.value = false;
        qrSaving.value = false;
        passwordPhone.value = "";
        passwordValue.value = "";
        passwordLoading.value = false;
        smsPhone.value = "";
        smsCode.value = "";
        smsSession.value = "";
        smsSessionUid.value = "";
        smsSessionPhone.value = "";
        smsSending.value = false;
        smsSubmitting.value = false;
        smsNotice.value = "";
        loginError.value = "";
        smsEpoch += 1;
        revealedTokens.value = {};
        manageLogin.value = null;
      }

      function openCredentialLogin(field) {
        if (!editable.value || manageSaving.value) return;
        const kind = credentialLoginKind(field);
        if (!kind) return;
        if (kind === "qr") {
          void startQrLogin(field);
          return;
        }
        resetCredentialLogin();
        manageLogin.value = { kind, field };
      }

      function toggleTokenVisibility(field) {
        revealedTokens.value = {
          ...revealedTokens.value,
          [field]: !revealedTokens.value[field],
        };
      }

      function scheduleQrPoll(session) {
        if (qrTimer) clearTimeout(qrTimer);
        qrTimer = setTimeout(() => {
          qrTimer = null;
          void pollQrLogin(session);
        }, 2000);
      }

      async function startQrLogin(field) {
        if (!editable.value) return;
        const provider = field === "SklandToken" ? "skland" : "miyoushe";
        resetCredentialLogin();
        const session = qrSession;
        manageLogin.value = { kind: "qr", field, provider };
        qrStatus.value = "loading";
        qrStatusText.value = t(props.panel, "panel.accounts.qrGenerating", "正在生成二维码…");
        qrLoading.value = true;
        try {
          const data = await api("POST", "/token/qr/create", { provider });
          if (session !== qrSession) return;
          qrTicket.value = String(data.ticket || "");
          qrDevice.value = String(data.device || "");
          qrUrl.value = String(data.qr_url || "");
          if (!qrTicket.value || !qrUrl.value) {
            throw new Error(t(props.panel, "panel.accounts.qrCreateMissing", "二维码服务没有返回完整信息"));
          }
          qrStatus.value = "waiting";
          qrStatusText.value = t(props.panel, "panel.accounts.qrWaiting", "请使用对应社区 App 扫码");
          scheduleQrPoll(session);
        } catch (error) {
          if (session !== qrSession) return;
          qrStatus.value = "error";
          qrStatusText.value = messageOf(error) || t(props.panel, "panel.accounts.qrFailed", "二维码获取失败");
        } finally {
          if (session === qrSession) qrLoading.value = false;
        }
      }

      async function pollQrLogin(session) {
        if (session !== qrSession || !manageLogin.value || !qrTicket.value) return;
        if (qrPolling) {
          scheduleQrPoll(session);
          return;
        }
        qrPolling = true;
        try {
          const data = await api("POST", "/token/qr/check", {
            provider: manageLogin.value.provider,
            ticket: qrTicket.value,
            device: qrDevice.value,
          });
          if (session !== qrSession || !manageLogin.value) return;
          const status = String(data.status || "");
          if (status === "Init") {
            qrStatus.value = "waiting";
            qrStatusText.value = t(props.panel, "panel.accounts.qrWaiting", "请使用对应社区 App 扫码");
            scheduleQrPoll(session);
            return;
          }
          if (status === "Scanned") {
            qrStatus.value = "scanned";
            qrStatusText.value = t(props.panel, "panel.accounts.qrScanned", "已扫码，请在手机上确认");
            scheduleQrPoll(session);
            return;
          }
          if (status === "Confirmed") {
            await completeQrLogin(session, data);
            return;
          }
          qrUrl.value = "";
          qrStatus.value = status === "Expired" ? "expired" : "error";
          qrStatusText.value = data.message || (status === "Canceled"
            ? t(props.panel, "panel.accounts.qrCanceled", "扫码登录已取消")
            : status === "Expired"
              ? t(props.panel, "panel.accounts.qrExpired", "二维码已失效，请重新获取")
              : t(props.panel, "panel.accounts.qrFailed", "二维码获取失败"));
        } catch (error) {
          if (session !== qrSession) return;
          qrStatusText.value = messageOf(error) || t(props.panel, "panel.accounts.qrRetrying", "网络波动，正在重试…");
          scheduleQrPoll(session);
        } finally {
          if (session === qrSession) qrPolling = false;
        }
      }

      async function completeQrLogin(session, data) {
        const login = manageLogin.value;
        if (!login || session !== qrSession) return;
        const credential = login.provider === "skland"
          ? String(data.scan_code || "")
          : String(data.cookies_str || "");
        if (!credential) {
          qrStatus.value = "error";
          qrStatusText.value = t(props.panel, "panel.accounts.qrNoCredential", "扫码成功，但没有拿到可用凭据，请重新获取");
          return;
        }
        qrStatus.value = "saving";
        qrStatusText.value = t(props.panel, "panel.accounts.qrSaving", "正在保存凭据…");
        qrSaving.value = true;
        try {
          const saved = await api("POST", "/token/qr/save", {
            accountUid: managedUid.value,
            provider: login.provider,
            credential,
          });
          if (session !== qrSession) return;
          updateManagedToken(login.field, "");
          await loadAccounts();
          qrStatus.value = "done";
          qrStatusText.value = saved.message || t(props.panel, "panel.accounts.loginSuccess", "Token 已获取并保存");
          notify(qrStatusText.value);
          setTimeout(() => {
            if (session === qrSession) resetCredentialLogin();
          }, 900);
        } catch (error) {
          if (session !== qrSession) return;
          qrStatus.value = "error";
          qrStatusText.value = messageOf(error) || t(props.panel, "panel.accounts.loginFailed", "获取 Token 失败");
        } finally {
          if (session === qrSession) qrSaving.value = false;
        }
      }

      function retryQrLogin() {
        const field = manageLogin.value?.field;
        if (field) void startQrLogin(field);
      }

      async function submitPasswordLogin() {
        if (!editable.value) return;
        const account = managedAccount.value;
        if (!account) return;
        const phone = passwordPhone.value.trim();
        const password = passwordValue.value;
        if (!phone || !password) {
          loginError.value = t(props.panel, "panel.accounts.passwordRequired", "请填写账号和密码");
          return;
        }
        passwordLoading.value = true;
        loginError.value = "";
        try {
          const saved = await api("POST", "/token/password/login", {
            accountUid: account.uid,
            phone,
            password,
          });
          updateManagedToken("TaygedoToken", "");
          await loadAccounts();
          notify(saved.message || t(props.panel, "panel.accounts.loginSuccess", "Token 已获取并保存"));
          resetCredentialLogin();
        } catch (error) {
          loginError.value = messageOf(error) || t(props.panel, "panel.accounts.loginFailed", "获取 Token 失败");
        } finally {
          passwordLoading.value = false;
        }
      }

      function updateSmsPhone(value) {
        smsPhone.value = value;
        if (smsSessionPhone.value && value.trim() !== smsSessionPhone.value) {
          smsEpoch += 1;
          smsSession.value = "";
          smsSessionUid.value = "";
          smsSessionPhone.value = "";
          smsCode.value = "";
          smsNotice.value = "";
          smsSending.value = false;
          smsSubmitting.value = false;
        }
      }

      function isCurrentSmsRequest(epoch, accountUid, phone) {
        return epoch === smsEpoch
          && managedUid.value === accountUid
          && manageLogin.value?.kind === "sms"
          && smsPhone.value.trim() === phone;
      }

      async function sendSmsLoginCode() {
        if (!editable.value) return;
        const account = managedAccount.value;
        if (!account || smsSending.value) return;
        const accountUid = account.uid;
        const phone = smsPhone.value.trim();
        if (!/^1[3-9]\d{9}$/.test(phone)) {
          loginError.value = t(props.panel, "panel.accounts.phoneInvalid", "手机号格式不对");
          return;
        }
        const epoch = ++smsEpoch;
        smsSending.value = true;
        loginError.value = "";
        smsNotice.value = "";
        try {
          let sessionId = smsSession.value;
          if (sessionId && smsSessionUid.value !== accountUid) {
            sessionId = "";
            smsSession.value = "";
            smsSessionUid.value = "";
            smsSessionPhone.value = "";
          }
          if (!sessionId) {
            const opened = await api("POST", "/token/login/open", {
              accountUid,
              phone,
            });
            if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
            sessionId = String(opened.sessionId || "");
            if (!sessionId) throw new Error(t(props.panel, "panel.accounts.smsOpenFailed", "未能开启短信登录"));
            smsSession.value = sessionId;
            smsSessionUid.value = accountUid;
            smsSessionPhone.value = phone;
          }
          const sent = await api("POST", "/token/login/send", {
            sessionId,
            automatic: true,
          });
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          smsNotice.value = sent.sent
            ? (sent.message || t(props.panel, "panel.accounts.smsSent", "验证码已发送，请查收短信"))
            : (sent.message || t(props.panel, "panel.accounts.smsNotSent", "验证码未发出，请检查云码配置或改用其它方式"));
          if (sent.sent) notify(smsNotice.value);
        } catch (error) {
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          loginError.value = messageOf(error) || t(props.panel, "panel.accounts.smsSendFailed", "验证码发送失败");
        } finally {
          if (epoch === smsEpoch) smsSending.value = false;
        }
      }

      async function submitSmsLogin() {
        if (!editable.value || smsSubmitting.value) return;
        const account = managedAccount.value;
        if (!account) return;
        const epoch = smsEpoch;
        const sessionId = smsSession.value;
        const code = smsCode.value.trim();
        if (!sessionId) {
          loginError.value = t(props.panel, "panel.accounts.smsSendFirst", "先发送验证码");
          return;
        }
        if (!/^\d{6}$/.test(code)) {
          loginError.value = t(props.panel, "panel.accounts.smsCodeInvalid", "请输入六位短信验证码");
          return;
        }
        if (
          smsSessionUid.value !== account.uid
          || smsSessionPhone.value !== smsPhone.value.trim()
        ) {
          loginError.value = t(
            props.panel,
            "panel.accounts.smsSessionStale",
            "验证码会话已失效，请重新发送",
          );
          return;
        }
        smsSubmitting.value = true;
        loginError.value = "";
        try {
          const saved = await api("POST", "/token/login/submit", {
            sessionId,
            code,
            accountUid: account.uid,
          });
          if (epoch !== smsEpoch || managedUid.value !== account.uid) return;
          updateManagedToken("KuroToken", "");
          await loadAccounts();
          notify(saved.message || t(props.panel, "panel.accounts.loginSuccess", "Token 已获取并保存"));
          resetCredentialLogin();
        } catch (error) {
          if (epoch !== smsEpoch || managedUid.value !== account.uid) return;
          loginError.value = messageOf(error) || t(props.panel, "panel.accounts.loginFailed", "获取 Token 失败");
        } finally {
          if (epoch === smsEpoch) smsSubmitting.value = false;
        }
      }

      async function removeAccount(account) {
        if (!editable.value || manageSaving.value || cookieBusy.value) return;
        const answer = await props.panel.confirm({
          title: t(props.panel, "panel.accounts.deleteTitle", "删除账号"),
          message: t(props.panel, "panel.accounts.deleteConfirm", "删除后该账号的凭据也一并消失，确定吗？"),
          confirmText: t(props.panel, "panel.common.delete", "删除"),
          danger: true,
        });
        // 确认框打开期间页面可能被锁定或已有保存/获取操作开始，确认后要再检查一次。
        if (!answer?.confirmed) return;
        if (!editable.value || manageSaving.value || cookieBusy.value) return;
        manageSaving.value = true;
        try {
          await api("DELETE", `/accounts/${encodeURIComponent(account.uid)}`);
          notify(t(props.panel, "panel.accounts.deleted", "账号已删除"));
          if (managedUid.value === account.uid) closeManage(true);
          await loadAccounts();
          if (tokenAccount.value === account.uid) tokenAccount.value = "";
          if (gachaAccount.value === account.uid) gachaAccount.value = "";
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          manageSaving.value = false;
        }
      }

      async function runSign() {
        if (!editable.value || signing.value) return;
        signing.value = true;
        try {
          const data = await api("POST", "/sign/run", { force: Boolean(forceSign.value) });
          lastResult.value = {
            finishedAt: new Date().toISOString(),
            results: Array.isArray(data.results) ? data.results : [],
          };
          notify(data.message || t(props.panel, "panel.sign.done", "签到完成"));
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          signing.value = false;
        }
      }

      async function queryNotes() {
        notesLoading.value = true;
        notesError.value = "";
        try {
          const data = await api("POST", "/notes/query", {});
          notes.value = Array.isArray(data.data) ? data.data : [];
        } catch (error) {
          notesError.value = messageOf(error);
          notes.value = null;
        } finally {
          notesLoading.value = false;
        }
      }

      async function loadGachaGames() {
        if (feature("gacha") !== "ready") return;
        try {
          const data = await api("GET", "/gacha/games");
          gachaGames.value = Array.isArray(data.games) ? data.games : [];
          if (gachaGames.value.length && !gachaGames.value.includes(gachaGame.value)) {
            gachaGame.value = gachaGames.value[0];
          }
        } catch (error) {
          gachaError.value = messageOf(error);
        }
      }

      async function queryGacha() {
        gachaLoading.value = true;
        gachaError.value = "";
        try {
          gachaData.value = await api("POST", "/gacha/query", {
            game: gachaGame.value,
            playerUid: gachaUid.value.trim(),
            pool: gachaPool.value.trim(),
            page: 1,
            pageSize: 50,
          });
        } catch (error) {
          gachaError.value = messageOf(error);
          gachaData.value = null;
        } finally {
          gachaLoading.value = false;
        }
      }

      async function fetchGacha() {
        if (!editable.value || gachaLoading.value) return;
        if (!gachaAccount.value) return notify(t(props.panel, "panel.gacha.selectAccount", "先选择账号"), true);
        if (!gachaUid.value.trim()) return notify(t(props.panel, "panel.gacha.uidRequired", "先填写游戏 UID"), true);
        gachaLoading.value = true;
        gachaError.value = "";
        try {
          const data = await api("POST", "/gacha/fetch", {
            game: gachaGame.value,
            accountUid: gachaAccount.value,
            playerUid: gachaUid.value.trim(),
            maxPages: 100,
          });
          notify(
            t(props.panel, "panel.gacha.fetchDone", "读取完成：新增 {added} 条，共 {fetched} 条")
              .replace("{added}", String(data.added ?? 0))
              .replace("{fetched}", String(data.fetched ?? 0)),
          );
          await queryGacha();
        } catch (error) {
          gachaError.value = messageOf(error);
        } finally {
          gachaLoading.value = false;
        }
      }

      async function loadTokenStatus() {
        tokenLoading.value = true;
        tokenError.value = "";
        try {
          const data = await api("POST", "/token/status", {});
          tokenRows.value = Array.isArray(data.data) ? data.data : [];
        } catch (error) {
          tokenRows.value = [];
          tokenError.value = messageOf(error);
        } finally {
          tokenLoading.value = false;
        }
      }

      async function refreshToken() {
        if (!editable.value || tokenRefreshing.value) return;
        if (!tokenAccount.value) return notify(t(props.panel, "panel.token.selectAccount", "先选择账号"), true);
        tokenRefreshing.value = true;
        try {
          const data = await api("POST", "/token/refresh", { accountUid: tokenAccount.value });
          notify(data.message || t(props.panel, "panel.token.refreshed", "刷新完成"));
          await Promise.allSettled([loadTokenStatus(), loadAccounts()]);
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          tokenRefreshing.value = false;
        }
      }

      function statusTag(status) {
        if (status === "跳过") {
          return h("span", { class: ["sf-tag", "sf-skip"] }, status);
        }
        if (status === "待验证") {
          return h("span", { class: ["sf-tag", "sf-warn"] }, status);
        }
        const ok = status === "成功" || status === "已签到";
        return h("span", { class: ["sf-tag", ok ? "sf-ok" : "sf-bad"] }, status || t(props.panel, "panel.result.failed", "失败"));
      }

      function resultReason(item) {
        return ((item.details || []).map(detail => detail.reason).filter(Boolean).join("；")) || item.reason || "";
      }

      function formatResultTime(value) {
        if (!value) return "";
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) return String(value);
        return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
      }

      function renderResults() {
        const results = lastResult.value?.results || [];
        if (!results.length) return h("div", { class: "sf-empty" }, t(props.panel, "panel.result.empty", "暂无签到结果"));
        const groups = new Map();
        for (const item of results) {
          const key = item.platform || t(props.panel, "panel.result.ungrouped", "未分组");
          if (!groups.has(key)) groups.set(key, []);
          groups.get(key).push(item);
        }
        return h("div", { class: "sf-result-list" }, [...groups.entries()].map(([platform, items], groupIndex) => {
          const failed = items.filter(item => !["成功", "已签到", "跳过", "待验证"].includes(item.status)).length;
          const pending = items.filter(item => item.status === "待验证").length;
          const skipped = items.filter(item => item.status === "跳过").length;
          const summaryLabel = failed
            ? t(props.panel, "panel.result.groupFailed", "{count} 项失败").replace("{count}", String(failed))
            : pending
              ? t(props.panel, "panel.result.groupPending", "{count} 项待验证").replace("{count}", String(pending))
              : skipped
                ? t(props.panel, "panel.result.groupSkipped", "{count} 项跳过").replace("{count}", String(skipped))
                : t(props.panel, "panel.result.groupOk", "全部成功");
          return h("article", { class: "sf-result-group", key: `${platform}-${groupIndex}` }, [
            h("div", { class: "sf-result-head" }, [
              h("div", { class: "sf-result-title" }, [
                h("strong", { class: "sf-result-game" }, platform),
                h("span", { class: "sf-result-platform" }, `${items.length} ${t(props.panel, "panel.result.count", "条签到结果")}`),
              ]),
              h("span", { class: ["sf-tag", failed ? "sf-bad" : pending ? "sf-warn" : "sf-ok"] }, summaryLabel),
            ]),
            h("div", { class: "sf-result-rows" }, items.map((item, index) => {
              const ok = item.status === "成功" || item.status === "已签到";
              const skipped = item.status === "跳过";
              const pendingRow = item.status === "待验证";
              const reason = resultReason(item);
              return h("div", { class: "sf-result-row", key: index }, [
                h("span", { class: ["sf-result-check", ok ? "sf-check-ok" : skipped ? "sf-check-skip" : pendingRow ? "sf-check-warn" : "sf-check-bad"] }, ok ? "✓" : skipped ? "–" : "!"),
                h("div", { class: "sf-result-main" }, [
                  h("div", { class: "sf-result-row-head" }, [
                    h("strong", { class: "sf-result-row-title" }, item.game || "-"),
                    h("div", { class: "sf-result-row-side" }, [
                      statusTag(item.status),
                      item.reward ? h("span", { class: "sf-result-reward" }, `${t(props.panel, "panel.result.reward", "奖励")} ${item.reward}`) : null,
                    ]),
                  ]),
                  item.account ? h("div", { class: "sf-result-sub" }, item.account) : null,
                  reason ? h("div", { class: "sf-result-reason" }, reason) : null,
                ]),
              ]);
            })),
          ]);
        }));
      }

      function renderAccount(account) {
        const configured = Array.isArray(account.configured) ? account.configured : [];
        const initials = String(account.name || "S").trim().slice(0, 1).toUpperCase();
        const credentialSummary = t(props.panel, "panel.accounts.credentialSummary", "{configured}/{total} 项凭据")
          .replace("{configured}", String(configured.length))
          .replace("{total}", String(credentialFields.value.length));
        const disabledGames = Object.entries(
          account.games && typeof account.games === "object" ? account.games : {},
        )
          .filter(([, enabled]) => enabled === false)
          .map(([key]) => key);
        const mutating = accountMutating.value === account.uid;
        return h("article", { class: "sf-account-card", key: account.uid }, [
          h("div", { class: "sf-account-head" }, [
            h("div", { class: "sf-account-avatar" }, initials),
            h("div", { class: "sf-account-identity" }, [
              h("div", { class: "sf-account-name-line" }, [
                h("span", { class: "sf-account-name" }, account.name || t(props.panel, "panel.accounts.unnamed", "未命名账号")),
                account.enabled ? null : h("span", { class: "sf-tag sf-tag-muted" }, t(props.panel, "panel.accounts.disabled", "已停用")),
              ]),
              h("div", { class: "sf-account-meta" }, [
                h("span", {}, `${t(props.panel, "panel.accounts.lastSigned", "最近签到")} ${account.lastSignedOn || t(props.panel, "panel.accounts.never", "从未")}`),
                h("span", { class: "sf-meta-dot" }),
                h("span", {}, credentialSummary),
              ]),
            ]),
            editable.value ? h("div", { class: "sf-account-actions" }, [
              disabledGames.length
                ? h("button", {
                    class: "sf-btn sf-btn-ghost",
                    type: "button",
                    title: t(props.panel, "panel.accounts.restoreGamesHint", "旧版本关闭的游戏会重新参与签到"),
                    disabled: mutating || accountCreating.value,
                    onClick: () => restoreGames(account),
                  }, t(props.panel, "panel.accounts.restoreGames", "恢复全部游戏"))
                : null,
              account.enabled
                ? null
                : h("button", {
                    class: "sf-btn sf-btn-ghost",
                    type: "button",
                    disabled: mutating || accountCreating.value,
                    onClick: () => enableAccount(account),
                  }, t(props.panel, "panel.accounts.enable", "启用账号")),
              h("button", { class: "sf-btn sf-btn-ghost", type: "button", onClick: () => openManage(account) }, t(props.panel, "panel.accounts.manage", "填入凭证")),
            ]) : null,
          ]),
          h("div", { class: "sf-account-badges" }, [
            ...prioritizeConfiguredFields(credentialFields.value, configured).map(item =>
              h("span", { class: ["sf-tag", configured.includes(item.field) ? "sf-ok" : "sf-tag-muted"], key: item.field }, [
                h("span", { class: "sf-dot" }),
                labelFor(item.field),
              ])
            ),
            disabledGames.length
              ? h("span", { class: "sf-tag sf-tag-muted" }, t(props.panel, "panel.accounts.disabledGamesCount", "{count} 个游戏关闭").replace("{count}", String(disabledGames.length)))
              : null,
            account.coinBlockedOn
              ? h("span", { class: "sf-tag sf-warn" }, t(props.panel, "panel.accounts.coinBlockedBadge", "米游币待验证"))
              : null,
          ]),
        ]);
      }

      function renderManageDrawer() {
        const account = managedAccount.value;
        const draft = managedDraft.value;
        if (!account || !draft) return null;
        const configured = new Set(account.configured || []);
        const total = credentialFields.value.length;
        const countText = t(props.panel, "panel.accounts.configuredCount", "{count}/{total} 已配置")
          .replace("{count}", String(managedConfiguredCount.value))
          .replace("{total}", String(total));
        return h("div", { class: "sf-drawer-mask", onClick: () => closeManage() }, [
          h("aside", {
            class: "sf-drawer",
            role: "dialog",
            "aria-modal": "true",
            "aria-label": t(props.panel, "panel.accounts.manage", "填入凭证"),
            onClick: event => event.stopPropagation(),
          }, [
            h("header", { class: "sf-drawer-head" }, [
              h("div", {}, [
                h("span", { class: "sf-eyebrow" }, "ACCOUNT"),
                h("h3", { class: "sf-drawer-title" }, t(props.panel, "panel.accounts.manage", "填入凭证")),
                h("p", { class: "sf-drawer-sub" }, account.name || t(props.panel, "panel.accounts.unnamed", "未命名账号")),
              ]),
              h("button", {
                class: "sf-drawer-close",
                type: "button",
                "aria-label": t(props.panel, "panel.common.cancel", "取消"),
                disabled: manageSaving.value,
                onClick: () => closeManage(),
              }, "×"),
            ]),
            h("div", { class: "sf-drawer-body" }, [
              h("label", { class: "sf-field" }, [
                h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.accountName", "账号名称")),
                h("input", {
                  class: "sf-input",
                  value: draft.name,
                  maxlength: 40,
                  disabled: !editable.value || drawerBusy.value,
                  onInput: event => updateManagedField("name", event.target.value),
                }),
              ]),
              h("section", { class: "sf-drawer-section" }, [
                h("div", { class: "sf-drawer-section-head" }, [
                  h("strong", {}, t(props.panel, "panel.accounts.credentialsSection", "平台凭据")),
                  h("span", { class: "sf-muted sf-small" }, countText),
                ]),
                ...orderedCredentialFields().map(item => {
                  const loginKind = credentialLoginKind(item.field);
                  return h("div", { class: "sf-field", key: item.field }, [
                    h("div", { class: "sf-field-head" }, [
                      h("span", { class: "sf-field-label" }, labelFor(item.field)),
                      h("div", { class: "sf-field-actions" }, [
                        loginKind
                          ? h("button", {
                              class: "sf-login-link",
                              type: "button",
                              disabled: !editable.value || drawerBusy.value,
                              onClick: () => openCredentialLogin(item.field),
                            }, [
                              loginKind === "qr" ? h("span", { class: "sf-login-icon", innerHTML: LOGIN_ICONS.qr }) : null,
                              credentialLoginLabel(item.field),
                            ])
                          : h("span", { class: "sf-login-manual" }, credentialLoginLabel(item.field)),
                        cookieActionAvailable(item.field)
                          ? h("button", {
                              class: "sf-login-link sf-cookie-link",
                              type: "button",
                              disabled: !editable.value || drawerBusy.value || cookieBusy.value === item.field,
                              onClick: () => acquireCookie(item.field),
                            }, cookieBusy.value === item.field
                              ? t(props.panel, "panel.accounts.cookieFetching", "获取中…")
                              : t(props.panel, "panel.accounts.cookieAcquire", "获取 Cookie"))
                          : null,
                      ]),
                    ]),
                    h("div", { class: "sf-token-input-wrap" }, [
                      h("input", {
                        class: "sf-input",
                        type: revealedTokens.value[item.field] ? "text" : "password",
                        "aria-label": labelFor(item.field),
                        value: draft.tokens?.[item.field] || "",
                        placeholder: configured.has(item.field)
                          ? t(props.panel, "panel.accounts.keepBlank", "已配置，留空不修改")
                          : t(props.panel, "panel.accounts.tokenPlaceholder", "粘贴凭据"),
                        disabled: !editable.value || drawerBusy.value,
                        onInput: event => updateManagedToken(item.field, event.target.value),
                      }),
                      h("button", {
                        class: "sf-token-eye",
                        type: "button",
                        title: revealedTokens.value[item.field]
                          ? t(props.panel, "panel.accounts.hideCredential", "隐藏凭据")
                          : t(props.panel, "panel.accounts.showCredential", "显示凭据"),
                        disabled: !editable.value || drawerBusy.value,
                        innerHTML: revealedTokens.value[item.field] ? LOGIN_ICONS.eyeOff : LOGIN_ICONS.eye,
                        onClick: () => toggleTokenVisibility(item.field),
                      }),
                    ]),
                  ]);
                }),
              ]),
              account.coinBlockedOn
                ? h("section", { class: "sf-drawer-section" }, [
                    h("div", { class: "sf-drawer-section-head" }, [
                      h("strong", {}, t(props.panel, "panel.accounts.coinBlockedTitle", "米游币签到待验证")),
                      h("span", { class: "sf-muted sf-small" }, account.coinBlockedOn),
                    ]),
                    h("p", { class: "sf-muted sf-small" }, t(props.panel, "panel.accounts.coinBlockedHint", "今日讨论区签到触发了人机验证。请到米游社 App 完成一次社区签到/验证，然后点击下方按钮清除标记；回到工作台后点「立即签到」，需要重签时先勾选「强制重签」。")),
                    h("button", {
                      class: "sf-btn sf-primary",
                      type: "button",
                      disabled: !editable.value || drawerBusy.value,
                      onClick: () => clearCoinBlocked(account),
                    }, t(props.panel, "panel.accounts.coinBlockedClear", "已完成验证，清除标记")),
                  ])
                : null,
              h("details", { class: "sf-drawer-section sf-advanced" }, [
                h("summary", { class: "sf-advanced-summary" }, [
                  h("strong", {}, t(props.panel, "panel.accounts.deviceSection", "设备信息")),
                  h("span", { class: "sf-muted sf-small" }, t(props.panel, "panel.accounts.deviceHint", "选填，留空不修改")),
                ]),
                h("label", { class: "sf-field" }, [
                  h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.deviceId", "米游社设备 ID")),
                  h("input", {
                    class: "sf-input",
                    value: draft.deviceId,
                    disabled: !editable.value || drawerBusy.value,
                    onInput: event => updateManagedField("deviceId", event.target.value),
                  }),
                ]),
                h("label", { class: "sf-field" }, [
                  h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.deviceFp", "米游社设备指纹")),
                  h("input", {
                    class: "sf-input",
                    value: draft.deviceFp,
                    disabled: !editable.value || drawerBusy.value,
                    onInput: event => updateManagedField("deviceFp", event.target.value),
                  }),
                ]),
              ]),
              h("div", { class: "sf-drawer-note" }, [
                h("span", { class: "sf-drawer-note-icon" }, "!"),
                h("div", {}, [
                  h("strong", { class: "sf-drawer-note-title" }, t(props.panel, "panel.accounts.disclaimerTitle", "账密获取 Token 免责声明")),
                  h("p", {}, t(props.panel, "panel.accounts.disclaimerBody", "登录凭据（Token / Cookie）仅保存在本机，用于向对应游戏社区发起签到与便笺查询，不会上传到任何第三方服务。账密登录输入的账号密码只用于本次换取 Token，不会保存。账密登录属于社区非官方渠道，可能出现凭据失效或触发风控，请自行评估后使用。")),
                ]),
              ]),
            ]),
            h("footer", { class: "sf-drawer-foot" }, [
              h("button", {
                class: "sf-btn sf-btn-danger-ghost",
                type: "button",
                disabled: !editable.value || drawerBusy.value,
                onClick: () => removeAccount(account),
              }, t(props.panel, "panel.common.delete", "删除")),
              h("div", { class: "sf-drawer-foot-actions" }, [
                h("button", { class: "sf-btn", type: "button", disabled: manageSaving.value, onClick: () => closeManage() }, t(props.panel, "panel.common.cancel", "取消")),
                h("button", { class: "sf-btn sf-primary", type: "button", disabled: !editable.value || drawerBusy.value, onClick: saveManagedAccount },
                  manageSaving.value ? t(props.panel, "panel.common.saving", "保存中…") : cookieBusy.value ? t(props.panel, "panel.accounts.cookieFetching", "获取中…") : t(props.panel, "panel.common.save", "保存")),
              ]),
            ]),
          ]),
        ]);
      }

      function renderQrLogin() {
        const status = qrStatus.value;
        const qrAvailable = Boolean(QRCode);
        const showQr = qrUrl.value && status !== "error" && status !== "expired";
        return h("div", { class: "sf-qr-login" }, [
          h("div", { class: "sf-qr-frame" }, [
            showQr
              ? (qrAvailable
                  ? h(QRCode, { value: qrUrl.value, size: 220, bordered: false })
                  : h("div", { class: "sf-qr-fallback" }, [
                      h("p", {}, t(props.panel, "panel.accounts.qrUnavailable", "当前环境无法显示二维码，请点击下方链接完成登录。")),
                      h("a", {
                        class: "sf-btn sf-primary",
                        href: qrUrl.value,
                        target: "_blank",
                        rel: "noopener noreferrer",
                      }, t(props.panel, "panel.accounts.qrOpenLink", "打开登录链接")),
                    ]))
              : h("div", { class: "sf-qr-placeholder" },
                  qrLoading.value
                    ? t(props.panel, "panel.accounts.qrGenerating", "正在生成二维码…")
                    : status === "expired"
                      ? t(props.panel, "panel.accounts.qrExpired", "二维码已失效，请重新获取")
                      : t(props.panel, "panel.accounts.qrFailed", "二维码获取失败")),
          ]),
          h("div", { class: ["sf-login-status", `sf-login-status-${status}`] }, qrStatusText.value),
          h("p", { class: "sf-login-hint" }, showQr && !qrAvailable
            ? t(props.panel, "panel.accounts.qrUnavailable", "当前环境无法显示二维码，请点击下方链接完成登录。")
            : t(props.panel, "panel.accounts.qrHint", "使用对应社区 App 扫码，并在手机上确认登录。")),
          status === "expired" || status === "error"
            ? h("button", {
                class: "sf-btn sf-primary",
                type: "button",
                disabled: qrLoading.value || qrSaving.value,
                onClick: retryQrLogin,
              }, t(props.panel, "panel.accounts.qrRetry", "重新获取"))
            : null,
          h("div", { class: "sf-login-actions" }, [
            h("button", {
              class: "sf-btn",
              type: "button",
              disabled: qrSaving.value,
              onClick: resetCredentialLogin,
            }, t(props.panel, "panel.common.cancel", "取消")),
          ]),
        ]);
      }

      function renderPasswordLogin() {
        return h("div", { class: "sf-login-form" }, [
          h("p", { class: "sf-login-hint" }, t(props.panel, "panel.accounts.passwordHint", "账号密码只用于本次换取 Token，不会保存密码。")),
          h("label", { class: "sf-field" }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.passwordPhone", "手机号 / 账号")),
            h("input", {
              class: "sf-input",
              value: passwordPhone.value,
              autocomplete: "username",
              disabled: passwordLoading.value,
              onInput: event => { passwordPhone.value = event.target.value; },
            }),
          ]),
          h("label", { class: "sf-field" }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.passwordValue", "密码")),
            h("input", {
              class: "sf-input",
              type: "password",
              value: passwordValue.value,
              autocomplete: "current-password",
              disabled: passwordLoading.value,
              onInput: event => { passwordValue.value = event.target.value; },
            }),
          ]),
          loginError.value ? h("div", { class: "sf-login-error" }, loginError.value) : null,
          h("div", { class: "sf-login-actions" }, [
            h("button", {
              class: "sf-btn",
              type: "button",
              disabled: passwordLoading.value,
              onClick: resetCredentialLogin,
            }, t(props.panel, "panel.common.cancel", "取消")),
            h("button", {
              class: "sf-btn sf-primary",
              type: "button",
              disabled: passwordLoading.value || !passwordPhone.value.trim() || !passwordValue.value,
              onClick: submitPasswordLogin,
            }, passwordLoading.value
              ? t(props.panel, "panel.accounts.loggingIn", "登录中…")
              : t(props.panel, "panel.accounts.passwordSubmit", "登录并保存")),
          ]),
        ]);
      }

      function renderSmsLogin() {
        const phone = smsPhone.value.trim();
        const phoneValid = /^1[3-9]\d{9}$/.test(phone);
        const codeValid = /^\d{6}$/.test(smsCode.value.trim());
        const sessionReady = Boolean(
          smsSession.value
          && smsSessionUid.value === managedUid.value
          && smsSessionPhone.value === phone
        );
        return h("div", { class: "sf-login-form" }, [
          h("p", { class: "sf-login-hint" }, t(props.panel, "panel.accounts.smsHint", "先发送验证码，再输入收到的六位验证码。")),
          h("div", { class: "sf-field" }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.smsPhone", "手机号")),
            h("div", { class: "sf-sms-row" }, [
              h("input", {
                class: "sf-input",
                "aria-label": t(props.panel, "panel.accounts.smsPhone", "手机号"),
                value: smsPhone.value,
                maxlength: 11,
                inputmode: "numeric",
                disabled: smsSending.value || smsSubmitting.value,
                onInput: event => updateSmsPhone(event.target.value),
              }),
              h("button", {
                class: "sf-btn",
                type: "button",
                disabled: !phoneValid || smsSending.value || smsSubmitting.value,
                onClick: sendSmsLoginCode,
              }, smsSending.value
                ? t(props.panel, "panel.accounts.smsSending", "发送中…")
                : sessionReady
                  ? t(props.panel, "panel.accounts.smsResend", "重新发送")
                  : t(props.panel, "panel.accounts.smsSend", "发送验证码")),
            ]),
          ]),
          h("label", { class: "sf-field" }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.smsCode", "短信验证码")),
            h("input", {
              class: "sf-input",
              "aria-label": t(props.panel, "panel.accounts.smsCode", "短信验证码"),
              value: smsCode.value,
              maxlength: 6,
              inputmode: "numeric",
              disabled: smsSending.value || smsSubmitting.value,
              onInput: event => { smsCode.value = event.target.value; },
            }),
          ]),
          smsNotice.value ? h("div", { class: "sf-login-note" }, smsNotice.value) : null,
          loginError.value ? h("div", { class: "sf-login-error" }, loginError.value) : null,
          h("div", { class: "sf-login-actions" }, [
            h("button", {
              class: "sf-btn",
              type: "button",
              disabled: smsSubmitting.value,
              onClick: resetCredentialLogin,
            }, t(props.panel, "panel.common.cancel", "取消")),
            h("button", {
              class: "sf-btn sf-primary",
              type: "button",
              disabled: !codeValid || !sessionReady || smsSubmitting.value,
              onClick: submitSmsLogin,
            }, smsSubmitting.value
              ? t(props.panel, "panel.accounts.loggingIn", "登录中…")
              : t(props.panel, "panel.accounts.smsSubmit", "提交并保存")),
          ]),
        ]);
      }

      function renderCredentialLogin() {
        const login = manageLogin.value;
        if (!login) return null;
        const title = login.kind === "qr"
          ? t(props.panel, "panel.accounts.qrTitle", "扫码获取 Token")
          : login.kind === "password"
            ? t(props.panel, "panel.accounts.passwordTitle", "账密获取 Token")
            : t(props.panel, "panel.accounts.smsTitle", "短信获取 Token");
        return h("div", {
          class: "sf-login-mask",
          onClick: () => {
            if (!qrSaving.value && !passwordLoading.value && !smsSubmitting.value) resetCredentialLogin();
          },
        }, [
          h("section", {
            class: "sf-login-dialog",
            role: "dialog",
            "aria-modal": "true",
            "aria-label": title,
            onClick: event => event.stopPropagation(),
          }, [
            h("header", { class: "sf-login-head" }, [
              h("div", {}, [
                h("span", { class: "sf-eyebrow" }, "TOKEN"),
                h("h3", { class: "sf-login-title" }, title),
                h("p", { class: "sf-login-sub" }, `${labelFor(login.field)} · ${t(props.panel, "panel.accounts.loginSub", "获取并写回当前账号")}`),
              ]),
              h("button", {
                class: "sf-drawer-close",
                type: "button",
                disabled: qrSaving.value || passwordLoading.value || smsSubmitting.value,
                onClick: resetCredentialLogin,
              }, "×"),
            ]),
            h("div", { class: "sf-login-body" },
              login.kind === "qr"
                ? renderQrLogin()
                : login.kind === "password"
                  ? renderPasswordLogin()
                  : renderSmsLogin()),
          ]),
        ]);
      }

      function renderSettingSwitch(field, title, desc) {
        const settings = signSettings.value;
        const checked = Boolean(settings?.[field]);
        return h("div", { class: "sf-setting" }, [
          h("div", { class: "sf-setting-copy" }, [
            h("span", { class: "sf-setting-title" }, title),
            desc ? h("span", { class: "sf-setting-desc" }, desc) : null,
          ]),
          h("label", { class: "sf-switch" }, [
            h("input", {
              type: "checkbox",
              checked,
              disabled: !editable.value,
              "aria-label": title,
              onChange: event => setSignSetting(field, event.target.checked),
            }),
            h("span", { class: "sf-switch-track" }),
          ]),
        ]);
      }

      function renderSettingsCard() {
        const settings = signSettings.value;
        let body;
        if (signSettingsError.value) {
          body = h("div", { class: "sf-alert" }, [
            h("span", {}, `${t(props.panel, "panel.settings.failed", "签到设置读取失败")}：${signSettingsError.value}`),
            h("button", { class: "sf-btn", type: "button", onClick: loadSignSettings }, t(props.panel, "panel.common.retry", "重试")),
          ]);
        } else if (!settings) {
          body = h("div", { class: "sf-empty" }, t(props.panel, "panel.common.loading", "加载中…"));
        } else {
          body = h("div", { class: "sf-settings-form" }, [
            h("div", { class: "sf-setting-grid" }, [
              renderSettingSwitch(
                "enabled",
                t(props.panel, "panel.settings.enabled", "启用游戏社区"),
                t(props.panel, "panel.settings.enabledHint", "关闭后不再自动签到，账号和凭据仍会保留"),
              ),
              h("label", { class: "sf-setting" }, [
                h("span", { class: "sf-setting-copy" }, [
                  h("span", { class: "sf-setting-title" }, t(props.panel, "panel.settings.time", "签到时间")),
                  h("span", { class: "sf-setting-desc" }, t(props.panel, "panel.settings.timeHint", "每天在这个时间自动签到")),
                ]),
                h("input", {
                  class: "sf-input sf-time-input",
                  type: "time",
                  value: String(settings.time || "08:00"),
                  disabled: !editable.value,
                  onInput: event => setSignSetting("time", event.target.value),
                }),
              ]),
              h("div", { class: "sf-setting sf-setting-fallback" }, [
                h("span", { class: "sf-setting-copy" }, [
                  h("span", { class: "sf-setting-title" }, t(props.panel, "panel.settings.fallback", "兜底时间")),
                  h("span", { class: "sf-setting-desc" }, t(props.panel, "panel.settings.fallbackHint", "到点仍有账号未签到时补跑一轮")),
                ]),
                h("div", { class: "sf-setting-controls" }, [
                  h("label", { class: "sf-switch" }, [
                    h("input", {
                      type: "checkbox",
                      checked: Boolean(settings.fallbackEnabled),
                      disabled: !editable.value,
                      "aria-label": t(props.panel, "panel.settings.fallback", "兜底时间"),
                      onChange: event => setSignSetting("fallbackEnabled", event.target.checked),
                    }),
                    h("span", { class: "sf-switch-track" }),
                  ]),
                  settings.fallbackEnabled ? h("input", {
                    class: "sf-input sf-time-input",
                    type: "time",
                    value: String(settings.fallbackTime || "22:00"),
                    disabled: !editable.value,
                    "aria-label": t(props.panel, "panel.settings.fallbackTime", "兜底时间点"),
                    onInput: event => setSignSetting("fallbackTime", event.target.value),
                  }) : null,
                ]),
              ]),
            ]),
            signSettingsSaveError.value ? h("div", { class: "sf-alert" }, [
              h("span", {}, `${t(props.panel, "panel.settings.saveFailed", "保存失败")}：${signSettingsSaveError.value}`),
              h("button", { class: "sf-btn", type: "button", disabled: signSettingsSaving.value, onClick: saveSignSettings }, t(props.panel, "panel.common.retry", "重试")),
            ]) : null,
            settings ? h("div", { class: "sf-settings-foot" }, [
              h("span", { class: "sf-muted sf-small" }, t(props.panel, "panel.settings.hint", "修改后自动保存；完成后通知与启动后补跑默认开启。")),
              h("span", {
                class: ["sf-settings-state", (signSettingsTimeError.value || signSettingsFallbackError.value || signSettingsSaveError.value) ? "is-bad" : ""],
                role: "status",
              }, signSettingsSaving.value
                ? t(props.panel, "panel.common.saving", "保存中…")
                : signSettingsTimeError.value
                  ? signSettingsTimeError.value
                  : signSettingsFallbackError.value
                    ? signSettingsFallbackError.value
                    : signSettingsSaveError.value
                      ? t(props.panel, "panel.settings.saveFailed", "保存失败")
                      : signSettingsDirty.value
                        ? t(props.panel, "panel.common.saving", "保存中…")
                        : t(props.panel, "panel.settings.autoSaved", "已自动保存")),
            ]) : null,
          ]);
        }
        return h("section", { class: "sf-card sf-settings-card" }, [
          h("div", { class: "sf-section-head" }, [
            h("div", {}, [
              h("span", { class: "sf-eyebrow" }, "SIGN SCHEDULE"),
              h("h3", { class: "sf-card-title" }, t(props.panel, "panel.config.title", "签到设置")),
            ]),
            settings
              ? h("span", { class: "sf-pill" }, settings.enabled ? t(props.panel, "panel.config.badge", "自动运行") : t(props.panel, "panel.settings.badgeOff", "已暂停"))
              : null,
          ]),
          body,
        ]);
      }

      function renderResultsTab() {
        const finishedAt = formatResultTime(lastResult.value?.finishedAt);
        return h("div", { class: "sf-stack" }, [
          h("div", { class: "sf-result-summary" }, [
            h("span", { class: "sf-summary-chip" }, `${t(props.panel, "panel.sign.total", "结果")} ${resultSummary.value.total}`),
            h("span", { class: "sf-summary-chip sf-summary-ok" }, `${t(props.panel, "panel.sign.ok", "成功")} ${resultSummary.value.ok}`),
            resultSummary.value.skipped
              ? h("span", { class: "sf-summary-chip sf-summary-skip" }, `${t(props.panel, "panel.sign.skipped", "跳过")} ${resultSummary.value.skipped}`)
              : null,
            resultSummary.value.pending
              ? h("span", { class: "sf-summary-chip sf-summary-warn" }, `${t(props.panel, "panel.sign.pending", "待验证")} ${resultSummary.value.pending}`)
              : null,
            h("span", { class: "sf-summary-chip sf-summary-bad" }, `${t(props.panel, "panel.sign.failed", "失败")} ${resultSummary.value.failed}`),
            finishedAt ? h("span", { class: "sf-summary-time" }, `${t(props.panel, "panel.result.executedAt", "执行于")} ${finishedAt}`) : null,
          ]),
          renderResults(),
        ]);
      }

      function renderActivityTabs() {
        const tabs = [{ key: "results", label: t(props.panel, "panel.tabs.results", "签到结果") }];
        if (feature("notes") === "ready") tabs.push({ key: "notes", label: t(props.panel, "panel.tabs.notes", "日常便笺") });
        if (feature("gacha") === "ready") tabs.push({ key: "gacha", label: t(props.panel, "panel.tabs.gacha", "抽卡记录") });
        if (feature("token") === "ready") tabs.push({ key: "token", label: t(props.panel, "panel.tabs.token", "凭据维护") });
        const active = tabs.some(item => item.key === activeTab.value) ? activeTab.value : "results";
        const content = active === "notes"
          ? renderNotesTab()
          : active === "gacha"
            ? renderGachaTab()
            : active === "token"
              ? renderTokenTab()
              : renderResultsTab();
        const focusTab = key => {
          if (typeof document === "undefined") return;
          const node = document.getElementById(`sf-tab-${key}`);
          if (node) node.focus();
        };
        const onTabKeydown = (event, index) => {
          if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
          event.preventDefault();
          const step = event.key === "ArrowRight" ? 1 : -1;
          const next = tabs[(index + step + tabs.length) % tabs.length];
          activeTab.value = next.key;
          focusTab(next.key);
        };
        return h("section", { class: "sf-card sf-activity-card" }, [
          h("div", { class: "sf-tabs", role: "tablist" }, tabs.map((item, index) =>
            h("button", {
              type: "button",
              key: item.key,
              id: `sf-tab-${item.key}`,
              role: "tab",
              "aria-selected": item.key === active,
              "aria-controls": "sf-tabpanel",
              tabindex: item.key === active ? 0 : -1,
              class: ["sf-tab", item.key === active ? "is-active" : ""],
              onClick: () => { activeTab.value = item.key; },
              onKeydown: event => onTabKeydown(event, index),
            }, item.label)
          )),
          h("div", {
            class: "sf-tab-body",
            id: "sf-tabpanel",
            role: "tabpanel",
            "aria-labelledby": `sf-tab-${active}`,
          }, content),
        ]);
      }

      function renderWorkbench() {
        return h("div", { class: "sf-stack" }, [
          renderSettingsCard(),
          h("section", { class: "sf-card sf-accounts-card" }, [
            h("div", { class: "sf-section-head sf-accounts-head" }, [
              h("div", {}, [
                h("span", { class: "sf-eyebrow" }, "COMMUNITY ACCOUNTS"),
                h("h3", { class: "sf-card-title" }, t(props.panel, "panel.accounts.title", "社区账号")),
                h("p", { class: "sf-section-desc" }, t(props.panel, "panel.accounts.desc", "每个账号独立保存社区凭据与签到状态。")),
              ]),
              editable.value ? h("div", { class: "sf-sign-actions" }, [
                h("label", { class: "sf-check sf-force-inline" }, [
                  h("input", {
                    type: "checkbox",
                    checked: forceSign.value,
                    onChange: event => { forceSign.value = event.target.checked; },
                  }),
                  h("span", {}, t(props.panel, "panel.sign.force", "强制重签")),
                ]),
                h("button", { class: "sf-btn sf-primary", type: "button", disabled: signing.value, onClick: runSign },
                  signing.value ? t(props.panel, "panel.sign.running", "签到中…") : t(props.panel, "panel.sign.run", "立即签到")),
              ]) : null,
            ]),
            editable.value ? h("div", { class: "sf-create-row" }, [
              h("input", {
                class: "sf-input sf-new-name",
                value: newName.value,
                placeholder: t(props.panel, "panel.accounts.newPlaceholder", "新账号名称"),
                onInput: event => { newName.value = event.target.value; },
              }),
              h("button", { class: "sf-btn", type: "button", disabled: accountCreating.value, onClick: createAccount }, accountCreating.value ? t(props.panel, "panel.common.saving", "保存中…") : t(props.panel, "panel.accounts.create", "新建账号")),
            ]) : null,
            accountsError.value ? h("div", { class: "sf-alert" }, accountsError.value) : null,
            accounts.value.length
              ? h("div", { class: "sf-account-list" }, accounts.value.map(renderAccount))
              : accountsError.value
                ? null
                : h("div", { class: "sf-empty sf-empty-card" }, editable.value
                    ? t(props.panel, "panel.accounts.empty", "还没有账号，先新建一个。")
                    : t(props.panel, "panel.accounts.emptyReadonly", "还没有账号；当前页面只读，无法新建。")),
          ]),
          renderActivityTabs(),
        ]);
      }

      function renderNotesTab() {
        if (feature("notes") !== "ready") {
          return h("div", { class: "sf-empty" }, t(props.panel, "panel.notes.unavailable", "日常便笺插件未启用"));
        }
        return h("div", { class: "sf-stack" }, [
          h("div", { class: "sf-row" }, [
            h("div", { class: "sf-card-title" }, t(props.panel, "panel.notes.title", "日常便笺")),
            h("span", { class: "sf-grow" }),
            h("button", { class: "sf-btn", type: "button", disabled: notesLoading.value, onClick: queryNotes }, notesLoading.value ? t(props.panel, "panel.common.loading", "加载中…") : t(props.panel, "panel.notes.query", "查询便笺")),
          ]),
          notesError.value ? h("div", { class: "sf-alert" }, notesError.value) : null,
          notes.value === null ? h("div", { class: "sf-empty" }, t(props.panel, "panel.notes.hint", "点击查询读取当前账号的日常便笺。")) :
            notes.value.length === 0 ? h("div", { class: "sf-empty" }, t(props.panel, "panel.notes.empty", "没有查询到便笺。")) :
            notes.value.map((note, index) => h("div", { class: "sf-note-row", key: index }, [
              h("div", { class: "sf-card-title" }, `${note.game || note.gameName || t(props.panel, "panel.notes.title", "日常便笺")} ${note.account || note.name || ""}`),
              h("div", { class: "sf-tags" }, (note.tasks || []).map((task, taskIndex) => h("span", {
                class: ["sf-tag", task.status === "完成" || task.done ? "sf-ok" : ""],
                key: taskIndex,
              }, `${task.name || task.title || "任务"} ${task.status ?? task.progress ?? ""}`))),
              h("div", { class: "sf-tags" }, (note.resources || []).map((resource, resourceIndex) => h("span", {
                class: "sf-tag sf-warn",
                key: resourceIndex,
              }, `${resource.name || ""}：${resource.value ?? ""}`))),
            ])),
        ]);
      }

      function renderGachaTab() {
        if (feature("gacha") !== "ready") {
          return h("div", { class: "sf-empty" }, t(props.panel, "panel.gacha.unavailable", "抽卡记录插件未启用"));
        }
        return h("div", { class: "sf-stack" }, [
          h("div", { class: "sf-row sf-wrap" }, [
            h("div", { class: "sf-card-title" }, t(props.panel, "panel.gacha.title", "抽卡记录")),
            h("select", { class: "sf-input sf-select", "aria-label": t(props.panel, "panel.gacha.game", "游戏"), value: gachaGame.value, onChange: event => { gachaGame.value = event.target.value; } },
              gachaGames.value.map(game => h("option", { value: game, key: game }, GAME_LABELS[game] || game))),
            h("input", { class: "sf-input", value: gachaUid.value, placeholder: t(props.panel, "panel.gacha.playerUid", "游戏 UID"), onInput: event => { gachaUid.value = event.target.value; } }),
            h("input", { class: "sf-input", value: gachaPool.value, placeholder: t(props.panel, "panel.gacha.pool", "卡池（可留空）"), onInput: event => { gachaPool.value = event.target.value; } }),
            h("button", { class: "sf-btn", type: "button", disabled: gachaLoading.value, onClick: queryGacha }, t(props.panel, "panel.gacha.query", "查询")),
          ]),
          h("div", { class: "sf-row sf-wrap" }, [
            h("select", { class: "sf-input sf-select", "aria-label": t(props.panel, "panel.gacha.selectAccount", "选择账号"), value: gachaAccount.value, disabled: !editable.value, onChange: event => { gachaAccount.value = event.target.value; } }, [
              h("option", { value: "" }, t(props.panel, "panel.gacha.selectAccount", "选择账号")),
              ...accounts.value.map(account => h("option", { value: account.uid, key: account.uid }, account.name)),
            ]),
            h("button", { class: "sf-btn", type: "button", disabled: !editable.value || gachaLoading.value, onClick: fetchGacha }, t(props.panel, "panel.gacha.fetch", "从账号读取记录")),
          ]),
          gachaError.value ? h("div", { class: "sf-alert" }, gachaError.value) : null,
          gachaData.value ? h("div", { class: "sf-card" }, [
            h("div", { class: "sf-muted" }, t(props.panel, "panel.gacha.summary", "共 {total} 条 · 角色 {players} 个 · 卡池 {pools} 个")
              .replace("{total}", String(gachaData.value.total ?? 0))
              .replace("{players}", String((gachaData.value.players || []).length))
              .replace("{pools}", String((gachaData.value.pools || []).length))),
            h("div", { class: "sf-tags" }, (gachaData.value.pools || []).map((pool, index) =>
              h("span", { class: "sf-tag", key: index }, `${pool.name || pool.pool || ""} · ${pool.total ?? 0} 条 · 距上次六星 ${pool.pity ?? "-"}`))),
            h("div", { class: "sf-table-wrap" }, [
              h("table", { class: "sf-table" }, [
                h("thead", {}, [h("tr", {}, ["time", "poolName", "rarity", "name"].map(key => h("th", { key }, t(props.panel, `panel.gacha.${key}`, key))))]),
                h("tbody", {}, (gachaData.value.data || []).map((record, index) => h("tr", { key: index }, [
                  h("td", { class: "sf-muted" }, record.time || record.gachaTs || ""),
                  h("td", {}, record.pool || record.poolName || ""),
                  h("td", {}, record.rarity ?? ""),
                  h("td", {}, record.name || record.charName || ""),
                ]))),
              ]),
            ]),
          ]) : null,
        ]);
      }

      function renderTokenTab() {
        if (feature("token") !== "ready") {
          return h("div", { class: "sf-empty" }, t(props.panel, "panel.token.unavailable", "Token 插件未启用"));
        }
        return h("div", { class: "sf-stack" }, [
          h("div", { class: "sf-row sf-wrap" }, [
            h("div", { class: "sf-card-title" }, t(props.panel, "panel.token.title", "凭据维护")),
            h("button", { class: "sf-btn", type: "button", disabled: tokenLoading.value, onClick: loadTokenStatus }, t(props.panel, "panel.token.status", "盘点状态")),
            h("select", { class: "sf-input sf-select", "aria-label": t(props.panel, "panel.token.selectAccount", "选择账号"), value: tokenAccount.value, disabled: !editable.value, onChange: event => { tokenAccount.value = event.target.value; } }, [
              h("option", { value: "" }, t(props.panel, "panel.token.selectAccount", "选择账号")),
              ...accounts.value.map(account => h("option", { value: account.uid, key: account.uid }, account.name)),
            ]),
            h("button", { class: "sf-btn", type: "button", disabled: !editable.value || tokenRefreshing.value, onClick: refreshToken }, t(props.panel, "panel.token.refresh", "刷新凭据")),
          ]),
          tokenError.value ? h("div", { class: "sf-alert" }, tokenError.value) : null,
          tokenRows.value.length ? h("div", { class: "sf-table-wrap" }, [
            h("table", { class: "sf-table" }, [
              h("thead", {}, [h("tr", {}, [
                h("th", { scope: "col" }, t(props.panel, "panel.token.account", "账号")),
                h("th", { scope: "col" }, t(props.panel, "panel.token.fields", "凭据")),
              ])]),
              h("tbody", {}, tokenRows.value.map((row, index) => h("tr", { key: index }, [
                h("td", {}, row.name || row.account || row.uid || ""),
                h("td", {}, (row.fields || row.items || []).map(field => {
                  const name = field.field || field.name || field;
                  const ok = field.configured ?? field.valid ?? true;
                  return h("span", { class: ["sf-tag", ok ? "sf-ok" : "sf-bad"], key: name }, labelFor(name));
                })),
              ]))),
            ]),
          ]) : h("div", { class: "sf-empty" }, t(props.panel, "panel.token.empty", "暂无凭据状态，点击盘点。")),
        ]);
      }

      function trapModalFocus(event, container) {
        if (!container || typeof document === "undefined") return;
        const nodes = Array.from(container.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        )).filter(node => node.offsetParent !== null);
        if (!nodes.length) return;
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }

      function handleKeydown(event) {
        if (event.key === "Tab") {
          const container = document.querySelector(".sf-login-dialog") || document.querySelector(".sf-drawer");
          if (container) trapModalFocus(event, container);
          return;
        }
        if (event.key !== "Escape") return;
        if (manageLogin.value) {
          if (!qrSaving.value && !passwordLoading.value && !smsSubmitting.value) resetCredentialLogin();
          return;
        }
        if (managedDraft.value && !manageSaving.value) void closeManage();
      }

      function handleBeforeUnload(event) {
        // 工具页切换标签不会触发宿主离开守卫，只提示浏览器关闭/刷新；标签切换时由自动保存兜底。
        const pendingAccount = Boolean(managedDraft.value) && (managedDirty.value || manageSaving.value || Boolean(cookieBusy.value));
        if (!signSettingsDirty.value && !signSettingsSaving.value && !pendingAccount) return;
        event.preventDefault();
        event.returnValue = "";
      }

      onMounted(async () => {
        if (typeof window !== "undefined") {
          window.addEventListener("beforeunload", handleBeforeUnload);
          window.addEventListener("keydown", handleKeydown);
        }
        await loadCore();
        if (feature("gacha") === "ready") await loadGachaGames();
        if (feature("token") === "ready") await loadTokenStatus();
      });

      onUnmounted(() => {
        if (typeof window !== "undefined") {
          window.removeEventListener("beforeunload", handleBeforeUnload);
          window.removeEventListener("keydown", handleKeydown);
        }
        // 离开页面时清掉扫码计时器并作废当前轮次，避免在途异常继续排下一次。
        resetCredentialLogin();
      });

      return () => {
        return h("div", { class: "signflow-panel" }, [
          h("header", { class: "sf-hero" }, [
            h("div", { class: "sf-hero-main" }, [
              h("div", { class: "sf-logo" }, [h("span", {}, "S")]),
              h("div", { class: "sf-hero-copy" }, [
                h("h2", { class: "sf-title" }, t(props.panel, "panel.title", "SignFlow 游戏社区")),
                h("p", { class: "sf-subtitle" }, t(props.panel, "panel.subtitle", "账号、签到、便笺、抽卡与凭据维护统一在这里完成。")),
              ]),
            ]),
            h("div", { class: "sf-hero-stats" }, [
              h("div", { class: "sf-hero-stat" }, [h("strong", {}, String(accounts.value.length)), h("span", {}, t(props.panel, "panel.overview.accounts", "社区账号"))]),
              h("div", { class: "sf-hero-stat" }, [h("strong", {}, String(enabledAccounts.value)), h("span", {}, t(props.panel, "panel.overview.enabled", "已启用"))]),
              h("div", { class: "sf-hero-stat" }, [h("strong", {}, lastSignedLabel.value), h("span", {}, t(props.panel, "panel.overview.last", "最近签到"))]),
            ]),
          ]),
          metadataError.value ? h("div", { class: "sf-alert" }, [
            h("span", {}, `${t(props.panel, "panel.metadata.failed", "能力清单读取失败")}：${metadataError.value}`),
            h("button", { class: "sf-btn", type: "button", onClick: loadMetadata }, t(props.panel, "panel.common.retry", "重试")),
          ]) : null,
          !editable.value ? h("div", { class: "sf-muted" }, t(props.panel, "panel.locked", "当前页面只读。")) : null,
          h("main", { class: "sf-content" }, [
            renderWorkbench(),
          ]),
          managedAccount.value ? renderManageDrawer() : null,
          manageLogin.value ? renderCredentialLogin() : null,
        ]);
      };
    },
  });
})();
