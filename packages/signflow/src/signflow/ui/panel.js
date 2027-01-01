/* SignFlow 工具页工作台：账号、签到、便笺、抽卡与 Token 都在同一页维护。
 * 所有社区信息都收进工具页的 SignFlow 标签页，页面按模块切换（签到结果 / 社区账号 / 日常便笺 / 抽卡记录 / 凭据维护 / 签到设置），不再把所有内容拉长在一条里；
 * 这里不打包宿主 Vue 与 Ant Design Vue，只用 globalThis.__AUTO_MAS_HOST__ 提供的运行时（vue / antd / icons）；
 * 所有网络请求都走 panel.requestLocal（本机工具面板凭据由宿主签发），避免插件自己记一套宿主地址；
 * 签到计划直接读写宿主工具配置的 sign 分组（panel.values / panel.saveConfig），走宿主统一保存队列。 */
globalThis.__AUTO_MAS_PLUGIN_MODULE__ = (function () {
  const host = globalThis.__AUTO_MAS_HOST__ || {};
  const { vue } = host;
  const { computed, defineComponent, h, nextTick, onMounted, onUnmounted, ref, watch } = vue;
  const antd = host.antd || {};
  const icons = host.icons || {};
  const QRCode = antd.QRCode || null;

  const FALLBACK_FIELDS = [
    { platformId: "skland", field: "SklandToken", labelKey: "panel.platform.skland", actions: [] },
    { platformId: "miyoushe", field: "MiyousheToken", labelKey: "panel.platform.miyoushe", actions: [] },
    { platformId: "cloud_genshin", field: "CloudGenshinToken", labelKey: "panel.platform.cloudGenshin", actions: [] },
    { platformId: "kuro", field: "KuroToken", labelKey: "panel.platform.kuro", actions: [] },
    { platformId: "taygedo", field: "TaygedoToken", labelKey: "panel.platform.taygedo", actions: [] },
  ];

  // 便笺背景素材与游戏名的对应关系；素材随包保存，来源见 ui/assets/community-notes/ATTRIBUTION.md。
  const NOTE_GAME_KEYS = {
    arknights: "arknights",
    "明日方舟": "arknights",
    endfield: "endfield",
    "终末地": "endfield",
    "明日方舟：终末地": "endfield",
    genshin: "genshin",
    "原神": "genshin",
    starrail: "starrail",
    "星穹铁道": "starrail",
    "崩坏：星穹铁道": "starrail",
    zenless: "zenless",
    "绝区零": "zenless",
  };

  // 工作台模块：一次只渲染一个模块，导航与页面一一对应。
  const MODULE_DEFS = [
    { key: "results", icon: "CheckCircleOutlined", labelKey: "panel.tabs.results", fallback: "签到结果", titleKey: "panel.result.title", titleFallback: "最近签到结果", descKey: "panel.result.desc", descFallback: "查看今日与最近一轮签到结果，可立即签到或强制重签。" },
    { key: "accounts", icon: "UserOutlined", labelKey: "panel.tabs.accounts", fallback: "社区账号", titleKey: "panel.accounts.title", titleFallback: "社区账号", descKey: "panel.accounts.desc", descFallback: "每个账号独立保存社区凭据与签到状态。" },
    { key: "notes", icon: "ReadOutlined", labelKey: "panel.tabs.notes", fallback: "日常便笺", titleKey: "panel.notes.title", titleFallback: "日常便笺", descKey: "panel.notes.desc", descFallback: "按游戏查看日常便笺，每个游戏可单独切换账号。" },
    { key: "gacha", icon: "GiftOutlined", labelKey: "panel.tabs.gacha", fallback: "抽卡记录", titleKey: "panel.gacha.title", titleFallback: "抽卡记录", descKey: "panel.gacha.desc", descFallback: "查询已入库的抽卡记录，或从已保存账号读取一位角色的记录。" },
    { key: "token", icon: "KeyOutlined", labelKey: "panel.tabs.token", fallback: "凭据维护", titleKey: "panel.token.title", titleFallback: "凭据维护", descKey: "panel.token.desc", descFallback: "盘点各账号的凭据状态，并刷新支持自动续期的凭据。" },
    { key: "settings", icon: "SettingOutlined", labelKey: "panel.tabs.settings", fallback: "签到设置", titleKey: "panel.config.title", titleFallback: "签到设置", descKey: "panel.settings.desc", descFallback: "管理自动签到时间、兜底签到与通知。" },
  ];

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

  // 面板字段与宿主工具配置 sign 分组字段的映射。
  const SIGN_FIELDS = {
    enabled: "enabled",
    time: "time",
    fallbackEnabled: "fallback_enabled",
    fallbackTime: "fallback_time",
    notify: "notify",
    runOnStartup: "run_on_startup",
  };

  // 与宿主 SignFields.time / fallback_time 的 pattern 保持一致，避免浏览器接受非 ASCII 数字。
  const SIGN_TIME_PATTERN = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;

  function signSettingsOf(panel) {
    const sign = panel?.values?.value?.sign;
    if (!sign || typeof sign !== "object") return null;
    return {
      enabled: Boolean(sign.enabled),
      time: String(sign.time ?? ""),
      fallbackEnabled: Boolean(sign.fallback_enabled),
      fallbackTime: String(sign.fallback_time ?? ""),
      notify: Boolean(sign.notify),
      runOnStartup: Boolean(sign.run_on_startup),
    };
  }

  function panelLocale(panel) {
    try {
      return String(panel.locale?.value || "zh-CN");
    } catch (_) {
      return "zh-CN";
    }
  }

  return defineComponent({
    name: "SignFlowPanel",
    props: { panel: { type: Object, required: true } },
    setup(props) {
      const metadata = ref(null);
      const metadataError = ref("");
      const accounts = ref([]);
      const accountsError = ref("");
      const accountsLoading = ref(false);
      const accountsLoaded = ref(false);
      const managedUid = ref("");
      const managedDraft = ref(null);
      const manageSaving = ref(false);
      const manualFields = ref({});
      const lastResult = ref(null);
      const resultError = ref("");
      const resultLoading = ref(false);
      const loading = ref(false);
      const signing = ref(false);
      const forceSign = ref(false);
      const signTimeDraft = ref("");
      const signFallbackDraft = ref("");
      const signSettingsSaving = ref(false);
      const signFailedFields = ref([]);
      const signSettingsSaveError = ref("");
      const signSettingsTimeError = ref("");
      const signSettingsFallbackError = ref("");
      const cookieBusy = ref("");
      const newName = ref("");
      const accountCreating = ref(false);
      const accountMutating = ref("");
      const notes = ref(null);
      const notesError = ref("");
      const notesLoading = ref(false);
      let notesLoaded = false;
      const gachaGames = ref([]);
      const gachaGamesLoaded = ref(false);
      const gachaGamesLoading = ref(false);
      const gachaGamesError = ref("");
      const gachaGame = ref("");
      const gachaUid = ref("");
      const gachaPool = ref("");
      const gachaAccount = ref("");
      const gachaPage = ref(1);
      const gachaPageSize = 50;
      const gachaData = ref(null);
      const gachaError = ref("");
      const gachaLoading = ref(false);
      let gachaRequestSeq = 0;
      const tokenRows = ref([]);
      const tokenError = ref("");
      const tokenAccount = ref("");
      const tokenLoading = ref(false);
      const tokenRefreshing = ref(false);
      const tokenLoaded = ref(false);
      let tokenRequestId = 0;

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
      const smsSessionCaptchaId = ref("");
      const smsSessionUid = ref("");
      const smsSessionPhone = ref("");
      const smsSending = ref(false);
      const smsSubmitting = ref(false);
      const smsNotice = ref("");
      const smsSent = ref(false);
      const smsCaptcha = ref(null); // { sessionId, captchaId, nonce, ready, sending, error, epoch, accountUid, phone }
      const smsCaptchaFrame = ref(null);
      const loginError = ref("");
      let qrTimer = null;
      let qrSession = 0;
      let qrPolling = false;
      let smsEpoch = 0;
      let smsCaptchaSeq = 0;
      let smsCaptchaTimer = null;
      let loginTrigger = null;
      let drawerTrigger = null;
      let manageSession = 0;
      let accountsRequestId = 0;
      const signPendingChanges = ref([]);
      let notesRequestSeq = 0;
      let gachaApplied = null;
      let signCommitChain = null;
      let signSavingCount = 0;
      let resultRequestSeq = 0;

      const surface = computed(() => props.panel.surface || props.panel.target?.kind || "tools");
      const editable = computed(() => surface.value === "tools" && !props.panel.locked.value && !props.panel.busy.value);
      const signSettings = computed(() => signSettingsOf(props.panel));
      const signSettingsDirty = computed(() => {
        const settings = signSettings.value;
        if (!settings) return false;
        return signTimeDraft.value !== settings.time || signFallbackDraft.value !== settings.fallbackTime;
      });
      const drawerBusy = computed(() => manageSaving.value || Boolean(cookieBusy.value));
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
      const resultSummary = computed(() => {
        // 与结果页分项展示口径一致：含 details 的合并结果按分项计数；
        // 可选任务（如米游币）的失败/待验证单列 optionalFailed，不算进必做失败。
        const results = lastResult.value?.results || [];
        let total = 0;
        let ok = 0;
        let skipped = 0;
        let pending = 0;
        let optionalFailed = 0;
        for (const item of results) {
          const optional = Boolean(item.optional || item._optional);
          const details = Array.isArray(item.details) && item.details.length ? item.details : [item];
          for (const detail of details) {
            total += 1;
            const status = detail.status || item.status;
            if (status === "成功" || status === "已签到") ok += 1;
            else if (status === "跳过") skipped += 1;
            else if (optional) optionalFailed += 1;
            else if (status === "待验证") pending += 1;
          }
        }
        return { total, ok, skipped, pending, optionalFailed, failed: Math.max(0, total - ok - skipped - pending - optionalFailed) };
      });
      async function api(method, path, body) {
        // 社区接口统一走 requestLocal：宿主为本机工具面板请求附带短期证明，
        // 普通 request 不带证明会被网关拒绝；缺少 requestLocal（远程网页或
        // 旧宿主）时直接说明原因，不再静默降级成普通请求。
        const localRequest = typeof props.panel.requestLocal === "function" ? props.panel.requestLocal : null;
        if (!localRequest) {
          throw new Error(t(props.panel, "panel.errors.localToolUnavailable", "当前页面无法访问本机工具接口，请在 AUTO-MAS 工具箱中打开"));
        }
        let result;
        try {
          // requestLocal 不附带界面语言；宿主普通插件路由只读取查询参数 locale。
          const sep = path.indexOf("?");
          const route = sep < 0 ? path : path.slice(0, sep);
          const query = new URLSearchParams(sep < 0 ? "" : path.slice(sep + 1));
          query.set("locale", panelLocale(props.panel));
          result = await localRequest.call(props.panel, method, route + "?" + query, body);
        } catch (error) {
          if (error && error.message === "local_tool_unavailable") {
            throw new Error(t(props.panel, "panel.errors.localToolUnavailable", "当前页面无法访问本机工具接口，请在 AUTO-MAS 工具箱中打开"));
          }
          throw error;
        }
        const data = result && typeof result === "object" && "data" in result ? result.data : null;
        if (!result || result.ok === false) {
          throw new Error((data && (data.message || data.detail)) || t(props.panel, "panel.errors.request", "请求失败"));
        }
        if (data && typeof data.code === "number" && data.code !== 200) {
          const error = new Error(data.message || t(props.panel, "panel.errors.request", "请求失败"));
          // 会话过期由后端给出稳定标识：面板据此作废本地会话，下次发送重新开窗。
          if (data.sessionExpired) error.sessionExpired = true;
          throw error;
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
        accountsLoading.value = true;
        try {
          const data = await api("GET", "/accounts");
          if (requestId !== accountsRequestId) return;
          accounts.value = prioritizeEnabledAccounts(
            Array.isArray(data.accounts) ? data.accounts : [],
          );
          accountsLoaded.value = true;
        } catch (error) {
          if (requestId !== accountsRequestId) return;
          accountsError.value = messageOf(error);
        } finally {
          if (requestId === accountsRequestId) accountsLoading.value = false;
        }
      }

      async function loadLastResult() {
        // 并发刷新（例如手动签到完成后与首屏加载重叠）时只认最后一次请求，旧响应不能覆盖新结果或错误。
        const requestId = ++resultRequestSeq;
        resultLoading.value = true;
        resultError.value = "";
        try {
          const data = await api("GET", "/sign/result");
          if (requestId !== resultRequestSeq) return;
          lastResult.value = data;
        } catch (error) {
          if (requestId !== resultRequestSeq) return;
          // 读取失败时保留已有结果，同时把失败原因交给结果页提示并允许重试，
          // 不能把接口失败伪装成「暂无签到结果」。
          resultError.value = messageOf(error) || t(props.panel, "panel.result.loadFailed", "签到结果读取失败");
        } finally {
          if (requestId === resultRequestSeq) resultLoading.value = false;
        }
      }

      function validateSignDraft(settings, options) {
        const time = String(signTimeDraft.value || "");
        const fallbackTime = String(signFallbackDraft.value || "");
        const timeValid = SIGN_TIME_PATTERN.test(time);
        const fallbackValid = SIGN_TIME_PATTERN.test(fallbackTime);
        const checkFallback = Boolean(options?.enablingFallback) || Boolean(settings?.fallbackEnabled);
        const timeError = timeValid ? "" : t(props.panel, "panel.settings.timeInvalid", "签到时间需为 HH:MM");
        let fallbackError = "";
        if (checkFallback) {
          if (!fallbackValid) {
            fallbackError = t(props.panel, "panel.settings.fallbackTimeInvalid", "兜底时间需为 HH:MM");
          } else if (timeValid && fallbackTime <= time) {
            fallbackError = t(props.panel, "panel.settings.fallbackAfterSign", "兜底时间需晚于签到时间");
          }
        } else if (!fallbackValid) {
          // 兜底关闭时仍提示格式错误（包括清空输入），但组合校验不拦截主签到时间。
          fallbackError = t(props.panel, "panel.settings.fallbackTimeInvalid", "兜底时间需为 HH:MM");
        }
        return { time, fallbackTime, timeValid, fallbackValid, timeError, fallbackError, valid: !timeError && !fallbackError };
      }

      function mergePendingSignChanges(changes) {
        const merged = new Map(signPendingChanges.value.map(change => [change.group + "." + change.field, change]));
        for (const change of changes) merged.set(change.group + "." + change.field, change);
        signPendingChanges.value = [...merged.values()];
        // 正在提交的字段不再计为「失败待重试」，正常保存期间只显示保存中。
        signFailedFields.value = signFailedFields.value.filter(field => !changes.some(change => change.field === field));
      }

      function markSignFailed(changes) {
        // 旧提交失败时，如果该字段已有更新的 pending 意图，不把旧失败标到新意图上；
        // 新提交成功后会统一清理失败字段（见 dropPendingSignChanges）。
        const fields = new Set(signFailedFields.value);
        for (const change of changes) {
          if (change.group !== "sign") continue;
          const superseded = signPendingChanges.value.some(pending => pending.field === change.field && pending.value !== change.value);
          if (!superseded) fields.add(change.field);
        }
        signFailedFields.value = [...fields];
      }

      function dropPendingSignChanges(changes) {
        signPendingChanges.value = signPendingChanges.value.filter(pending => !changes.some(change => change.group === pending.group && change.field === pending.field && change.value === pending.value));
        // 成功的字段不再处于失败态；若已无任何失败字段，顺带清掉旧的保存错误提示。
        const remainingFields = new Set(signPendingChanges.value.map(pending => pending.field));
        signFailedFields.value = signFailedFields.value.filter(field => remainingFields.has(field));
        if (signFailedFields.value.length === 0) signSettingsSaveError.value = "";
      }

      function pendingMatchesHost(change, settings) {
        if (!settings || change.group !== "sign") return false;
        const entry = Object.entries(SIGN_FIELDS).find(([, hostField]) => hostField === change.field);
        return Boolean(entry) && settings[entry[0]] === change.value;
      }

      // 签到计划由宿主工具配置的 sign 分组统一保存：面板只把字段变化交给
      // panel.saveConfig，走宿主保存队列；不在面板里另存影子配置，仅用轻量串行链
      // 保证同字段连续修改按顺序提交（否则旧回读会覆盖新草稿）。失败时保留未成功
      // 的变更集合，重试按钮会把四个开关与两个时间一并重新提交。
      async function commitSignChanges(changes) {
        if (!changes.length) return;
        if (!editable.value) {
          signSettingsSaveError.value = t(props.panel, "panel.settings.readonlyPending", "当前页面只读，修改尚未保存");
          return;
        }
        if (typeof props.panel.saveConfig !== "function") {
          signSettingsSaveError.value = t(props.panel, "panel.errors.saveFailed", "保存失败");
          return;
        }
        mergePendingSignChanges(changes);
        signSavingCount += 1;
        signSettingsSaving.value = true;
        signSettingsSaveError.value = "";
        // 串行提交：连续修改时间/开关时按提交顺序写入，避免旧回读覆盖新草稿；
        // 无在途提交时立即发起保存，不额外延迟一帧。
        const previous = signCommitChain;
        let release;
        const own = new Promise(resolve => { release = resolve; });
        signCommitChain = own;
        try {
          if (previous) await previous;
          const result = await props.panel.saveConfig(changes, "commit");
          if (result && result.ok === false) {
            if (result.code === "read_only") {
              signSettingsSaveError.value = t(props.panel, "panel.settings.readonlyPending", "当前页面只读，修改尚未保存");
            } else {
              signSettingsSaveError.value = result.message || t(props.panel, "panel.errors.saveFailed", "保存失败");
            }
            markSignFailed(changes);
            return;
          }
          dropPendingSignChanges(changes);
        } catch (error) {
          signSettingsSaveError.value = messageOf(error) || t(props.panel, "panel.errors.saveFailed", "保存失败");
          markSignFailed(changes);
        } finally {
          release();
          if (signCommitChain === own) signCommitChain = null;
          signSavingCount = Math.max(0, signSavingCount - 1);
          signSettingsSaving.value = signSavingCount > 0;
        }
      }

      function setSignSwitch(field, value) {
        const settings = signSettings.value;
        if (!settings || !editable.value) return;
        const hostField = SIGN_FIELDS[field];
        if (!hostField) return;
        if (field === "fallbackEnabled" && value) {
          const check = validateSignDraft({ ...settings, fallbackEnabled: true }, { enablingFallback: true });
          signSettingsTimeError.value = check.timeError;
          signSettingsFallbackError.value = check.fallbackError;
          if (!check.valid) return;
        }
        if (field === "fallbackEnabled" && !value) signSettingsFallbackError.value = "";
        signSettingsSaveError.value = "";
        if (settings[field] === Boolean(value)) {
          // 用户撤销了尚未成功的开关修改：清掉该字段的旧 pending，避免重试把旧意图写回。
          signPendingChanges.value = signPendingChanges.value.filter(change => !(change.group === "sign" && change.field === hostField));
          signFailedFields.value = signFailedFields.value.filter(field => field !== hostField);
          return;
        }
        const changes = [{ group: "sign", field: hostField, value: Boolean(value) }];
        if (field === "fallbackEnabled" && value) {
          // 开启兜底时把已改好、通过校验的时间草稿一并提交，避免只保存开关导致组合非法。
          const check = validateSignDraft({ ...settings, fallbackEnabled: true }, { enablingFallback: true });
          if (check.timeValid && check.time !== settings.time) {
            changes.push({ group: "sign", field: "time", value: check.time });
          }
          if (check.fallbackValid && check.fallbackTime !== settings.fallbackTime) {
            changes.push({ group: "sign", field: "fallback_time", value: check.fallbackTime });
          }
        }
        void commitSignChanges(changes);
      }

      function setSignTime(field, value) {
        const settings = signSettings.value;
        if (!settings || !editable.value) return;
        if (field === "time") signTimeDraft.value = value;
        else signFallbackDraft.value = value;
        const check = validateSignDraft(settings);
        signSettingsTimeError.value = check.timeError;
        signSettingsFallbackError.value = check.fallbackError;
        signSettingsSaveError.value = "";
        const changes = [];
        const push = (name, hostField, valid) => {
          if (!valid) return;
          const draftValue = name === "time" ? check.time : check.fallbackTime;
          // 原生 time 输入的 input 和 change 可能连续提交同一个值。
          const pending = signPendingChanges.value.find(change => change.group === "sign" && change.field === hostField);
          if (pending && pending.value === draftValue && !signFailedFields.value.includes(hostField)) return;
          const hasConflictPending = pending && pending.value !== draftValue;
          if (draftValue === settings[name] && !hasConflictPending) {
            // 草稿回到宿主值且没有冲突的在途修改：撤销该字段的 pending/failed，避免重试写回旧意图。
            signPendingChanges.value = signPendingChanges.value.filter(change => !(change.group === "sign" && change.field === hostField));
            signFailedFields.value = signFailedFields.value.filter(field => field !== hostField);
            return;
          }
          // 旧保存仍在途时快速改回原值（如 08:00→09:00→08:00），仍需提交一次覆盖旧回读。
          signFailedFields.value = signFailedFields.value.filter(field => field !== hostField);
          if (!changes.some(change => change.field === hostField)) {
            changes.push({ group: "sign", field: hostField, value: draftValue });
          }
        };
        if (field === "time") {
          if (check.timeError) return;
          // 兜底开启时，兜底时间草稿必须合法且晚于签到时间，避免保存中间态；
          // 兜底关闭时非法兜底草稿不拦截主签到时间（SF-R2-07）。
          if (settings.fallbackEnabled && (!check.fallbackValid || check.fallbackTime <= check.time)) return;
          push("time", "time", check.timeValid);
          if (check.fallbackValid) push("fallbackTime", "fallback_time", check.fallbackValid);
        } else {
          if (!check.fallbackValid) return;
          if (settings.fallbackEnabled) {
            // 兜底开启时必须按完整组合校验，主签到时间非法时不得单独提交
            // 兜底时间，避免保存出调度器无法执行的矛盾配置。
            if (!check.timeValid) return;
            if (check.fallbackTime <= check.time) {
              signSettingsFallbackError.value = t(props.panel, "panel.settings.fallbackAfterSign", "兜底时间需晚于签到时间");
              return;
            }
          }
          push("fallbackTime", "fallback_time", check.fallbackValid);
          if (check.timeValid) push("time", "time", check.timeValid);
        }
        if (!changes.length) return;
        void commitSignChanges(changes);
      }

      function retrySignSave() {
        const settings = signSettings.value;
        if (!settings) return;
        const pendingFallback = signPendingChanges.value.find(change => change.group === "sign" && change.field === "fallback_enabled");
        const desiredFallback = pendingFallback ? Boolean(pendingFallback.value) : Boolean(settings.fallbackEnabled);
        const draftTime = String(signTimeDraft.value || "");
        const draftFallbackTime = String(signFallbackDraft.value || "");
        const timeValid = SIGN_TIME_PATTERN.test(draftTime);
        const fallbackValid = SIGN_TIME_PATTERN.test(draftFallbackTime);
        const closingFallback = Boolean(pendingFallback) && !Boolean(pendingFallback.value);
        let desiredTime = settings.time;
        let desiredFallbackTime = settings.fallbackTime;
        // 先按最终 desired 状态校验：关闭兜底的重试不能被宿主旧的「兜底
        // 开启」组合挡住；只有最终仍启用时才要求兜底晚于主签到时间。
        signSettingsTimeError.value = "";
        signSettingsFallbackError.value = "";
        if (desiredFallback) {
          // 最终仍启用时以当前草稿为准，不能用旧 pending 值掩盖用户清空
          // 或改坏的时间输入。
          if (!timeValid) {
            signSettingsTimeError.value = t(props.panel, "panel.settings.timeInvalid", "签到时间需为 HH:MM");
            return;
          }
          if (!fallbackValid) {
            signSettingsFallbackError.value = t(props.panel, "panel.settings.fallbackTimeInvalid", "兜底时间需为 HH:MM");
            return;
          }
          if (draftFallbackTime <= draftTime) {
            signSettingsFallbackError.value = t(props.panel, "panel.settings.fallbackAfterSign", "兜底时间需晚于签到时间");
            return;
          }
          desiredTime = draftTime;
          desiredFallbackTime = draftFallbackTime;
        } else {
          // 最终关闭兜底时只在草稿格式合法时同步时间；非法草稿不提交，也
          // 不拿旧 pending 值替代。关闭开关本身仍可完成。
          if (timeValid) desiredTime = draftTime;
          if (fallbackValid) desiredFallbackTime = draftFallbackTime;
          if (!closingFallback) {
            // 没有待执行关闭动作时，非法主时间不能被当作无差异而清掉
            // 失败态；保留格式错误供用户修正或显式撤销。
            if (!timeValid) {
              signSettingsTimeError.value = t(props.panel, "panel.settings.timeInvalid", "签到时间需为 HH:MM");
              return;
            }
            if (settings.fallbackEnabled && !fallbackValid) {
              signSettingsFallbackError.value = t(props.panel, "panel.settings.fallbackTimeInvalid", "兜底时间需为 HH:MM");
              return;
            }
            desiredTime = draftTime;
            if (fallbackValid) desiredFallbackTime = draftFallbackTime;
          }
        }
        const changes = [];
        const push = (hostField, value) => {
          if (changes.some(change => change.field === hostField)) return;
          const entry = Object.entries(SIGN_FIELDS).find(([, field]) => field === hostField);
          const hostValue = entry ? settings[entry[0]] : undefined;
          // 只重试仍与宿主值不同的字段：用户撤销后残留的 pending 不再提交；时间以最新草稿为准。
          if (value === hostValue) return;
          changes.push({ group: "sign", field: hostField, value });
        };
        for (const pending of signPendingChanges.value) {
          if (pending.field === "time" || pending.field === "fallback_time") continue;
          push(pending.field, pending.value);
        }
        if (desiredTime !== settings.time) push("time", desiredTime);
        if ((desiredFallback || fallbackValid) && desiredFallbackTime !== settings.fallbackTime) {
          push("fallback_time", desiredFallbackTime);
        }
        if (!changes.length) {
          signPendingChanges.value = [];
          signFailedFields.value = [];
          signSettingsSaveError.value = "";
          return;
        }
        void commitSignChanges(changes);
      }

      // 只监听宿主已保存的两个时间值：宿主回读确实改变了时间时把草稿对齐到新值；
      // 与时间无关的配置刷新（configRevision）不覆盖仍有意义的未保存草稿与错误提示。
      watch(
        () => [signSettings.value?.time ?? "", signSettings.value?.fallbackTime ?? ""],
        (next, previous) => {
          const settings = signSettings.value;
          if (!settings) return;
          if (!previous) {
            signTimeDraft.value = settings.time;
            signFallbackDraft.value = settings.fallbackTime;
            return;
          }
          const timeChanged = next[0] !== previous[0];
          const fallbackChanged = next[1] !== previous[1];
          // 旧保存的回读到达时，若草稿已比回读值更新（用户又改了值）或有在途修改，不要覆盖新草稿。
          const pendingTime = signPendingChanges.value.some(change => change.group === "sign" && change.field === "time");
          const pendingFallback = signPendingChanges.value.some(change => change.group === "sign" && change.field === "fallback_time");
          if (timeChanged) {
            if (!pendingTime && (signTimeDraft.value === previous[0] || signTimeDraft.value === next[0])) {
              signTimeDraft.value = settings.time;
            }
            signSettingsTimeError.value = "";
          }
          if (fallbackChanged) {
            if (!pendingFallback && (signFallbackDraft.value === previous[1] || signFallbackDraft.value === next[1])) {
              signFallbackDraft.value = settings.fallbackTime;
            }
            signSettingsFallbackError.value = "";
          }
          if (timeChanged || fallbackChanged) {
            const before = signPendingChanges.value.length;
            signPendingChanges.value = signPendingChanges.value.filter(change => !pendingMatchesHost(change, settings));
            signFailedFields.value = signFailedFields.value.filter(field => signPendingChanges.value.some(change => change.field === field));
            if (before > 0 && signPendingChanges.value.length === 0) signSettingsSaveError.value = "";
          }
        },
        { immediate: true },
      );

      async function loadCore() {
        loading.value = true;
        try {
          await Promise.allSettled([loadMetadata(), loadAccounts(), loadLastResult()]);
        } finally {
          loading.value = false;
        }
      }

      // 账号或凭据变化后，便笺快照、凭据状态与账号下拉都可能在旧数据上；
      // 只清理派生缓存与失效选择，不删除已入库的抽卡历史。
      function invalidateNotesCache() {
        notesRequestSeq += 1;
        notesLoading.value = false;
        notes.value = null;
        notesLoaded = false;
        noteSelection.value = {};
      }

      function invalidateDerivedData() {
        // 便笺与凭据派生数据一起失效：便笺复用自身失效逻辑（含请求代次/选择清理）。
        invalidateNotesCache();
        tokenRequestId += 1;
        tokenLoading.value = false;
        tokenRows.value = [];
        tokenLoaded.value = false;
        if (tokenAccount.value && !accounts.value.some(account => account.uid === tokenAccount.value)) {
          tokenAccount.value = "";
        }
        if (gachaAccount.value && !accounts.value.some(account => account.uid === gachaAccount.value)) {
          gachaAccount.value = "";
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
          invalidateDerivedData();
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
          await api("POST", "/accounts/update", { uid: account.uid, enabled: true });
          notify(t(props.panel, "panel.accounts.enabledDone", "账号已重新启用"));
          await loadAccounts();
          invalidateDerivedData();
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
          await api("POST", "/accounts/update", {
            uid: account.uid,
            games: Object.fromEntries(disabled.map(key => [key, true])),
          });
          notify(t(props.panel, "panel.accounts.gamesRestored", "已恢复全部游戏签到"));
          await loadAccounts();
          invalidateDerivedData();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          accountMutating.value = "";
        }
      }

      function openManage(account) {
        if (!editable.value) return;
        drawerTrigger = typeof document !== "undefined" ? document.activeElement : null;
        manageSession += 1;
        manualFields.value = {};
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
        const hadDrawer = Boolean(managedDraft.value);
        manageSession += 1;
        managedUid.value = "";
        managedDraft.value = null;
        manualFields.value = {};
        if (hadDrawer && typeof document !== "undefined") {
          void nextTick(() => {
            if (managedDraft.value) return;
            if (drawerTrigger && drawerTrigger.isConnected && !drawerTrigger.disabled) drawerTrigger.focus();
          });
        }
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
          await api("POST", "/accounts/update", { uid: account.uid, ...body });
          notify(t(props.panel, "panel.accounts.saved", "账号已保存"));
          closeManage(true);
          await loadAccounts();
          invalidateDerivedData();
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
          await api("POST", "/accounts/update", { uid: account.uid, coinBlockedOn: "" });
          notify(t(props.panel, "panel.accounts.coinBlockedCleared", "米游币验证标记已清除"));
          await loadAccounts();
          invalidateDerivedData();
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

      function clearSmsSession() {
        smsSession.value = "";
        smsSessionCaptchaId.value = "";
        smsSessionUid.value = "";
        smsSessionPhone.value = "";
        smsSent.value = false;
        smsCode.value = "";
      }

      function releaseSmsSession() {
        const sessionId = smsSession.value;
        if (!sessionId) return;
        // 主动关窗立刻释放服务端会话；失败不影响本地清理，服务端也会按时过期。
        void api("POST", "/token/login/cancel", { sessionId }).catch(() => {});
      }

      function resetCredentialLogin() {
        const hadLogin = Boolean(manageLogin.value);
        releaseSmsSession();
        clearSmsCaptchaTimer();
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
        clearSmsSession();
        smsSending.value = false;
        smsSubmitting.value = false;
        smsNotice.value = "";
        smsCaptcha.value = null;
        loginError.value = "";
        smsEpoch += 1;
        manageLogin.value = null;
        if (hadLogin && typeof document !== "undefined") {
          void nextTick(() => {
            if (manageLogin.value) return;
            if (loginTrigger && loginTrigger.isConnected && !loginTrigger.disabled) loginTrigger.focus();
          });
        }
      }

      function openCredentialLogin(field) {
        if (!editable.value || manageSaving.value) return;
        if (feature("token") !== "ready") return;
        const kind = credentialLoginKind(field);
        if (!kind) return;
        loginTrigger = typeof document !== "undefined" ? document.activeElement : null;
        if (kind === "qr") {
          void startQrLogin(field);
          return;
        }
        resetCredentialLogin();
        manageLogin.value = { kind, field };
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
        if (!editable.value) {
          qrStatus.value = "error";
          qrStatusText.value = t(props.panel, "panel.locked", "当前页面只读。");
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
          invalidateDerivedData();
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
          invalidateDerivedData();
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
          releaseSmsSession();
          smsEpoch += 1;
          clearSmsSession();
          smsNotice.value = "";
          smsSending.value = false;
          smsSubmitting.value = false;
          if (smsCaptcha.value) closeSmsCaptcha();
        }
      }

      function isCurrentSmsRequest(epoch, accountUid, phone) {
        return epoch === smsEpoch
          && managedUid.value === accountUid
          && manageLogin.value?.kind === "sms"
          && smsPhone.value.trim() === phone;
      }

      async function sendSmsLoginCode() {
        if (!editable.value || smsSubmitting.value) return;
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
          let captchaId = String(smsSessionCaptchaId.value || "");
          if (sessionId && smsSessionUid.value !== accountUid) {
            releaseSmsSession();
            sessionId = "";
            clearSmsSession();
          }
          if (!sessionId) {
            const opened = await api("POST", "/token/login/open", {
              accountUid,
              phone,
            });
            if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
            // 开窗请求在途时页面可能进入只读或锁定，只读后不再继续发送。
            if (!editable.value) {
              loginError.value = t(props.panel, "panel.locked", "当前页面只读。");
              return;
            }
            sessionId = String(opened.sessionId || "");
            if (!sessionId) throw new Error(t(props.panel, "panel.accounts.smsOpenFailed", "未能开启短信登录"));
            captchaId = String(opened.captchaId || "");
            smsSession.value = sessionId;
            smsSessionCaptchaId.value = captchaId;
            smsSessionUid.value = accountUid;
            smsSessionPhone.value = phone;
          }
          if (!editable.value) {
            loginError.value = t(props.panel, "panel.locked", "当前页面只读。");
            return;
          }
          let sent = await api("POST", "/token/login/send", {
            sessionId,
            automatic: true,
          });
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          if (!sent.sent && captchaId) {
            // 自动验证不可用（例如插件是人工验证模式）：弹出极验，用户完成后带
            // verification 重新发送短信；不需要用户改插件配置。
            openSmsCaptcha(sessionId, captchaId, epoch, accountUid, phone);
            smsNotice.value = t(
              props.panel,
              "panel.accounts.smsCaptchaRequired",
              "请先完成人机验证，验证通过后会自动发送短信。",
            );
            return;
          }
          smsNotice.value = sent.sent
            ? (sent.message || t(props.panel, "panel.accounts.smsSent", "验证码已发送，请查收短信"))
            : (sent.message || t(props.panel, "panel.accounts.smsNotSent", "验证码未发出，请稍后重试"));
          if (sent.sent) {
            // 只有后端确认发出才算「已发送」：提交按钮据此放行，避免会话已开但没发码就提交。
            // 发送结果以内联提示为主，不再额外弹同文案 toast。
            smsSent.value = true;
            smsCode.value = "";
          }
        } catch (error) {
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          if (error && error.sessionExpired) {
            // 会话已在服务端过期：作废本地会话，下一次发送重新 open 拿新会话。
            clearSmsSession();
            smsNotice.value = "";
          }
          loginError.value = messageOf(error) || t(props.panel, "panel.accounts.smsSendFailed", "验证码发送失败");
        } finally {
          if (epoch === smsEpoch) smsSending.value = false;
        }
      }

      const SMS_CAPTCHA_KIND = "signflow-sms-captcha";

      function captchaLocale() {
        // 与面板语言保持一致；极验 v4 的 language 用 eng/jpn/zho。
        const value = String(props.panel.locale?.value || "zh-CN");
        if (value.startsWith("en")) return { html: "en", geetest: "eng" };
        if (value.startsWith("ja")) return { html: "ja", geetest: "jpn" };
        return { html: "zh-CN", geetest: "zho" };
      }

      function scriptJson(value) {
        // 内联进 <script> 的 JSON 把 < 转义掉，避免文案里出现 </script> 提前闭合。
        return JSON.stringify(value).replace(/</g, "\\u003c");
      }

      function smsCaptchaDocument(captchaId, nonce, texts, locale) {
        // 极验 v4 的验证组件只能在浏览器里跑；用不透明源沙箱 iframe 隔离第三方脚本：
        // 不给 allow-same-origin，第三方脚本碰不到宿主页面与凭据草稿；只通过
        // postMessage 把本次验证结果传回面板。等待超时由父窗口计时，这里不再起计时器。
        const config = scriptJson({
          captchaId,
          nonce,
          locale: locale.geetest,
          texts,
        });
        const kind = scriptJson(SMS_CAPTCHA_KIND);
        const lines = [
          `<!doctype html><html lang="${locale.html}"><head><meta charset="utf-8">`,
          "<meta name=\"referrer\" content=\"no-referrer\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
          "<style>html,body{margin:0;padding:0;font-family:system-ui,sans-serif;background:transparent;color:#334155}",
          "#status{padding:10px 4px;font-size:12px;text-align:center}#captcha{min-height:280px}</style>",
          "<script src=\"https://static.geetest.com/v4/gt4.js\"><\/script></head><body>",
          "<p id=\"status\"></p><div id=\"captcha\"></div>",
          "<script>",
          "(function(){",
          "var cfg=JSON.parse(" + JSON.stringify(config) + ");",
          "var status=document.getElementById('status');",
          "var failed=false;",
          "status.textContent=cfg.texts.loading;",
          "function notify(data){try{var hostParent=window.parent;hostParent.postMessage(Object.assign({kind:" + kind + ",nonce:cfg.nonce},data),'*')}catch(e){}}",
          "function fail(reason){if(failed)return;failed=true;status.textContent=cfg.texts.failed;notify({state:'error',reason:reason})}",
          "if(typeof initGeetest4!=='function'){fail('sdk');return}",
          "try{",
          "initGeetest4({captchaId:cfg.captchaId,product:'bind',language:cfg.locale,protocol:'https://',timeout:15000},function(captcha){",
          "captcha.onReady(function(){status.textContent=cfg.texts.prompt;captcha.showCaptcha();notify({state:'ready'})});",
          "captcha.onSuccess(function(){var solution=captcha.getValidate();if(solution){notify({state:'success',solution:solution})}else{status.textContent=cfg.texts.noResult}});",
          "captcha.onFail(function(){status.textContent=cfg.texts.rejected});",
          "captcha.onError(function(){fail('sdk')});",
          "captcha.onClose(function(){notify({state:'closed'})});",
          "});",
          "}catch(e){fail('sdk')}",
          "})();",
          "<\/script></body></html>",
        ];
        return lines.join("");
      }

      function clearSmsCaptchaTimer() {
        if (smsCaptchaTimer) {
          clearTimeout(smsCaptchaTimer);
          smsCaptchaTimer = null;
        }
      }

      function closeSmsCaptcha() {
        clearSmsCaptchaTimer();
        if (smsCaptcha.value) {
          smsCaptcha.value = null;
        }
      }

      function openSmsCaptcha(sessionId, captchaId, epoch, accountUid, phone) {
        smsCaptchaSeq += 1;
        clearSmsCaptchaTimer();
        const nonce = String(smsCaptchaSeq);
        smsCaptcha.value = {
          sessionId,
          captchaId,
          nonce,
          ready: false,
          sending: false,
          error: "",
          epoch,
          accountUid,
          phone,
        };
        // 等待阶段由父窗口计时：CDN 挂起或 CSP 拦下 iframe 内脚本时也要能退出。
        smsCaptchaTimer = setTimeout(() => {
          smsCaptchaTimer = null;
          const current = smsCaptcha.value;
          if (!current || current.nonce !== nonce || current.ready || current.sending) return;
          smsCaptcha.value = {
            ...current,
            error: t(props.panel, "panel.accounts.smsCaptchaLoadFailed", "人机验证加载失败，请检查网络后重试"),
          };
        }, 20000);
      }

      async function submitSmsCaptcha(solution) {
        const captcha = smsCaptcha.value;
        if (!captcha || captcha.sending || !editable.value) return;
        const epoch = captcha.epoch;
        const accountUid = captcha.accountUid;
        const phone = captcha.phone;
        const sessionId = captcha.sessionId;
        const nonce = captcha.nonce;
        if (!isCurrentSmsRequest(epoch, accountUid, phone)) {
          closeSmsCaptcha();
          return;
        }
        // 同一验证结果只提交一次：重复的 success 消息或连点都直接忽略。
        clearSmsCaptchaTimer();
        const payload = {
          captcha_id: String(solution.captcha_id || captcha.captchaId),
          lot_number: String(solution.lot_number || ""),
          captcha_output: String(solution.captcha_output || ""),
          pass_token: String(solution.pass_token || ""),
          gen_time: String(solution.gen_time || ""),
        };
        if (!payload.lot_number || !payload.captcha_output || !payload.pass_token || !payload.gen_time) {
          smsCaptcha.value = { ...captcha, sending: false, error: t(props.panel, "panel.accounts.smsCaptchaInvalid", "人机验证结果无效，请重试") };
          return;
        }
        smsCaptcha.value = { ...captcha, sending: true, error: "" };
        smsSending.value = true;
        try {
          const sent = await api("POST", "/token/login/send", { sessionId, verification: payload });
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          if (smsCaptcha.value && smsCaptcha.value.nonce === nonce) closeSmsCaptcha();
          if (sent.sent) {
            smsSent.value = true;
            smsCode.value = "";
            smsNotice.value = sent.message || t(props.panel, "panel.accounts.smsSent", "验证码已发送，请查收短信");
          } else {
            smsNotice.value = sent.message || t(props.panel, "panel.accounts.smsNotSent", "验证码未发出，请稍后重试");
          }
        } catch (error) {
          if (!isCurrentSmsRequest(epoch, accountUid, phone)) return;
          if (error && error.sessionExpired) {
            // 会话已过期：关掉验证码框并作废本地会话，回到短信表单重新发送。
            clearSmsSession();
            closeSmsCaptcha();
            smsNotice.value = t(props.panel, "panel.accounts.smsSessionStale", "验证码会话已失效，请重新发送");
            return;
          }
          if (smsCaptcha.value && smsCaptcha.value.nonce === nonce) {
            smsCaptcha.value = {
              ...smsCaptcha.value,
              sending: false,
              error: messageOf(error) || t(props.panel, "panel.accounts.smsCaptchaFailed", "人机验证失败，请重试"),
            };
          }
        } finally {
          if (epoch === smsEpoch) smsSending.value = false;
        }
      }

      function handleSmsCaptchaMessage(event) {
        const data = event?.data;
        if (!data || typeof data !== "object" || data.kind !== SMS_CAPTCHA_KIND) return;
        const captcha = smsCaptcha.value;
        if (!captcha || String(data.nonce || "") !== captcha.nonce) return;
        // 只接受当前验证码 iframe 发出的消息：沙箱为不透明源，event.origin 是 "null"，
        // 不能用它做身份，改用 event.source 核对到具体 iframe 窗口。
        const frame = smsCaptchaFrame.value;
        if (!frame || event.source !== frame.contentWindow) return;
        if (data.state === "ready") {
          clearSmsCaptchaTimer();
          smsCaptcha.value = { ...captcha, ready: true };
        } else if (data.state === "success" && data.solution && typeof data.solution === "object") {
          clearSmsCaptchaTimer();
          void submitSmsCaptcha(data.solution);
        } else if (data.state === "error") {
          clearSmsCaptchaTimer();
          smsCaptcha.value = {
            ...captcha,
            ready: false,
            error: t(props.panel, "panel.accounts.smsCaptchaLoadFailed", "人机验证加载失败，请检查网络后重试"),
          };
        } else if (data.state === "closed") {
          clearSmsCaptchaTimer();
          // 提交在途时关闭子框不销毁外层弹窗，等请求结果决定下一步。
          if (!captcha.sending) closeSmsCaptcha();
        }
      }

      async function submitSmsLogin() {
        if (!editable.value || smsSubmitting.value || smsSending.value) return;
        const account = managedAccount.value;
        if (!account) return;
        const epoch = smsEpoch;
        const sessionId = smsSession.value;
        const code = smsCode.value.trim();
        if (!sessionId) {
          loginError.value = t(props.panel, "panel.accounts.smsSendFirst", "先发送验证码");
          return;
        }
        // 会话归属先于「是否已发码」判断：表单里残留别的账号或别的手机号的
        // 会话时，提示重新发送比笼统说先发送验证码更能指明该怎么做。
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
        if (!smsSent.value) {
          loginError.value = t(props.panel, "panel.accounts.smsSendFirst", "先发送验证码");
          return;
        }
        if (!/^\d{6}$/.test(code)) {
          loginError.value = t(props.panel, "panel.accounts.smsCodeInvalid", "请输入六位短信验证码");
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
          invalidateDerivedData();
          notify(saved.message || t(props.panel, "panel.accounts.loginSuccess", "Token 已获取并保存"));
          resetCredentialLogin();
        } catch (error) {
          if (epoch !== smsEpoch || managedUid.value !== account.uid) return;
          if (error && error.sessionExpired) clearSmsSession();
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
          await api("POST", "/accounts/delete", { uid: account.uid });
          notify(t(props.panel, "panel.accounts.deleted", "账号已删除"));
          if (managedUid.value === account.uid) closeManage(true);
          await loadAccounts();
          invalidateDerivedData();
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
          // 本轮提示保留在 toast；结果区重新读取日报，空跑或只处理部分账号时
          // 不会用本轮返回覆盖当天已有结果。
          notify(data.message || t(props.panel, "panel.sign.done", "签到完成"));
          await loadLastResult();
          await loadAccounts();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          signing.value = false;
        }
      }

      async function queryNotes() {
        const requestId = ++notesRequestSeq;
        notesLoading.value = true;
        notesError.value = "";
        try {
          const data = await api("POST", "/notes/query", {});
          if (requestId !== notesRequestSeq) return;
          notes.value = Array.isArray(data.data) ? data.data : [];
          notesLoaded = true;
        } catch (error) {
          if (requestId !== notesRequestSeq) return;
          notesError.value = messageOf(error);
        } finally {
          if (requestId === notesRequestSeq) notesLoading.value = false;
        }
      }

      async function loadGachaGames() {
        if (feature("gacha") !== "ready") return;
        if (gachaGamesLoading.value) return;
        gachaGamesLoading.value = true;
        gachaGamesError.value = "";
        try {
          const data = await api("GET", "/gacha/games");
          gachaGames.value = Array.isArray(data.games) ? data.games.filter(name => typeof name === "string" && name) : [];
          gachaGamesLoaded.value = true;
          if (!gachaGames.value.includes(gachaGame.value)) {
            gachaGame.value = gachaGames.value[0] || "";
          }
          if (!gachaGame.value) gachaData.value = null;
        } catch (error) {
          gachaGames.value = [];
          gachaGamesError.value = messageOf(error) || t(props.panel, "panel.gacha.gamesFailed", "抽卡游戏能力读取失败");
        } finally {
          gachaGamesLoading.value = false;
        }
      }

      function gachaGameAvailable() {
        return Boolean(gachaGame.value) && gachaGames.value.includes(gachaGame.value);
      }

      function gachaFetchAccounts() {
        if (!gachaGameAvailable()) return [];
        // 账号来源必须是已登录对应社区凭据的账号：明日方舟抽卡读取依赖森空岛凭据。
        return accounts.value.filter(account => (Array.isArray(account.configured) ? account.configured : []).includes("SklandToken"));
      }

      async function queryGacha(page = 1, criteriaOverride = null) {
        // 翻页（包括返回第 1 页）沿用上一次已提交的查询条件；筛选输入框的改动
        // 只有点「查询」才生效，否则回第 1 页会拿未提交的新筛选条件请求旧结果集。
        const criteria = criteriaOverride
          || (page > 1 && gachaApplied ? gachaApplied : { game: gachaGame.value, playerUid: gachaUid.value.trim(), pool: gachaPool.value.trim() });
        if (!criteria.game || !gachaGames.value.includes(criteria.game)) {
          gachaError.value = t(props.panel, "panel.gacha.gameRequired", "请选择可用的游戏");
          return;
        }
        const requestId = ++gachaRequestSeq;
        gachaLoading.value = true;
        gachaError.value = "";
        try {
          const data = await api("POST", "/gacha/query", {
            ...criteria,
            page,
            pageSize: gachaPageSize,
          });
          if (requestId !== gachaRequestSeq) return;
          gachaApplied = criteria;
          gachaPage.value = page;
          gachaData.value = data;
        } catch (error) {
          if (requestId !== gachaRequestSeq) return;
          gachaError.value = messageOf(error);
          gachaData.value = null;
        } finally {
          if (requestId === gachaRequestSeq) gachaLoading.value = false;
        }
      }

      async function fetchGacha() {
        if (!editable.value || gachaLoading.value) return;
        if (!gachaGameAvailable()) {
          gachaError.value = t(props.panel, "panel.gacha.gameRequired", "请选择可用的游戏");
          return;
        }
        if (!gachaFetchAccounts().some(account => account.uid === gachaAccount.value)) {
          gachaError.value = t(props.panel, "panel.gacha.accountRequired", "先选择已登录森空岛的账号");
          return;
        }
        if (!gachaUid.value.trim()) {
          gachaError.value = t(props.panel, "panel.gacha.uidRequired", "先填写游戏 UID");
          return;
        }
        const criteria = { game: gachaGame.value, playerUid: gachaUid.value.trim(), pool: gachaPool.value.trim() };
        gachaLoading.value = true;
        gachaError.value = "";
        try {
          const data = await api("POST", "/gacha/fetch", {
            game: criteria.game,
            accountUid: gachaAccount.value,
            playerUid: criteria.playerUid,
            maxPages: 100,
          });
          notify(
            t(props.panel, "panel.gacha.fetchDone", "读取完成：新增 {added} 条，共 {fetched} 条")
              .replace("{added}", String(data.added ?? 0))
              .replace("{fetched}", String(data.fetched ?? 0)),
          );
          await queryGacha(1, criteria);
        } catch (error) {
          gachaError.value = messageOf(error);
        } finally {
          gachaLoading.value = false;
        }
      }

      async function loadTokenStatus() {
        const requestId = ++tokenRequestId;
        tokenLoading.value = true;
        tokenError.value = "";
        try {
          const data = await api("POST", "/token/status", {});
          if (requestId !== tokenRequestId) return;
          tokenRows.value = Array.isArray(data.data) ? data.data : [];
          tokenLoaded.value = true;
        } catch (error) {
          if (requestId !== tokenRequestId) return;
          tokenRows.value = [];
          tokenError.value = messageOf(error) || t(props.panel, "panel.token.loadFailed", "凭据状态读取失败");
        } finally {
          if (requestId === tokenRequestId) tokenLoading.value = false;
        }
      }

      function tokenRefreshableFields() {
        const credential = metadata.value?.credentials || [];
        return new Set(credential.filter(item => Array.isArray(item.actions) && item.actions.includes("refresh")).map(item => item.field));
      }

      function tokenAccountRefreshable() {
        if (!tokenAccount.value) return false;
        const row = tokenRows.value.find(item => item.uid === tokenAccount.value);
        if (!row) return false;
        const refreshable = tokenRefreshableFields();
        return (Array.isArray(row.items) ? row.items : []).some(item => item.configured && refreshable.has(item.field));
      }

      async function refreshToken() {
        if (!editable.value || tokenRefreshing.value) return;
        if (!tokenAccount.value) return notify(t(props.panel, "panel.token.selectAccount", "先选择账号"), true);
        if (!tokenLoaded.value) return notify(t(props.panel, "panel.token.loadFirst", "先盘点状态再刷新凭据"), true);
        if (!tokenAccountRefreshable()) return notify(t(props.panel, "panel.token.notRefreshable", "该账号没有可自动续期的凭据"), true);
        tokenRefreshing.value = true;
        try {
          const data = await api("POST", "/token/refresh", { accountUid: tokenAccount.value });
          notify(data.message || t(props.panel, "panel.token.refreshed", "刷新完成"));
          await Promise.allSettled([loadTokenStatus(), loadAccounts()]);
          invalidateNotesCache();
        } catch (error) {
          notify(messageOf(error), true);
        } finally {
          tokenRefreshing.value = false;
        }
      }

      function statusLabel(status) {
        if (status === "成功") return t(props.panel, "panel.sign.ok", "成功");
        if (status === "已签到") return t(props.panel, "panel.result.already", "已签到");
        if (status === "跳过") return t(props.panel, "panel.sign.skipped", "跳过");
        if (status === "待验证") return t(props.panel, "panel.sign.pending", "待验证");
        if (status === "失败" || !status) return t(props.panel, "panel.sign.failed", "失败");
        return status;
      }

      function formatResultTime(value) {
        if (!value) return "";
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) return String(value);
        return date.toLocaleString(panelLocale(props.panel), { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
      }


      const A = antd;
      const I = icons;
      const activeModule = ref("results");
      const noteSelection = ref({});

      function iconEl(name, extra) {
        const C = I ? I[name] : null;
        return C ? h(C, extra || {}) : null;
      }

      function renderAlert(opts) {
        const alertProps = { type: opts.type || "error", showIcon: true, message: opts.message };
        if (opts.description) alertProps.description = opts.description;
        const slots = {};
        if (opts.action) slots.action = () => opts.action;
        return h(A.Alert, alertProps, slots);
      }

      function renderPageHeader(meta, actions) {
        return h("header", { class: "sf-page-head" }, [
          h("div", { class: "sf-page-heading" }, [
            h("h2", { class: "sf-page-title" }, t(props.panel, meta.titleKey, meta.titleFallback)),
            h("p", { class: "sf-page-desc" }, t(props.panel, meta.descKey, meta.descFallback)),
          ]),
          actions && actions.length ? h("div", { class: "sf-page-actions" }, actions) : null,
        ]);
      }

      const modules = computed(() => {
        void props.panel.locale?.value;
        return MODULE_DEFS.filter(item => {
          if (item.key === "results" || item.key === "accounts" || item.key === "settings") return true;
          return feature(item.key) === "ready";
        });
      });

      const activeModuleMeta = computed(() => {
        const list = modules.value;
        return list.find(item => item.key === activeModule.value) || list[0];
      });

      function setActiveModule(key) {
        activeModule.value = key;
        if (key === "notes" && !notesLoaded && !notesLoading.value && feature("notes") === "ready") void queryNotes();
        if (key === "gacha" && !gachaGamesLoaded.value && !gachaGamesLoading.value && feature("gacha") === "ready") void loadGachaGames();
        if (key === "token" && !tokenLoaded.value && !tokenLoading.value && feature("token") === "ready") void loadTokenStatus();
      }

      function statusColor(status) {
        if (status === "成功" || status === "已签到") return "success";
        if (status === "跳过") return "default";
        if (status === "待验证") return "warning";
        return "error";
      }

      function noteStatusLabel(status) {
        if (status === "success") return t(props.panel, "panel.notes.status.success", "已获取");
        if (status === "empty") return t(props.panel, "panel.notes.status.empty", "暂无数据");
        if (status === "limited") return t(props.panel, "panel.notes.status.limited", "受限");
        if (status === "unavailable") return t(props.panel, "panel.notes.status.unavailable", "暂不可用");
        if (status === "failed") return t(props.panel, "panel.notes.status.failed", "获取失败");
        return String(status || "");
      }

      function noteStatusColor(status) {
        if (status === "success") return "success";
        if (status === "empty") return "default";
        if (status === "limited" || status === "unavailable") return "warning";
        return "error";
      }

      // ── 签到结果 ────────────────────────────────────────────────────────

      function normalizeResultRows() {
        const rows = Array.isArray(lastResult.value?.results) ? lastResult.value.results : [];
        return rows.filter(item => item && typeof item === "object");
      }

      // 按「平台 → 账号 → 任务/角色」组结果：账号归属、角色名/Role UID、具体任务、详情分项
      // 与执行时间都要独立呈现，不能只按平台平铺一行。
      const resultGroups = computed(() => {
        void props.panel.locale?.value;
        const groups = new Map();
        for (const item of normalizeResultRows()) {
          const platform = item.platform || t(props.panel, "panel.result.ungrouped", "未分组");
          const accountKey = String(item.account_uid || item.account || "");
          if (!groups.has(platform)) groups.set(platform, { platform, accounts: new Map() });
          const platformGroup = groups.get(platform);
          if (!platformGroup.accounts.has(accountKey)) {
            platformGroup.accounts.set(accountKey, { key: accountKey, items: [] });
          }
          platformGroup.accounts.get(accountKey).items.push(item);
        }
        return [...groups.values()].map(platformGroup => ({
          platform: platformGroup.platform,
          accounts: [...platformGroup.accounts.values()].map(accountGroup => {
            const flat = [];
            for (const item of accountGroup.items) {
              const details = Array.isArray(item.details) && item.details.length ? item.details : [];
              const optional = Boolean(item.optional || item._optional);
              if (details.length) {
                for (const detail of details) flat.push({ ...item, optional, status: detail.status || item.status, reward: String(detail.reward ?? ""), reason: String(detail.reason ?? ""), kind: detail.kind || "game", hasDetails: true });
              } else {
                flat.push({ ...item, optional, kind: "game", hasDetails: false });
              }
            }
            return { ...accountGroup, flat };
          }),
        }));
      });

      function resultStatusRank(status) {
        if (status === "失败" || !["成功", "已签到", "跳过", "待验证"].includes(status)) return 4;
        if (status === "待验证") return 3;
        if (status === "跳过") return 2;
        return 1;
      }

      function accountResultState(accountGroup) {
        // 必做项决定账号状态；可选任务（如米游币）异常只作为附加提示，不把整账号标成失败。
        const required = accountGroup.flat.filter(item => !item.optional);
        const optional = accountGroup.flat.filter(item => item.optional);
        const optionalIssue = optional.some(item => resultStatusRank(item.status) >= 3);
        // 账号只有可选任务（没有必做项）时，可选异常不能按失败/待验证处理，统一归为「仅可选任务异常」。
        if (!required.length) {
          if (!accountGroup.flat.length) return { label: t(props.panel, "panel.sign.skipped", "跳过"), color: "default" };
          if (optionalIssue) return { label: t(props.panel, "panel.result.stateOptionalOnly", "仅可选任务异常"), color: "warning" };
          return optional.some(item => resultStatusRank(item.status) === 2)
            ? { label: t(props.panel, "panel.sign.skipped", "跳过"), color: "default" }
            : { label: t(props.panel, "panel.sign.ok", "成功"), color: "success" };
        }
        const worst = required.reduce((max, item) => Math.max(max, resultStatusRank(item.status)), 1);
        if (worst >= 4) return { label: t(props.panel, "panel.sign.failed", "失败"), color: "error" };
        if (worst === 3) return { label: t(props.panel, "panel.sign.pending", "待验证"), color: "warning" };
        if (worst === 2) return { label: t(props.panel, "panel.sign.skipped", "跳过"), color: "default" };
        if (optionalIssue) return { label: t(props.panel, "panel.result.stateOptionalIssues", "已完成 · 可选异常"), color: "warning" };
        return { label: t(props.panel, "panel.sign.ok", "成功"), color: "success" };
      }

      function resultAccountName(accountGroup) {
        const match = accounts.value.find(account => account.uid === accountGroup.key);
        if (match && match.name) return match.name;
        const first = accountGroup.items[0] || {};
        return String(first.account || accountGroup.key || t(props.panel, "panel.accounts.unnamed", "未命名账号"));
      }

      function resultRoleText(item) {
        if (item.role) return item.role;
        if (item.roleUid) return "";
        return "";
      }

      function resultRowNode(item, index) {
        const optional = Boolean(item.optional || item._optional);
        const kindLabel = optional
          ? t(props.panel, "panel.result.optionalTask", "可选任务")
          : item.hasDetails
            ? (item.kind === "community" ? t(props.panel, "panel.result.communityTask", "社区任务") : t(props.panel, "panel.result.gameTask", "游戏签到"))
            : "";
        const role = resultRoleText(item);
        const time = formatResultTime(item.time || lastResult.value?.finishedAt || "");
        // 账号组标题已显示账号名；行内仅在缺 account_uid 或带角色标签时补账号，避免每行重复。
        const showInlineAccount = Boolean(item.account) && !role && !item.account_uid;
        return h("div", { class: "sf-result-row", key: index }, [
          h(A.Tag, { color: statusColor(item.status) }, () => statusLabel(item.status)),
          h("div", { class: "sf-result-main" }, [
            h("div", { class: "sf-result-line" }, [
              kindLabel ? h(A.Tag, { color: optional ? "gold" : "default", class: "sf-result-kind" }, () => kindLabel) : null,
              h("strong", { class: "sf-result-game" }, item.game || "-"),
              role ? h("span", { class: "sf-result-role" }, role) : null,
              item.roleUid ? h("span", { class: "sf-result-uid" }, "UID " + item.roleUid) : null,
              showInlineAccount ? h("span", { class: "sf-result-account" }, item.account) : null,
              item.reward ? h("span", { class: "sf-result-reward" }, t(props.panel, "panel.result.reward", "奖励") + " " + item.reward) : null,
              time ? h("span", { class: "sf-result-time sf-meta-text" }, time) : null,
            ]),
            item.reason ? h("div", { class: "sf-result-reason" }, item.reason) : null,
          ]),
        ]);
      }

      function renderResults() {
        const results = normalizeResultRows();
        if (!results.length) return h(A.Empty, { description: t(props.panel, "panel.result.empty", "暂无签到结果") });
        return h("div", { class: "sf-page-body" }, resultGroups.value.map(platformGroup => {
          const allItems = platformGroup.accounts.flatMap(account => account.flat);
          const required = allItems.filter(item => !item.optional);
          const optionalFailed = allItems.filter(item => item.optional && resultStatusRank(item.status) >= 3).length;
          const failed = required.filter(item => resultStatusRank(item.status) >= 4).length;
          const pending = required.filter(item => item.status === "待验证").length;
          const skipped = required.filter(item => item.status === "跳过").length;
          const baseLabel = failed
            ? t(props.panel, "panel.result.groupFailed", "{count} 项失败").replace("{count}", String(failed))
            : pending
              ? t(props.panel, "panel.result.groupPending", "{count} 项待验证").replace("{count}", String(pending))
              : skipped
                ? t(props.panel, "panel.result.groupSkipped", "{count} 项跳过").replace("{count}", String(skipped))
                : t(props.panel, "panel.result.groupOk", "全部成功");
          const optionalLabel = t(props.panel, "panel.result.optionalIssues", "可选异常 {count}").replace("{count}", String(optionalFailed));
          const summaryLabel = optionalFailed
            ? (failed || pending || skipped ? baseLabel + " · " + optionalLabel : optionalLabel)
            : baseLabel;
          const color = failed ? "error" : (pending || skipped || optionalFailed) ? "warning" : "success";
          return h(A.Card, { class: "sf-result-group", bordered: false, key: platformGroup.platform }, {
            title: () => h("div", { class: "sf-result-group-title" }, [
              h("strong", {}, platformGroup.platform),
              h("span", { class: "sf-meta-text" }, allItems.length + " " + t(props.panel, "panel.result.count", "条签到结果")),
            ]),
            extra: () => h(A.Tag, { color }, () => summaryLabel),
            default: () => h("div", { class: "sf-result-accounts" }, platformGroup.accounts.map(accountGroup => {
              const state = accountResultState(accountGroup);
              return h("section", { class: "sf-result-account-group", key: accountGroup.key || accountGroup.items[0]?.account || "account" }, [
                h("header", { class: "sf-result-account-group-head" }, [
                  h("span", { class: "sf-result-account-group-name" }, resultAccountName(accountGroup)),
                  h(A.Tag, { color: state.color }, () => state.label),
                ]),
                h("div", { class: "sf-result-rows" }, accountGroup.flat.map((item, index) => resultRowNode(item, index))),
              ]);
            })),
          });
        }));
      }

      function renderResultsPage() {
        const meta = activeModuleMeta.value;
        const summary = resultSummary.value;
        const finishedAt = formatResultTime(lastResult.value?.finishedAt);
        const settings = signSettings.value;
        const actions = editable.value ? [
          h(A.Checkbox, { checked: forceSign.value, disabled: signing.value, "onUpdate:checked": value => { forceSign.value = Boolean(value); } }, () => t(props.panel, "panel.sign.force", "强制重签")),
          h(A.Button, { type: "primary", loading: signing.value, icon: iconEl("ThunderboltOutlined"), onClick: runSign }, () => signing.value ? t(props.panel, "panel.sign.running", "签到中…") : t(props.panel, "panel.sign.run", "立即签到")),
        ] : [];
        const chips = [
          h(A.Tag, { color: "default", key: "total" }, () => t(props.panel, "panel.sign.total", "结果") + " " + summary.total),
          h(A.Tag, { color: "success", key: "ok" }, () => t(props.panel, "panel.sign.ok", "成功") + " " + summary.ok),
          summary.skipped ? h(A.Tag, { color: "default", key: "skipped" }, () => t(props.panel, "panel.sign.skipped", "跳过") + " " + summary.skipped) : null,
          summary.pending ? h(A.Tag, { color: "warning", key: "pending" }, () => t(props.panel, "panel.sign.pending", "待验证") + " " + summary.pending) : null,
          h(A.Tag, { color: summary.failed ? "error" : "default", key: "failed" }, () => t(props.panel, "panel.sign.failed", "失败") + " " + summary.failed),
          summary.optionalFailed ? h(A.Tag, { color: "warning", key: "optional" }, () => t(props.panel, "panel.result.optionalIssues", "可选异常 {count}").replace("{count}", String(summary.optionalFailed))) : null,
          finishedAt ? h("span", { class: "sf-meta-text sf-summary-time" }, t(props.panel, "panel.result.executedAt", "执行于") + " " + finishedAt) : null,
          settings ? h(A.Tag, { color: settings.enabled ? "processing" : "default", key: "schedule" }, () => settings.enabled ? t(props.panel, "panel.sign.schedule", "自动签到") + " " + settings.time : t(props.panel, "panel.settings.badgeOff", "已暂停")) : null,
        ];
        let body;
        if (resultError.value && !lastResult.value) {
          body = renderAlert({
            message: t(props.panel, "panel.result.loadFailed", "签到结果读取失败") + "：" + resultError.value,
            action: h(A.Button, { size: "small", loading: resultLoading.value, onClick: loadLastResult }, () => t(props.panel, "panel.common.retry", "重试")),
          });
        } else if (resultLoading.value && !lastResult.value) {
          body = h("div", { class: "sf-state" }, [h(A.Spin)]);
        } else {
          body = h("div", { class: "sf-page-body" }, [
            resultError.value ? renderAlert({
              type: "warning",
              message: t(props.panel, "panel.result.refreshFailed", "签到结果刷新失败，当前显示上次结果") + "：" + resultError.value,
              action: h(A.Button, { size: "small", loading: resultLoading.value, onClick: loadLastResult }, () => t(props.panel, "panel.common.retry", "重试")),
            }) : null,
            renderResults(),
          ]);
        }
        return h("div", { class: "sf-page" }, [
          renderPageHeader(meta, actions),
          lastResult.value ? h("div", { class: "sf-summary-row" }, chips) : null,
          body,
        ]);
      }

      // ── 社区账号 ────────────────────────────────────────────────────────

      function renderAccountCard(account) {
        const configured = Array.isArray(account.configured) ? account.configured : [];
        const initials = String(account.name || "S").trim().slice(0, 1).toUpperCase();
        const credentialSummary = t(props.panel, "panel.accounts.credentialSummary", "{configured}/{total} 项凭据")
          .replace("{configured}", String(configured.length))
          .replace("{total}", String(credentialFields.value.length));
        const disabledGames = Object.entries(account.games && typeof account.games === "object" ? account.games : {})
          .filter(([, enabled]) => enabled === false)
          .map(([key]) => key);
        const mutating = accountMutating.value === account.uid;
        const actions = [];
        if (editable.value) {
          if (disabledGames.length) {
            actions.push(h(A.Button, {
              size: "small",
              loading: mutating,
              title: t(props.panel, "panel.accounts.restoreGamesHint", "旧版本关闭的游戏会重新参与签到"),
              onClick: () => restoreGames(account),
            }, () => t(props.panel, "panel.accounts.restoreGames", "恢复全部游戏")));
          }
          if (!account.enabled) {
            actions.push(h(A.Button, { size: "small", loading: mutating, onClick: () => enableAccount(account) }, () => t(props.panel, "panel.accounts.enable", "启用账号")));
          }
          actions.push(h(A.Button, { size: "small", type: "primary", ghost: true, onClick: () => openManage(account) }, () => t(props.panel, "panel.accounts.manage", "填入凭证")));
        }
        return h(A.Card, { class: "sf-account-card", bordered: false, key: account.uid }, {
          title: () => h("div", { class: "sf-account-title" }, [
            h(A.Avatar, { size: 30, class: "sf-account-avatar" }, () => initials),
            h("span", { class: "sf-account-name" }, account.name || t(props.panel, "panel.accounts.unnamed", "未命名账号")),
            account.enabled ? null : h(A.Tag, { key: "disabled" }, () => t(props.panel, "panel.accounts.disabled", "已停用")),
            account.coinBlockedOn ? h(A.Tag, { color: "warning", key: "coin" }, () => t(props.panel, "panel.accounts.coinBlockedBadge", "米游币待验证")) : null,
          ]),
          extra: actions.length ? () => h(A.Space, { size: 6, wrap: true }, () => actions) : undefined,
          default: () => [
            h("div", { class: "sf-account-meta" }, [
              h("span", {}, t(props.panel, "panel.accounts.lastSigned", "最近签到") + " " + (account.lastSignedOn || t(props.panel, "panel.accounts.never", "从未"))),
              h("span", { class: "sf-meta-dot" }, "·"),
              h("span", {}, credentialSummary),
            ]),
            h("div", { class: "sf-account-tags" }, [
              ...prioritizeConfiguredFields(credentialFields.value, configured).map(item =>
                h(A.Tag, { color: configured.includes(item.field) ? "success" : "default", key: item.field }, () => labelFor(item.field))
              ),
              disabledGames.length
                ? h(A.Tag, { key: "games" }, () => t(props.panel, "panel.accounts.disabledGamesCount", "{count} 个游戏关闭").replace("{count}", String(disabledGames.length)))
                : null,
            ]),
          ],
        });
      }

      function renderAccountsPage() {
        const meta = activeModuleMeta.value;
        const actions = [
          h(A.Button, { icon: iconEl("ReloadOutlined"), loading: accountsLoading.value, onClick: loadAccounts }, () => t(props.panel, "panel.common.refresh", "刷新")),
        ];
        if (editable.value) {
          actions.push(h(A.Input, {
            class: "sf-new-name",
            value: newName.value,
            maxlength: 40,
            placeholder: t(props.panel, "panel.accounts.newPlaceholder", "新账号名称"),
            "aria-label": t(props.panel, "panel.accounts.accountName", "账号名称"),
            "onUpdate:value": value => { newName.value = String(value ?? ""); },
          }));
          actions.push(h(A.Button, { type: "primary", icon: iconEl("PlusOutlined"), loading: accountCreating.value, disabled: !editable.value || accountCreating.value, onClick: createAccount }, () => accountCreating.value ? t(props.panel, "panel.common.saving", "保存中…") : t(props.panel, "panel.accounts.create", "新建账号")));
        }
        let body;
        if (accountsError.value) {
          body = renderAlert({
            message: accountsError.value,
            action: h(A.Button, { size: "small", onClick: loadAccounts }, () => t(props.panel, "panel.common.retry", "重试")),
          });
        } else if (!accountsLoaded.value) {
          // 首次加载尚未完成（accountsLoading 可能尚未置位）先显示加载态，不把「还没加载」当成空列表。
          body = h("div", { class: "sf-state" }, [h(A.Spin)]);
        } else if (accounts.value.length) {
          body = h("div", { class: "sf-account-grid" }, accounts.value.map(renderAccountCard));
        } else {
          body = h(A.Empty, { description: editable.value ? t(props.panel, "panel.accounts.empty", "还没有账号，先新建一个。") : t(props.panel, "panel.accounts.emptyReadonly", "还没有账号；当前页面只读，无法新建。") });
        }
        return h("div", { class: "sf-page" }, [renderPageHeader(meta, actions), body]);
      }

      // ── 日常便笺 ────────────────────────────────────────────────────────

      const noteGroups = computed(() => {
        void props.panel.locale?.value;
        const rows = Array.isArray(notes.value) ? notes.value : [];
        const groups = new Map();
        for (const item of rows) {
          const game = String(item.game || item.gameName || "").trim() || t(props.panel, "panel.notes.ungrouped", "未分组");
          if (!groups.has(game)) groups.set(game, []);
          groups.get(game).push(item);
        }
        return [...groups.entries()].map(([game, items]) => ({ game, items }));
      });

      function noteItemKey(item, index) {
        // 同一社区账号下同一游戏可能有多个角色：键必须同时包含账号、区服与角色，
        // 不能只用 accountUid，否则同账号多角色会选中同一条快照。
        const parts = [item.platform || "", item.game || "", item.accountUid || item.account || "", item.server || "", item.roleUid || item.roleName || ""];
        const stable = parts.some(part => String(part || "").trim());
        return stable ? parts.map(part => String(part || "")).join("|") : "index:" + index;
      }

      function selectedNote(group) {
        const picked = noteSelection.value[group.game];
        const found = group.items.find((item, index) => noteItemKey(item, index) === picked);
        return found || group.items[0];
      }

      function noteOptions(group) {
        return group.items.map((item, index) => ({
          value: noteItemKey(item, index),
          label: [
            item.roleName || item.account || item.accountUid || t(props.panel, "panel.accounts.unnamed", "未命名账号"),
            item.roleName && item.account && item.account !== item.roleName ? item.account : "",
            item.server || "",
            item.roleUid ? "UID " + item.roleUid : "",
          ].filter(Boolean).join(" · "),
        }));
      }

      function renderNoteResource(resource, index) {
        const name = resource.name || "";
        const target = Number(resource.target || 0);
        const current = Number(resource.current || 0);
        const status = resource.status || resource.value || "";
        const paired = target > 0;
        const percent = paired ? Math.min(100, Math.max(0, Math.round((current / target) * 100))) : 0;
        return h("div", { class: "sf-note-resource", key: name + "-" + index }, [
          h("div", { class: "sf-note-resource-head" }, [
            h("span", { class: "sf-note-resource-name" }, name),
            paired ? h("strong", { class: "sf-note-resource-value" }, current + " / " + target) : h("span", { class: "sf-note-resource-value" }, status),
          ]),
          paired ? h(A.Progress, { percent, showInfo: false, strokeWidth: 6, strokeColor: "var(--ant-color-primary)", trailColor: "var(--ant-color-fill-secondary)" }) : null,
          paired && status ? h("span", { class: "sf-note-resource-status" }, status) : null,
        ]);
      }

      function renderNoteTask(task, index) {
        const done = task.done === true || task.status === "完成" || task.status === "已完成";
        return h("div", { class: "sf-note-task", key: (task.name || task.title || "task") + "-" + index }, [
          iconEl(done ? "CheckCircleOutlined" : "ClockCircleOutlined", { class: ["sf-note-task-icon", done ? "is-done" : ""] }),
          h("span", { class: "sf-note-task-name" }, task.name || task.title || t(props.panel, "panel.gacha.task", "任务")),
          h("span", { class: "sf-note-task-status" }, task.status ?? task.progress ?? ""),
        ]);
      }

      function renderNoteCard(group) {
        const snapshot = selectedNote(group);
        const index = group.items.indexOf(snapshot);
        const rawGame = String(group.game || "");
        const bgKey = NOTE_GAME_KEYS[rawGame] || NOTE_GAME_KEYS[rawGame.toLowerCase()] || "";
        const resources = Array.isArray(snapshot.resources) ? snapshot.resources : [];
        const tasks = Array.isArray(snapshot.tasks) ? snapshot.tasks : [];
        return h("article", { class: ["sf-note-card", bgKey ? "sf-note-bg--" + bgKey : ""], key: group.game }, [
          h("div", { class: "sf-note-banner" }, [
            h("div", { class: "sf-note-heading" }, [
              h("h3", { class: "sf-note-title" }, group.game),
              h(A.Tag, { color: noteStatusColor(snapshot.status), class: "sf-note-status" }, () => noteStatusLabel(snapshot.status)),
            ]),
          ]),
          h("div", { class: "sf-note-body" }, [
            h(A.Select, {
              class: "sf-note-account",
              value: noteItemKey(snapshot, index),
              options: noteOptions(group),
              showSearch: true,
              optionFilterProp: "label",
              "aria-label": t(props.panel, "panel.notes.selectAccount", "选择账号"),
              "onUpdate:value": value => { noteSelection.value = { ...noteSelection.value, [group.game]: String(value ?? "") }; },
            }),
            snapshot.reason ? renderAlert({ type: snapshot.status === "failed" ? "error" : "warning", message: snapshot.reason }) : null,
            resources.length ? h("div", { class: "sf-note-resources" }, resources.map((item, idx) => renderNoteResource(item, idx))) : null,
            tasks.length ? h("div", { class: "sf-note-tasks" }, tasks.map((task, idx) => renderNoteTask(task, idx))) : null,
            h("div", { class: "sf-note-foot" }, [
              snapshot.platform ? h(A.Tag, { key: "platform" }, () => snapshot.platform) : null,
              snapshot.updatedAt ? h("span", { class: "sf-meta-text sf-note-updated" }, t(props.panel, "panel.notes.updatedAt", "更新于") + " " + formatResultTime(snapshot.updatedAt)) : null,
            ]),
          ]),
        ]);
      }

      function renderNotesPage() {
        const meta = activeModuleMeta.value;
        const actions = feature("notes") === "ready" ? [
          h(A.Button, { icon: iconEl("ReloadOutlined"), loading: notesLoading.value, onClick: () => queryNotes() }, () => t(props.panel, "panel.notes.query", "查询便笺")),
        ] : [];
        let body;
        if (feature("notes") !== "ready") {
          body = h(A.Empty, { description: t(props.panel, "panel.notes.unavailable", "日常便笺插件未启用") });
        } else if (notesError.value) {
          body = renderAlert({
            message: notesError.value,
            action: h(A.Button, { size: "small", onClick: () => queryNotes() }, () => t(props.panel, "panel.common.retry", "重试")),
          });
        } else if (notes.value === null && notesLoading.value) {
          body = h("div", { class: "sf-state" }, [h(A.Spin)]);
        } else if (notes.value === null) {
          body = h(A.Empty, { description: t(props.panel, "panel.notes.hint", "点击查询读取当前账号的日常便笺。") });
        } else if (!noteGroups.value.length) {
          body = h(A.Empty, { description: t(props.panel, "panel.notes.empty", "没有查询到便笺。") });
        } else {
          body = h("div", { class: "sf-note-grid" }, noteGroups.value.map(renderNoteCard));
        }
        return h("div", { class: "sf-page" }, [renderPageHeader(meta, actions), body]);
      }

      // ── 抽卡记录 ────────────────────────────────────────────────────────

      function renderGachaPage() {
        const meta = activeModuleMeta.value;
        const gameOptions = gachaGames.value.map(game => ({ value: game, label: t(props.panel, "panel.games." + game, game) }));
        const fetchAccounts = gachaFetchAccounts();
        const accountOptions = fetchAccounts.map(account => ({ value: account.uid, label: account.name }));
        const gameAvailable = gachaGameAvailable();
        const blocked = !gachaGamesLoaded.value || gachaGamesLoading.value || Boolean(gachaGamesError.value) || !gachaGames.value.length || !gameAvailable;
        const form = h(A.Card, { class: "sf-gacha-form-card", bordered: false }, {
          default: () => [
            gachaGamesError.value ? renderAlert({
              message: t(props.panel, "panel.gacha.gamesFailed", "抽卡游戏能力读取失败") + "：" + gachaGamesError.value,
              action: h(A.Button, { size: "small", onClick: loadGachaGames }, () => t(props.panel, "panel.common.retry", "重试")),
            }) : null,
            gachaGamesLoaded.value && !gachaGamesLoading.value && !gachaGamesError.value && !gachaGames.value.length
              ? renderAlert({ type: "info", message: t(props.panel, "panel.gacha.noGames", "当前没有已接通协议的抽卡游戏") })
              : null,
            h("div", { class: "sf-gacha-form" }, [
              h(A.Select, {
                class: "sf-gacha-game",
                value: gachaGame.value || undefined,
                options: gameOptions,
                placeholder: t(props.panel, "panel.gacha.game", "游戏"),
                "aria-label": t(props.panel, "panel.gacha.game", "游戏"),
                disabled: !gachaGames.value.length || gachaLoading.value,
                "onUpdate:value": value => { gachaGame.value = String(value ?? ""); gachaData.value = null; gachaPage.value = 1; },
              }),
              h(A.Input, {
                class: "sf-gacha-uid",
                value: gachaUid.value,
                placeholder: t(props.panel, "panel.gacha.playerUid", "游戏 UID"),
                "aria-label": t(props.panel, "panel.gacha.playerUid", "游戏 UID"),
                "onUpdate:value": value => { gachaUid.value = String(value ?? ""); },
              }),
              h(A.Input, {
                class: "sf-gacha-pool",
                value: gachaPool.value,
                placeholder: t(props.panel, "panel.gacha.pool", "卡池（可留空）"),
                "aria-label": t(props.panel, "panel.gacha.poolName", "卡池"),
                "onUpdate:value": value => { gachaPool.value = String(value ?? ""); },
              }),
              h(A.Button, { type: "primary", loading: gachaLoading.value, disabled: blocked, icon: iconEl("SearchOutlined"), onClick: () => queryGacha(1) }, () => t(props.panel, "panel.gacha.query", "查询")),
            ]),
            h("div", { class: "sf-gacha-fetch" }, [
              h(A.Select, {
                class: "sf-gacha-account",
                value: fetchAccounts.some(account => account.uid === gachaAccount.value) ? gachaAccount.value : undefined,
                options: accountOptions,
                placeholder: t(props.panel, "panel.gacha.selectAccount", "选择森空岛账号"),
                "aria-label": t(props.panel, "panel.gacha.selectAccount", "选择森空岛账号"),
                allowClear: true,
                disabled: !gameAvailable || !accountOptions.length,
                showSearch: true,
                optionFilterProp: "label",
                "onUpdate:value": value => { gachaAccount.value = String(value ?? ""); },
              }),
              h(A.Button, { loading: gachaLoading.value, disabled: !editable.value || blocked || !fetchAccounts.some(account => account.uid === gachaAccount.value), icon: iconEl("CloudDownloadOutlined"), onClick: fetchGacha }, () => t(props.panel, "panel.gacha.fetch", "从账号读取记录")),
              gachaGamesLoaded.value && !gachaGamesError.value && gameAvailable && !fetchAccounts.length ? h("span", { class: "sf-meta-text" }, t(props.panel, "panel.gacha.noSklandAccount", "没有已登录森空岛的账号可用于读取")) : null,
            ]),
            h("p", { class: "sf-meta-text", style: { margin: "8px 0 0" } }, t(props.panel, "panel.gacha.uidHint", "游戏 UID 需手填（当前接口未提供角色列表）；读取时由账号凭据核对角色归属。")),
          ],
        });
        let result = null;
        if (gachaError.value) {
          result = renderAlert({ message: gachaError.value });
        } else if (gachaData.value) {
          const data = gachaData.value;
          const pools = Array.isArray(data.pools) ? data.pools : [];
          const rows = (Array.isArray(data.data) ? data.data : []).map((record, index) => ({
            key: index,
            time: record.time || record.gachaTs || "",
            poolName: record.pool || record.poolName || "",
            rarity: String(record.rarity ?? ""),
            name: record.name || record.charName || "",
          }));
          const columns = ["time", "poolName", "rarity", "name"].map(key => ({
            title: t(props.panel, "panel.gacha." + key, key),
            dataIndex: key,
            key,
          }));
          const total = Number(data.total ?? 0);
          result = h(A.Card, { class: "sf-gacha-result-card", bordered: false }, {
            default: () => [
              h("div", { class: "sf-gacha-summary" }, [
                h("span", { class: "sf-muted" }, t(props.panel, "panel.gacha.summary", "共 {total} 条 · 角色 {players} 个 · 卡池 {pools} 个")
                  .replace("{total}", String(data.total ?? 0))
                  .replace("{players}", String((data.players || []).length))
                  .replace("{pools}", String(pools.length))),
                ...pools.map((pool, index) => h(A.Tag, { key: index, class: "sf-gacha-pool-tag" }, () =>
                  t(props.panel, "panel.gacha.poolMeta", "{name} · {total} 条 · 距上次六星 {pity}")
                    .replace("{name}", String(pool.name || pool.pool || ""))
                    .replace("{total}", String(pool.total ?? 0))
                    .replace("{pity}", String(pool.pity ?? "-")))),
              ]),
              total === 0
                ? h(A.Empty, { description: t(props.panel, "panel.gacha.emptyFiltered", "当前筛选条件下没有抽卡记录") })
                : h(A.Table, {
                    class: "sf-gacha-table",
                    columns,
                    dataSource: rows,
                    size: "small",
                    scroll: { x: "max-content" },
                    pagination: {
                      current: gachaPage.value,
                      pageSize: gachaPageSize,
                      total,
                      showSizeChanger: false,
                      showTotal: (count, range) => range[0] + "-" + range[1] + " / " + count,
                      onChange: page => { void queryGacha(page, gachaApplied); },
                    },
                  }),
            ],
          });
        } else if (!blocked && !gachaLoading.value) {
          result = h(A.Empty, { description: t(props.panel, "panel.gacha.empty", "暂无抽卡记录，可按 UID、卡池筛选查询本地记录，或从账号读取。") });
        }
        return h("div", { class: "sf-page" }, [renderPageHeader(meta, []), form, result]);
      }

      // ── 凭据维护 ────────────────────────────────────────────────────────

      function tokenItemState(item) {
        if (!item.configured) return { label: t(props.panel, "panel.token.unconfigured", "未配置"), color: "default" };
        if (item.checked === false) return { label: t(props.panel, "panel.token.unchecked", "未校验"), color: "default" };
        if (item.valid === true) return { label: t(props.panel, "panel.token.valid", "有效"), color: "success" };
        if (item.valid === false) return { label: t(props.panel, "panel.token.invalid", "已失效"), color: "error" };
        return { label: t(props.panel, "panel.token.configuredOnly", "已配置（未校验）"), color: "default" };
      }

      function renderTokenPage() {
        const meta = activeModuleMeta.value;
        const canRefresh = editable.value && Boolean(tokenAccount.value) && tokenLoaded.value && tokenAccountRefreshable();
        const actions = feature("token") === "ready" ? [
          h(A.Button, { icon: iconEl("SyncOutlined"), loading: tokenLoading.value, onClick: loadTokenStatus }, () => t(props.panel, "panel.token.status", "盘点状态")),
          h(A.Select, {
            class: "sf-token-account",
            value: tokenAccount.value || undefined,
            options: accounts.value.map(account => ({ value: account.uid, label: account.name })),
            placeholder: t(props.panel, "panel.token.selectAccount", "选择账号"),
            "aria-label": t(props.panel, "panel.token.selectAccount", "选择账号"),
            allowClear: true,
            "onUpdate:value": value => { tokenAccount.value = String(value ?? ""); },
          }),
          h(A.Button, { type: "primary", loading: tokenRefreshing.value, disabled: !canRefresh, icon: iconEl("ReloadOutlined"), onClick: refreshToken }, () => t(props.panel, "panel.token.refresh", "刷新凭据")),
        ] : [];
        let body;
        if (feature("token") !== "ready") {
          body = h(A.Empty, { description: t(props.panel, "panel.token.unavailable", "Token 插件未启用") });
        } else if (tokenError.value) {
          body = renderAlert({
            message: t(props.panel, "panel.token.loadFailed", "凭据状态读取失败") + "：" + tokenError.value,
            action: h(A.Button, { size: "small", onClick: loadTokenStatus }, () => t(props.panel, "panel.common.retry", "重试")),
          });
        } else if (tokenLoading.value && !tokenRows.value.length) {
          body = h("div", { class: "sf-state" }, [h(A.Spin)]);
        } else if (tokenRows.value.length) {
          body = h("div", { class: "sf-token-grid" }, tokenRows.value.map((row, index) => {
            const items = Array.isArray(row.items) ? row.items : (Array.isArray(row.fields) ? row.fields : []);
            const refreshable = tokenRefreshableFields();
            return h(A.Card, { class: "sf-token-card", bordered: false, key: row.uid || index }, {
              title: () => h("div", { class: "sf-account-title" }, [
                h("span", { class: "sf-account-name" }, row.name || row.account || row.uid || ""),
                row.enabled === false ? h(A.Tag, { key: "disabled" }, () => t(props.panel, "panel.accounts.disabled", "已停用")) : null,
              ]),
              default: () => h("div", { class: "sf-token-tags" }, items.map(item => {
                const name = item.field || item.name || String(item);
                const state = tokenItemState(item);
                const canRenew = refreshable.has(name);
                return h(A.Tooltip, { key: name, title: item.message || "" }, () =>
                  h(A.Tag, { color: state.color }, () => labelFor(name) + " · " + state.label + (item.configured && canRenew ? " · " + t(props.panel, "panel.token.renewable", "可续期") : "")));
              })),
            });
          }));
        } else {
          body = h(A.Empty, { description: t(props.panel, "panel.token.empty", "暂无凭据状态，点击盘点。") });
        }
        return h("div", { class: "sf-page" }, [renderPageHeader(meta, actions), body]);
      }

      // ── 签到设置 ────────────────────────────────────────────────────────

      function renderSettingRow(field, title, desc, control) {
        return h("div", { class: "sf-setting-row" }, [
          h("div", { class: "sf-setting-copy" }, [
            h("span", { class: "sf-setting-title" }, title),
            desc ? h("span", { class: "sf-setting-desc" }, desc) : null,
          ]),
          h("div", { class: "sf-setting-control" }, [control]),
        ]);
      }

      function renderSettingSwitch(field, title, desc) {
        const settings = signSettings.value;
        return renderSettingRow(field, title, desc, h(A.Switch, {
          checked: Boolean(settings?.[field]),
          disabled: !editable.value || signSettingsSaving.value,
          "aria-label": title,
          "onUpdate:checked": value => setSignSwitch(field, Boolean(value)),
        }));
      }

      function renderSettingsPage() {
        const meta = activeModuleMeta.value;
        const settings = signSettings.value;
        let body;
        if (!settings) {
          body = renderAlert({
            type: "warning",
            message: t(props.panel, "panel.settings.failed", "签到设置读取失败"),
            description: t(props.panel, "panel.settings.empty", "没有读取到签到设置"),
          });
        } else {
          const pendingFailed = signFailedFields.value.length > 0;
          const statusError = signSettingsTimeError.value || signSettingsFallbackError.value || signSettingsSaveError.value || pendingFailed;
          const timeError = signSettingsTimeError.value
            ? h("span", { class: "sf-setting-inline-error", id: "sf-time-error", role: "alert" }, signSettingsTimeError.value)
            : null;
          const fallbackError = signSettingsFallbackError.value
            ? h("span", { class: "sf-setting-inline-error", id: "sf-fallback-time-error", role: "alert" }, signSettingsFallbackError.value)
            : null;
          body = h(A.Card, { class: "sf-settings-card", bordered: false }, {
            default: () => [
              renderSettingSwitch(
                "enabled",
                t(props.panel, "panel.settings.enabled", "启用游戏社区"),
                t(props.panel, "panel.settings.enabledHint", "关闭后不再自动签到，账号和凭据仍会保留"),
              ),
              renderSettingRow(
                "time",
                t(props.panel, "panel.settings.time", "签到时间"),
                t(props.panel, "panel.settings.timeHint", "每天在这个时间自动签到"),
                h("div", { class: "sf-setting-time-control" }, [
                  h(A.Input, {
                    class: "sf-time-input",
                    type: "time",
                    value: signTimeDraft.value,
                    disabled: !editable.value,
                    "aria-label": t(props.panel, "panel.settings.time", "签到时间"),
                    "aria-invalid": signSettingsTimeError.value ? "true" : "false",
                    "aria-describedby": signSettingsTimeError.value ? "sf-time-error" : undefined,
                    "onUpdate:value": value => setSignTime("time", String(value ?? "")),
                  }),
                  timeError,
                ]),
              ),
              renderSettingRow(
                "fallbackEnabled",
                t(props.panel, "panel.settings.fallback", "兜底时间"),
                t(props.panel, "panel.settings.fallbackHint", "到兜底时间仍有账号未签到时补跑一轮"),
                h("div", { class: "sf-setting-time-control" }, [
                  h(A.Switch, {
                    checked: Boolean(settings.fallbackEnabled),
                    disabled: !editable.value || signSettingsSaving.value,
                    "aria-label": t(props.panel, "panel.settings.fallback", "兜底时间"),
                    "onUpdate:checked": value => setSignSwitch("fallbackEnabled", Boolean(value)),
                  }),
                  // 兜底时间始终可编辑：兜底关闭时也能先改好时间再开启，避免出现无法修正的闭环。
                  h(A.Input, {
                    class: "sf-time-input",
                    type: "time",
                    value: signFallbackDraft.value,
                    disabled: !editable.value,
                    "aria-label": t(props.panel, "panel.settings.fallbackTime", "兜底签到时间"),
                    "aria-invalid": signSettingsFallbackError.value ? "true" : "false",
                    "aria-describedby": signSettingsFallbackError.value ? "sf-fallback-time-error" : undefined,
                    "onUpdate:value": value => setSignTime("fallbackTime", String(value ?? "")),
                  }),
                  fallbackError,
                ]),
              ),
              renderSettingSwitch(
                "notify",
                t(props.panel, "panel.settings.notify", "完成后通知"),
                t(props.panel, "panel.settings.notifyHint", "签到结束后发送系统通知"),
              ),
              renderSettingSwitch(
                "runOnStartup",
                t(props.panel, "panel.settings.runOnStartup", "启动后立即签到"),
                t(props.panel, "panel.settings.runOnStartupHint", "插件启用后先补跑一轮"),
              ),
              signSettingsSaveError.value || pendingFailed ? h("div", { class: "sf-setting-error" }, [
                renderAlert({
                  message: t(props.panel, "panel.settings.saveFailed", "保存失败") + (signSettingsSaveError.value ? "：" + signSettingsSaveError.value : ""),
                  action: h(A.Button, { size: "small", disabled: signSettingsSaving.value, onClick: retrySignSave }, () => t(props.panel, "panel.common.retry", "重试")),
                }),
              ]) : null,
              h("div", { class: "sf-settings-foot" }, [
                h("span", { class: "sf-muted sf-small" }, t(props.panel, "panel.settings.hint", "修改后自动保存；完成后通知与启动后补跑默认开启。")),
                h("span", {
                  class: ["sf-settings-state", statusError ? "is-bad" : ""],
                  role: "status",
                }, signSettingsSaving.value
                  ? t(props.panel, "panel.common.saving", "保存中…")
                  : signSettingsTimeError.value
                    ? signSettingsTimeError.value
                    : signSettingsFallbackError.value
                      ? signSettingsFallbackError.value
                      : signSettingsSaveError.value
                        ? t(props.panel, "panel.settings.saveFailed", "保存失败")
                        : pendingFailed
                          ? t(props.panel, "panel.settings.saveFailed", "保存失败")
                          : signSettingsDirty.value
                            ? t(props.panel, "panel.settings.unsaved", "尚未保存")
                            : t(props.panel, "panel.settings.autoSaved", "已自动保存")),
              ]),
            ],
          });
        }
        return h("div", { class: "sf-page" }, [renderPageHeader(meta, []), body]);
      }

      // ── 账号编辑弹窗（含凭据获取入口） ──────────────────────────────────

      function toggleManualField(field) {
        manualFields.value = { ...manualFields.value, [field]: !manualFields.value[field] };
      }

      function renderCredentialRow(item, configured) {
        const loginKind = feature("token") === "ready" ? credentialLoginKind(item.field) : "";
        const configuredField = configured.has(item.field);
        const manualOpen = Boolean(manualFields.value[item.field]);
        const actions = [];
        if (loginKind) {
          const iconName = loginKind === "qr" ? "QrcodeOutlined" : loginKind === "sms" ? "MessageOutlined" : null;
          actions.push(h(A.Button, {
            size: "small",
            type: "primary",
            ghost: true,
            class: "sf-login-link",
            disabled: !editable.value || drawerBusy.value,
            icon: iconName ? iconEl(iconName) : null,
            onClick: () => openCredentialLogin(item.field),
          }, () => credentialLoginLabel(item.field)));
        }
        if (cookieActionAvailable(item.field)) {
          actions.push(h(A.Button, {
            size: "small",
            type: "link",
            class: "sf-login-link sf-cookie-link",
            disabled: !editable.value || drawerBusy.value || cookieBusy.value === item.field,
            loading: cookieBusy.value === item.field,
            onClick: () => acquireCookie(item.field),
          }, () => cookieBusy.value === item.field
            ? t(props.panel, "panel.accounts.cookieFetching", "获取中…")
            : t(props.panel, "panel.accounts.cookieAcquire", "获取 Cookie")));
        }
        // 手动凭据默认收起，按平台主动展开；没有自动获取方式的平台（如云原神）也保留这一入口。
        actions.push(h(A.Button, {
          size: "small",
          type: "link",
          class: "sf-manual-toggle",
          disabled: !editable.value || drawerBusy.value,
          "aria-expanded": manualOpen ? "true" : "false",
          "aria-controls": "sf-token-" + item.field,
          onClick: () => toggleManualField(item.field),
        }, () => manualOpen
          ? t(props.panel, "panel.accounts.manualCollapse", "收起手动填写")
          : t(props.panel, "panel.accounts.manualCredential", "手动粘贴凭据")));
        return h("div", { class: "sf-field", key: item.field }, [
          h("div", { class: "sf-field-head", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } }, [
            h("div", { class: "sf-field-title", style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } }, [
              h("span", { class: "sf-field-label" }, labelFor(item.field)),
              h(A.Tag, { color: configuredField ? "success" : "default" }, () => configuredField
                ? t(props.panel, "panel.accounts.bound", "已绑定")
                : t(props.panel, "panel.accounts.unbound", "未绑定")),
            ]),
            h("div", { class: "sf-field-actions", style: { display: "flex", flexWrap: "wrap", gap: "4px" } }, actions),
          ]),
          manualOpen ? h(A.Input?.Password || A.Input, {
            class: "sf-token-input",
            id: "sf-token-" + item.field,
            "aria-label": labelFor(item.field),
            value: managedDraft.value?.tokens?.[item.field] || "",
            placeholder: configuredField
              ? t(props.panel, "panel.accounts.keepBlank", "已配置，留空不修改")
              : t(props.panel, "panel.accounts.tokenPlaceholder", "粘贴凭据"),
            disabled: !editable.value || drawerBusy.value,
            visibilityToggle: true,
            style: { marginTop: "6px" },
            "onUpdate:value": value => updateManagedToken(item.field, String(value ?? "")),
          }) : null,
        ]);
      }

      function renderManageModal() {
        const account = managedAccount.value;
        const draft = managedDraft.value;
        if (!account || !draft) return null;
        const configured = new Set(account.configured || []);
        const countText = t(props.panel, "panel.accounts.configuredCount", "{count}/{total} 已配置")
          .replace("{count}", String(managedConfiguredCount.value))
          .replace("{total}", String(credentialFields.value.length));
        const body = h("div", { class: "sf-modal-body", style: { display: "flex", flexDirection: "column", gap: "12px" } }, [
          h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.accountName", "账号名称")),
            h(A.Input, {
              value: draft.name,
              maxlength: 40,
              disabled: !editable.value || drawerBusy.value,
              "onUpdate:value": value => updateManagedField("name", String(value ?? "")),
            }),
          ]),
          h("div", { class: "sf-modal-section-head", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } }, [
            h("div", {}, [
              h("strong", {}, t(props.panel, "panel.accounts.credentialsSection", "平台凭据")),
              h("span", { class: "sf-muted sf-small", style: { marginLeft: "8px" } }, countText),
            ]),
            h("span", { class: "sf-muted sf-small" }, t(props.panel, "panel.accounts.savingBoundNotice", "登录后立即生效；手动凭据在保存账号后生效")),
          ]),
          ...orderedCredentialFields().map(item => renderCredentialRow(item, configured)),
          account.coinBlockedOn ? h("div", { class: "sf-modal-coin", style: { display: "flex", flexDirection: "column", gap: "8px" } }, [
            renderAlert({
              type: "warning",
              message: t(props.panel, "panel.accounts.coinBlockedTitle", "米游币签到待验证"),
              description: t(props.panel, "panel.accounts.coinBlockedHint", "今日讨论区签到触发了人机验证。请到米游社 App 完成一次社区签到/验证，然后点击下方按钮清除标记；回到工作台后点「立即签到」，需要重签时先勾选「强制重签」。"),
              action: h(A.Button, { size: "small", disabled: !editable.value || drawerBusy.value, onClick: () => clearCoinBlocked(account) }, () => t(props.panel, "panel.accounts.coinBlockedClear", "已完成验证，清除标记")),
            }),
          ]) : null,
          h("details", { class: "sf-advanced" }, [
            h("summary", { class: "sf-advanced-summary", style: { cursor: "pointer", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, t(props.panel, "panel.accounts.deviceSection", "设备信息") + " · " + t(props.panel, "panel.accounts.deviceHint", "选填，留空不修改")),
            h("div", { class: "sf-modal-advanced", style: { display: "flex", flexDirection: "column", gap: "10px", paddingTop: "8px" } }, [
              h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
                h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.deviceId", "米游社设备 ID")),
                h(A.Input, {
                  value: draft.deviceId,
                  disabled: !editable.value || drawerBusy.value,
                  "onUpdate:value": value => updateManagedField("deviceId", String(value ?? "")),
                }),
              ]),
              h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
                h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.deviceFp", "米游社设备指纹")),
                h(A.Input, {
                  value: draft.deviceFp,
                  disabled: !editable.value || drawerBusy.value,
                  "onUpdate:value": value => updateManagedField("deviceFp", String(value ?? "")),
                }),
              ]),
            ]),
          ]),
          h("p", { class: "sf-muted sf-small", style: { margin: "0" } }, t(props.panel, "panel.accounts.credentialsHint", "凭据仅保存在本机，用于对应社区签到；不会上传到第三方服务。")),
        ]);
        const footer = h("div", { class: "sf-modal-footer", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", marginTop: "16px" } }, [
          h(A.Button, { danger: true, type: "text", disabled: !editable.value || drawerBusy.value, onClick: () => removeAccount(account) }, () => t(props.panel, "panel.common.delete", "删除")),
          h(A.Space, { size: 8 }, () => [
            h(A.Button, { disabled: manageSaving.value, onClick: () => closeManage() }, () => t(props.panel, "panel.common.cancel", "取消")),
            h(A.Button, { type: "primary", loading: manageSaving.value, disabled: !editable.value || drawerBusy.value, onClick: saveManagedAccount }, () => cookieBusy.value ? t(props.panel, "panel.accounts.cookieFetching", "获取中…") : t(props.panel, "panel.common.save", "保存")),
          ]),
        ]);
        return h(A.Modal, {
          open: true,
          title: t(props.panel, "panel.accounts.manage", "填入凭证") + " · " + (account.name || t(props.panel, "panel.accounts.unnamed", "未命名账号")),
          width: 640,
          zIndex: 1200,
          wrapClassName: "sf-manage-modal",
          footer: null,
          onCancel: () => { void closeManage(); },
          maskClosable: !manageSaving.value,
          keyboard: !manageSaving.value,
        }, { default: () => [body, footer] });
      }

      // ── 凭据获取弹窗（扫码 / 账密 / 短信） ──────────────────────────────

      function renderQrLogin() {
        const status = qrStatus.value;
        const qrAvailable = Boolean(QRCode);
        const showQr = Boolean(qrUrl.value && status !== "error" && status !== "expired");
        // 一个场景只保留一条主状态：有二维码时状态文字放在二维码下方；
        // 失败/失效/生成中由占位区域直接显示唯一原因，不再重复同一句提示。
        const placeholderText = qrLoading.value
          ? t(props.panel, "panel.accounts.qrGenerating", "正在生成二维码…")
          : qrStatusText.value || (status === "expired"
            ? t(props.panel, "panel.accounts.qrExpired", "二维码已失效，请重新获取")
            : t(props.panel, "panel.accounts.qrFailed", "二维码获取失败"));
        const frame = showQr
          ? (qrAvailable
              ? h(QRCode, { value: qrUrl.value, size: 220, bordered: false })
              : h("div", { class: "sf-qr-fallback" }, [
                  h("p", { style: { margin: "0", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, t(props.panel, "panel.accounts.qrUnavailable", "当前环境无法显示二维码，请点击下方链接完成登录。")),
                  h(A.Button, { type: "primary", href: qrUrl.value, target: "_blank", rel: "noopener noreferrer" }, () => t(props.panel, "panel.accounts.qrOpenLink", "打开登录链接")),
                ]))
          : h("div", { class: "sf-qr-placeholder", style: { minHeight: "220px", display: "flex", alignItems: "center", justifyContent: "center", textAlign: "center", padding: "0 12px", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, placeholderText);
        return h("div", { class: "sf-qr-login", style: { display: "flex", flexDirection: "column", alignItems: "center", gap: "10px" } }, [
          h("div", { class: "sf-qr-frame", style: { padding: "12px", borderRadius: "12px", border: "1px solid var(--ant-color-border-secondary)", background: "var(--ant-color-bg-container)" } }, [frame]),
          showQr && qrStatusText.value && status !== "waiting"
            ? h("div", { class: ["sf-login-status", "sf-login-status-" + status], style: { fontSize: "13px", color: "var(--ant-color-text)" } }, qrStatusText.value)
            : null,
          showQr && qrAvailable
            ? h("p", { class: "sf-login-hint", style: { margin: "0", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, t(props.panel, "panel.accounts.qrHint", "使用对应社区 App 扫码，并在手机上确认登录。"))
            : null,
          status === "expired" || status === "error"
            ? h(A.Button, { type: "primary", disabled: !editable.value || qrLoading.value || qrSaving.value, onClick: retryQrLogin }, () => t(props.panel, "panel.accounts.qrRetry", "重新获取"))
            : null,
          h("div", { class: "sf-login-actions", style: { display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "4px", width: "100%" } }, [
            h(A.Button, { disabled: qrSaving.value, onClick: resetCredentialLogin }, () => t(props.panel, "panel.common.cancel", "取消")),
          ]),
        ]);
      }

      function renderPasswordLogin() {
        return h("div", { class: "sf-login-form", style: { display: "flex", flexDirection: "column", gap: "12px" } }, [
          renderAlert({
            type: "info",
            message: t(props.panel, "panel.accounts.disclaimerTitle", "账密获取 Token 免责声明"),
            description: t(props.panel, "panel.accounts.disclaimerBody", "登录凭据（Token / Cookie）仅保存在本机，用于向对应游戏社区发起签到与便笺查询，不会上传到任何第三方服务。账密登录输入的账号密码只用于本次换取 Token，不会保存。账密登录属于社区非官方渠道，可能出现凭据失效或触发风控，请自行评估后使用。"),
          }),
          h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.passwordPhone", "手机号 / 账号")),
            h(A.Input, {
              value: passwordPhone.value,
              autocomplete: "username",
              disabled: !editable.value || passwordLoading.value,
              "aria-label": t(props.panel, "panel.accounts.passwordPhone", "手机号 / 账号"),
              "onUpdate:value": value => { passwordPhone.value = String(value ?? ""); },
            }),
          ]),
          h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.passwordValue", "密码")),
            h(A.Input?.Password || A.Input, {
              value: passwordValue.value,
              autocomplete: "current-password",
              disabled: !editable.value || passwordLoading.value,
              "aria-label": t(props.panel, "panel.accounts.passwordValue", "密码"),
              "onUpdate:value": value => { passwordValue.value = String(value ?? ""); },
            }),
          ]),
          loginError.value ? renderAlert({ message: loginError.value }) : null,
          h("div", { class: "sf-login-actions", style: { display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "4px" } }, [
            h(A.Button, { disabled: passwordLoading.value, onClick: resetCredentialLogin }, () => t(props.panel, "panel.common.cancel", "取消")),
            h(A.Button, { type: "primary", loading: passwordLoading.value, disabled: !editable.value || passwordLoading.value || !passwordPhone.value.trim() || !passwordValue.value, onClick: submitPasswordLogin }, () => passwordLoading.value ? t(props.panel, "panel.accounts.loggingIn", "登录中…") : t(props.panel, "panel.accounts.passwordSubmit", "登录并保存")),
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
        const sent = sessionReady && smsSent.value;
        return h("div", { class: "sf-login-form", style: { display: "flex", flexDirection: "column", gap: "12px" } }, [
          h("p", { class: "sf-login-hint", style: { margin: "0", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, t(props.panel, "panel.accounts.smsHint", "先发送验证码，再输入收到的六位验证码。")),
          h("div", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.smsPhone", "手机号")),
            h("div", { class: "sf-sms-row", style: { display: "flex", gap: "8px" } }, [
              h(A.Input, {
                "aria-label": t(props.panel, "panel.accounts.smsPhone", "手机号"),
                value: smsPhone.value,
                maxlength: 11,
                inputmode: "numeric",
                disabled: !editable.value || smsSending.value || smsSubmitting.value,
                "onUpdate:value": value => updateSmsPhone(String(value ?? "")),
              }),
              h(A.Button, {
                disabled: !editable.value || !phoneValid || smsSending.value || smsSubmitting.value,
                loading: smsSending.value,
                onClick: sendSmsLoginCode,
              }, () => smsSending.value
                ? t(props.panel, "panel.accounts.smsSending", "发送中…")
                : sessionReady
                  ? t(props.panel, "panel.accounts.smsResend", "重新发送")
                  : t(props.panel, "panel.accounts.smsSend", "发送验证码")),
            ]),
          ]),
          h("label", { class: "sf-field", style: { display: "flex", flexDirection: "column", gap: "6px" } }, [
            h("span", { class: "sf-field-label" }, t(props.panel, "panel.accounts.smsCode", "短信验证码")),
            h(A.Input, {
              "aria-label": t(props.panel, "panel.accounts.smsCode", "短信验证码"),
              value: smsCode.value,
              maxlength: 6,
              inputmode: "numeric",
              disabled: !editable.value || smsSending.value || smsSubmitting.value,
              "onUpdate:value": value => { smsCode.value = String(value ?? ""); },
            }),
          ]),
          smsNotice.value ? h("div", { class: "sf-login-note", style: { padding: "8px 10px", borderRadius: "8px", background: "var(--ant-color-fill-quaternary)", color: "var(--ant-color-text)" } }, smsNotice.value) : null,
          loginError.value ? renderAlert({ message: loginError.value }) : null,
          h("div", { class: "sf-login-actions", style: { display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "4px" } }, [
            h(A.Button, { disabled: smsSubmitting.value, onClick: resetCredentialLogin }, () => t(props.panel, "panel.common.cancel", "取消")),
            h(A.Button, { type: "primary", loading: smsSubmitting.value, disabled: !editable.value || !codeValid || !sent || smsSubmitting.value || smsSending.value, onClick: submitSmsLogin }, () => smsSubmitting.value ? t(props.panel, "panel.accounts.loggingIn", "登录中…") : t(props.panel, "panel.accounts.smsSubmit", "提交并保存")),
          ]),
        ]);
      }

      function renderCredentialModal() {
        const login = manageLogin.value;
        if (!login) return null;
        const title = login.kind === "qr"
          ? t(props.panel, "panel.accounts.qrTitle", "扫码获取 Token")
          : login.kind === "password"
            ? t(props.panel, "panel.accounts.passwordTitle", "账密获取 Token")
            : t(props.panel, "panel.accounts.smsTitle", "短信获取 Token");
        const busy = qrSaving.value || passwordLoading.value || smsSubmitting.value;
        return h(A.Modal, {
          open: true,
          title: title + " · " + labelFor(login.field) + " · " + t(props.panel, "panel.accounts.loginSub", "获取并写回当前账号"),
          width: 440,
          zIndex: 1300,
          wrapClassName: "sf-login-modal",
          footer: null,
          onCancel: () => { if (!busy) resetCredentialLogin(); },
          maskClosable: !busy,
          keyboard: !busy,
        }, {
          default: () => login.kind === "qr"
            ? renderQrLogin()
            : login.kind === "password"
              ? renderPasswordLogin()
              : renderSmsLogin(),
        });
      }

      function renderSmsCaptchaModal() {
        const captcha = smsCaptcha.value;
        if (!captcha) return null;
        const busy = captcha.sending;
        const texts = {
          loading: t(props.panel, "panel.accounts.smsCaptchaLoadingFrame", "正在加载人机验证…"),
          prompt: t(props.panel, "panel.accounts.smsCaptchaPrompt", "请完成下方人机验证"),
          failed: t(props.panel, "panel.accounts.smsCaptchaFrameFailed", "人机验证加载失败，请关闭后重试。"),
          noResult: t(props.panel, "panel.accounts.smsCaptchaNoResult", "未取得验证结果，请重试。"),
          rejected: t(props.panel, "panel.accounts.smsCaptchaFailed", "人机验证失败，请重试"),
        };
        return h(A.Modal, {
          open: true,
          title: t(props.panel, "panel.accounts.smsCaptchaTitle", "人机验证"),
          width: 460,
          zIndex: 1400,
          wrapClassName: "sf-captcha-modal",
          footer: null,
          onCancel: () => { if (!busy) closeSmsCaptcha(); },
          maskClosable: !busy,
          keyboard: !busy,
          closable: !busy,
        }, {
          default: () => h("div", { class: "sf-captcha-body", style: { display: "flex", flexDirection: "column", gap: "10px" } }, [
            h("p", { class: "sf-login-hint", style: { margin: "0", color: "var(--ant-color-text-secondary)", fontSize: "13px" } }, t(props.panel, "panel.accounts.smsCaptchaSub", "完成安全验证后会自动发送短信验证码")),
            h("iframe", {
              class: "sf-captcha-frame",
              ref: smsCaptchaFrame,
              title: t(props.panel, "panel.accounts.smsCaptchaTitle", "人机验证"),
              // 不透明源沙箱：第三方脚本不能读写宿主页面，只靠 postMessage 回传结果。
              sandbox: "allow-scripts allow-forms allow-popups",
              srcdoc: smsCaptchaDocument(captcha.captchaId, captcha.nonce, texts, captchaLocale()),
              style: { display: "block", width: "100%", minHeight: "320px", border: "0", borderRadius: "10px", background: "var(--ant-color-fill-quaternary)" },
            }),
            busy
              ? h("div", { class: "sf-login-note", role: "status", "aria-live": "polite" }, t(props.panel, "panel.accounts.smsCaptchaSending", "正在发送短信验证码…"))
              : (!captcha.ready && !captcha.error
                ? h("div", { class: "sf-login-note", role: "status", "aria-live": "polite" }, t(props.panel, "panel.accounts.smsCaptchaLoading", "正在加载人机验证…"))
                : null),
            captcha.error ? renderAlert({ message: captcha.error }) : null,
            h("div", { class: "sf-login-actions", style: { display: "flex", justifyContent: "flex-end", gap: "8px", marginTop: "4px" } }, [
              h(A.Button, { disabled: busy, onClick: closeSmsCaptcha }, () => t(props.panel, "panel.common.cancel", "取消")),
            ]),
          ]),
        });
      }

      // ── 工作台外壳与模块路由 ────────────────────────────────────────────

      function renderModulePage() {
        const meta = activeModuleMeta.value;
        return h("section", {
          class: "sf-page-shell",
          id: "sf-page-" + meta.key,
          "aria-label": t(props.panel, meta.labelKey, meta.fallback),
        }, [
          meta.key === "accounts"
            ? renderAccountsPage()
            : meta.key === "notes"
              ? renderNotesPage()
              : meta.key === "gacha"
                ? renderGachaPage()
                : meta.key === "token"
                  ? renderTokenPage()
                  : meta.key === "settings"
                    ? renderSettingsPage()
                    : renderResultsPage(),
        ]);
      }

      function renderNav() {
        // 模块导航使用普通导航语义（aria-current="page"），不伪装成需要方向键管理的 Tab 组件。
        return h("nav", { class: "sf-nav", "aria-label": t(props.panel, "panel.navLabel", "SignFlow 模块") },
          modules.value.map(item => h("button", {
            type: "button",
            key: item.key,
            "aria-current": item.key === activeModule.value ? "page" : undefined,
            class: ["sf-nav-item", item.key === activeModule.value ? "is-active" : ""],
            onClick: () => setActiveModule(item.key),
          }, [
            iconEl(item.icon),
            h("span", { class: "sf-nav-label" }, t(props.panel, item.labelKey, item.fallback)),
          ])));
      }

      function handleBeforeUnload(event) {
        // 工具页切换标签不会触发宿主离开守卫，只提示浏览器关闭/刷新；标签切换时由自动保存兜底。
        const pendingAccount = Boolean(managedDraft.value) && (managedDirty.value || manageSaving.value || Boolean(cookieBusy.value));
        if (!signSettingsDirty.value && !signSettingsSaving.value && signPendingChanges.value.length === 0 && !pendingAccount) return;
        event.preventDefault();
        event.returnValue = "";
      }

      onMounted(async () => {
        if (typeof window !== "undefined") {
          window.addEventListener("beforeunload", handleBeforeUnload);
          window.addEventListener("message", handleSmsCaptchaMessage);
        }
        await loadCore();
      });

      onUnmounted(() => {
        if (typeof window !== "undefined") {
          window.removeEventListener("beforeunload", handleBeforeUnload);
          window.removeEventListener("message", handleSmsCaptchaMessage);
        }
        // 离开页面时清掉扫码计时器并作废当前轮次，避免在途异常继续排下一次。
        resetCredentialLogin();
      });

      return () => {
        return h("div", { class: "signflow-panel" }, [
          renderNav(),
          h("main", { class: "sf-main" }, [
            metadataError.value ? renderAlert({
              message: t(props.panel, "panel.metadata.failed", "能力清单读取失败") + "：" + metadataError.value,
              action: h(A.Button, { size: "small", onClick: loadMetadata }, () => t(props.panel, "panel.common.retry", "重试")),
            }) : null,
            !editable.value ? h("div", { class: "sf-locked-note" }, t(props.panel, "panel.locked", "当前页面只读。")) : null,
            renderModulePage(),
          ]),
          renderManageModal(),
          renderCredentialModal(),
          renderSmsCaptchaModal(),
        ]);
      };
    },
  });
})();
