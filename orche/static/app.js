"use strict";

const $ = id => document.getElementById(id);
const make = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
};
const roleNames = ["Planner", "Developer", "Reviewer", "Tester", "Observer"];
const roleLabels = [...roleNames, "Discussion"];
const states = {RUNNING: "进行中", PAUSED: "已暂停", COMPLETED: "已完成"};
const labels = {turns: "共享回合", retries: "自动重试"};
const limits = {turns: [1, Number.MAX_SAFE_INTEGER], retries: [0, 5]};
const session = document.querySelector('meta[name="aidw-session"]').content;
let settings, options, catalog, project, activeId, run, pollTimer;
let pending = false, changing = false, catalogVersion = 0;
let settingsRevision = 0, savedRevision = 0, savingSettings = false;
let lastResults = "", lastActivity = "";
let discussion, discussionId, discussionBusy = false, documentMode = "direct", updateRequest, changes = [];
let streamState, streamEpoch = 0, staged = [];
let updateForRun = null;
let projectVersion = 0;
let drafts = {direct: "", plan: "", update: ""};
let view = "overview", runtime, clockSample, offline = false, offlineAt, runEpoch = 0;
const notices = {
    operation:{entry:$("operation-notice"),message:$("operation-message"),timer:null},
    connection:{entry:$("connection-notice"),message:$("connection-message"),timer:null},
};
let knowledge, knowledgeRequest = 0, knowledgeRun = null;
let stageDelivery, deliveryPollUntil = 0, stageImporting = null;
let runNetwork, probeRequest, networkViewEpoch = 0;
let stageReference, draftOptions, runOptions, stageRequest = 0, stageLoading = false, pickerBusy = false, projectLoading = false;
let removePath, unsavedStorage = false;
const networkNames = {default: "统一请求联网", inherit: "历史：继承 Codex", online: "历史：允许联网", offline: "历史：离线"};
const networkStatuses = {native_policy_conflict: "原生强制策略、权限配置或角色沙箱冲突",
    native_policy_unverified: "存在原生策略或权限配置，无法核验此诊断的权限等价性",
    native_unavailable: "无法核验当前 Codex 原生配置", native_exit_unknown: "原生进程终态未知",
    timeout: "诊断超时", cancelled: "已取消并确认退出", command_failed: "原生探测命令失败",
    connection: "连接失败，限制层未知", dns: "DNS 失败", tls: "TLS 失败", proxy: "代理失败",
    proxy_resolution: "代理名称解析失败", invalid_or_non_public_target: "拒绝非公开或无效地址",
    redirect_or_fallback_limit: "重定向或回退次数超限", protocol: "协议错误"};
const viewScroll = {};
const discussionScroll = new Map();
const scrollKey = () => (project?.path || "") + ":" + (discussionId || "");
const bodyScroller = $("page-layout"), discussionScroller = $("discussion-scroll");
const viewNames = {overview:"项目总览", discussion:"项目讨论", plan:"计划与开发", work:"开发工作台",
    insights:"资源用量", storage:"存储管理", diagnostics:"系统诊断"};

function nearDiscussionEnd() {
    return view === "discussion" &&
        discussionScroller.scrollHeight - discussionScroller.scrollTop - discussionScroller.clientHeight <= 75;
}

function followDiscussionEnd() {
    const y = discussionScroller.scrollTop, id = streamEpoch;
    requestAnimationFrame(() => {
        if (view !== "discussion" || id !== streamEpoch || Math.abs(discussionScroller.scrollTop - y) > 15) return;
        discussionScroller.scrollTop = discussionScroller.scrollHeight;
        showJump();
    });
}

function showJump() {
    $("jump-discussion").hidden = view !== "discussion" || !discussion?.messages.length || nearDiscussionEnd();
}

discussionScroller.addEventListener("scroll", showJump, {passive: true});
$("jump-discussion").onclick = followDiscussionEnd;

function showView(next) {
    if (!Object.hasOwn(viewNames,next)) return;
    if (view === "work" && next !== view) Monitor.setVisible(false);
    if (next !== view) viewScroll[view] = bodyScroller.scrollTop;
    view = next;
    $("page-layout").dataset.view = view;
    document.querySelector(".discussion").hidden = view !== "discussion";
    $("plan-stack").hidden = view !== "plan";
    document.querySelector(".execution").hidden = view !== "work";
    $("overview").hidden = view !== "overview";
    $("insights").hidden = view !== "insights";
    $("diagnostics").hidden = view !== "diagnostics";
    $("storage").hidden = view !== "storage";
    for (const name of Object.keys(viewNames)) {
        $("view-" + name).setAttribute("aria-pressed", String(view === name));
    }
    $("page-heading").textContent = viewNames[view];
    if (options) showSettings();
    if (view === "plan" && !stageLoading) void prepareStage();
    if (view === "diagnostics") Diagnostics.open();
    if (view === "storage") Storage.open();
    if (view === "overview" || view === "insights") Insights.open(view);
    bodyScroller.scrollTop = viewScroll[view] || 0;
    if (view === "work") Monitor.setVisible(true);
    if (activeId) wakePoll();
    sessionStorage.setItem("aidw-view", view);
}

function showRuntime(notifications = runtime?.notifications) {
    if (!runtime) return;
    const notification = {unavailable: "本地通知不可用", visual_only: "通知可显示，系统提示音不可用"}[notifications];
    $("runtime-label").textContent = runtime.version + " · " + runtime.source.slice(7, 19);
    $("runtime-info").textContent = [
        runtime.source, "启动 " + new Date(runtime.started_at * 1000).toLocaleString(),
        runtime.url + " · PID " + runtime.pid, notification,
    ].filter(Boolean).join("\n");
}

function paintClocks() {
    const times = Timeline.monitorClock(run,clockSample,performance.now(),offlineAt);
    const label = ({seconds,partial}) => seconds === null ? "未知" : (partial ? "≥ " : "") + Timeline.timeLabel(seconds);
    const setText = (node,text) => { if (node && node.textContent !== text) node.textContent = text; };
    setText($("total-time"),label(times.total));
    setText($("clock-scope"),offline ? "连接暂断" : times.total.partial ? "已确认下界" : "有效开发时间");
    $("total-time").title = (times.total.partial ? "已确认下界 · " : "")+"排除暂停和中断等待";
    setText($("step-time"),times.step.id ? label(times.step) : "—");
    setText($("step-clock-title"),times.step.id || "");
    $("step-time").title = times.step.id ? times.step.title+" · 已确认区间 "+times.step.known+"/"+times.step.expected : "";
    const agent = times.agent.active ? label(times.agent) : "—";
    setText($("agent-time"),agent);
    $("agent-time").title = clockSample?.held ? "时间基准异常，等待可信读回" : "";
    const node = document.querySelector("[data-active-clock]");
    setText(node,agent);
}

async function api(path, data, signal) {
    const headers = {"X-AIDW-Session": session};
    const request = {headers,signal};
    if (data !== undefined) {
        request.method = "POST";
        headers["Content-Type"] = "application/json";
        request.body = JSON.stringify(data);
    }
    const response = await fetch("/api/" + path, request);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "工作台请求失败。");
    return body;
}

function showNotice(channel, message, kind) {
    const target = notices[channel];
    clearTimeout(target.timer);
    target.entry.hidden = !message;
    target.entry.dataset.kind = kind || "";
    if (target.message.textContent !== message) target.message.textContent = message;
    $("notice").hidden = Object.values(notices).every(item=>item.entry.hidden);
    if (message && kind === "success") target.timer = setTimeout(()=>showNotice(channel,""),4600);
}

function notice(message, warning = false) {
    showNotice("operation",message,warning ? "error" : "success");
}

function closeNotice(channel) {
    const focused = notices[channel].entry.contains(document.activeElement);
    showNotice(channel,"");
    if (focused) bodyScroller.focus({preventScroll:true});
}

$("dismiss-operation").onclick = () => closeNotice("operation");
$("dismiss-connection").onclick = () => closeNotice("connection");
$("notice-diagnostics").onclick = () => {showView("diagnostics"); bodyScroller.focus({preventScroll:true});};

function clearConnection() {
    offline = false;
    offlineAt = null;
    $("run-connection").textContent = "";
    showNotice("connection","");
}

function connectionFailed() {
    if (!offline) {
        offlineAt = performance.now();
        offline = true;
        paintClocks();
        showNotice("connection","暂时无法读取运行状态，正在自动重连。仍显示上次读回的工作进度。","connection");
    }
    $("run-connection").textContent = "连接暂断 · 上次读回";
    for (const id of ["stop","pause","resume"]) $(id).disabled = true;
}

function blocks(row) {
    if (!row.enabled) return "";
    if (!catalog) return "请先读取账户模型目录。";
    if (!catalog.account) return "需要官方 Codex 登录。";
    if (!row.model) return "请选择模型。";
    const model = catalog.models.find(item => item.id === row.model);
    if (!model) return "当前账户目录未列出此模型。";
    if (!model.efforts.length) return "此模型的推理强度未在目录中公布。";
    if (!row.effort) return "请选择推理强度。";
    if (!model.efforts.includes(row.effort)) return "此模型不支持所选推理强度。";
    return "";
}

const draftKey = (kind, ident = discussionId, target = activeId) =>
    project ? "aidw-r10-draft:" + JSON.stringify([project.path, ident, kind, kind === "update" ? target : null]) : null;
function cached(key, fallback) {
    try { return key && sessionStorage.getItem(key) ? JSON.parse(sessionStorage.getItem(key)) : fallback; }
    catch { return fallback; }
}
function remember(key, value) {
    if (!key) return;
    try {
        if (value === undefined) sessionStorage.removeItem(key);
        else sessionStorage.setItem(key, JSON.stringify(value));
    } catch {
        unsavedStorage = true;
        notice("浏览器无法保留此草稿。刷新前请使用保存或复制原文。", true);
    }
}
window.addEventListener("beforeunload", event => {
    if (unsavedStorage) event.preventDefault();
});

function effectiveOptions() {
    return (view === "plan" ? draftOptions : runOptions) || options;
}

function unresolvedRun() {
    if (activeId && !run) return project?.runs.find(row => row.id === activeId) || {id: activeId};
    if (run && run.status !== "COMPLETED") return run;
    return project?.runs.find(row => row.id !== run?.id && row.status !== "COMPLETED");
}

function renderStageContext() {
    const picker = $("preceding-stage");
    const choice = stageReference?.choice ?? "";
    picker.replaceChildren(new Option("不关联前序", ""), ...(project?.runs || []).filter(row =>
        row.status === "COMPLETED").map(row => new Option(row.task.slice(0, 100) + " · " + row.id.slice(0, 8), row.id)));
    if (choice && !Array.from(picker.options).some(row => row.value === choice)) {
        picker.append(new Option("已选前序 · " + choice.slice(0, 8), choice));
    }
    picker.value = choice;
    picker.disabled = !project || pending;
    const ref = stageReference?.reference;
    $("preceding-note").textContent = ref ? [
        "内部完成，外部验收需另查",
        ref.isolated ? "前序成果在独立副本，未自动合并" : "以当前工程为准",
        ref.delivery.readable ? "前序 ZIP 可读" : "前序 ZIP 未核验可读，可核查计划及账本",
    ].join(" · ") : (stageReference?.error || "");
}

// One unsubmitted stage per project, conversation and input mode. Retire on start.
// Editing a plan or changing its predecessor does not create a new stage.
let stageKey, edits = new Set(), savingEpoch = 0;
function slot(mode=documentMode) {
    const head = project.runs.find(row => row.status === "COMPLETED")?.id || null;
    return "aidw-stage-v2:" + JSON.stringify([project.path, discussionId, mode, head]);
}
function storeStage() {
    if (stageKey && draftOptions) remember(stageKey, {choice:stageReference?.choice ?? "",
        base:options, fields:[...edits], options:draftOptions});
}
function mergeStage(previous) {
    const next = structuredClone(options);
    delete next.network;
    delete next.repairs;
    delete next.timeout;
    for (const role of roleNames) next.roles[role].timeout=null;
    delete next.discussion;
    edits = new Set();
    if (previous?.base && Array.isArray(previous.fields)) {
        for (const role of roleNames) for (const field of ["model","effort","enabled"]) {
            const key=role+"."+field, source=previous.options?.roles?.[role];
            if (previous.fields.includes(key) && source && Object.hasOwn(source,field)) {
                next.roles[role][field]=source[field];
                edits.add(key);
            }
        }
        for (const key of Object.keys(labels)) if (previous.fields.includes(key) && Object.hasOwn(previous.options,key)) {
            next[key]=previous.options[key];
            edits.add(key);
        }
    }
    return next;
}
async function daily() {
    const revision=settingsRevision, ticket=++savingEpoch;
    const saved=(await api("settings")).options;
    if (ticket!==savingEpoch || revision!==settingsRevision || revision!==savedRevision) return false;
    if (saved.roles && saved.discussion && JSON.stringify(options)!==JSON.stringify(saved)) options=saved;
    return true;
}
function describe(row) {
    return row ? (row.enabled===false ? "停用 · " : "")+(row.model || "未指定")+" / "+(row.effort || "未指定") : "未记录";
}
function turnLabel(value) {
    if (value === null) return "不限";
    if (value === undefined) return "16（旧默认）";
    return Number.isSafeInteger(value) && value > 0 ? String(value) : "额度无效";
}
function stageSummary() {
    const box=$("stage-models");
    box.hidden=!draftOptions || documentMode==="update";
    if (box.hidden) return;
    const text=["本阶段 · 日常设置"+(edits.size ? " + "+edits.size+" 项自定" : ""),
        "共享回合 "+turnLabel(draftOptions.turns),
        ...roleNames.map(role=>role+" "+describe(draftOptions.roles[role])+
            (blocks(draftOptions.roles[role]) ? " ⚠ "+blocks(draftOptions.roles[role]) : ""))].join("　");
    if (box.textContent!==text) box.textContent=text;
}
async function prepareStage(choice, {reset = false} = {}) {
    if (!project || !options) return;
    const path=project.path, id=discussionId, key=slot(), epoch=++stageRequest;
    const previous=cached(key,null);
    if (!previous && cached(draftKey("settings"),null)) {
        notice("旧阶段草稿未区分手动选择，已采用日常模型。");
        remember(draftKey("settings"),undefined);
    }
    if (!reset && choice === undefined) choice = previous?.choice ?? (run?.status === "COMPLETED" ? run.id :
        project.runs.find(row => row.id === activeId && row.status === "COMPLETED")?.id);
    const query = new URLSearchParams({path});
    if (choice === "") query.set("none", "1");
    else if (choice) query.set("preceding", choice);
    draftOptions = null;
    stageLoading = true;
    startButton();
    try {
        const [details] = await Promise.all([api("stage-defaults?" + query), daily()]);
        if (project?.path !== path || discussionId !== id || epoch !== stageRequest) return;
        stageReference = {...details, choice: details.reference?.id ?? ""};
        stageKey=key;
        draftOptions=mergeStage(previous);
        storeStage();
    } catch (error) {
        if (project?.path !== path || discussionId !== id || epoch !== stageRequest) return;
        stageReference = {choice: choice ?? "", error: error.message};
    } finally {
        if (project?.path === path && discussionId === id && epoch === stageRequest) {
            stageLoading = false;
            renderStageContext();
            if (view === "plan") showSettings();
            startButton();
        }
    }
}

function startButton() {
    const blocked = unresolvedRun(), selected = draftOptions || options;
    $("start").disabled = !project || projectLoading || !selected || (view === "plan" && !draftOptions) ||
        !drafts[documentMode].trim() || pending || changing || !!blocked || documentMode === "update" ||
        (documentMode === "plan" && !!stageImporting) || Object.values(selected.roles).some(blocks);
    $("draft-status").textContent = blocked ? "工程有未结运行 " + blocked.id.slice(0, 8) + "，请在工作页查看或继续原运行。" :
        run?.status === "COMPLETED" ? "正在保留前序运行的历史视图。启动将创建新的独立阶段记录。" : "";
    stageSummary();
    discussionControls();
}

function populate(select, items, value) {
    select.replaceChildren(...items.map(({id, label}) => new Option(label, id)));
    if (!items.some(item => item.id === value)) {
        const unavailable = new Option(value ? `${value}（当前不可选）` : "请选择", value || "");
        unavailable.disabled = true;
        select.prepend(unavailable);
    }
    select.value = value || "";
    select.disabled = !items.length;
}

function roleInput(label, id, value, items, onEdit) {
    const field = make("label", label), input = make("select");
    input.id = id;
    populate(input, items, value);
    if (view === "plan" && !draftOptions) input.disabled = true;
    input.onchange = () => onEdit(input.value);
    field.append(input);
    return field;
}

const roleRow = role => role === "Discussion" ? options.discussion : effectiveOptions().roles[role];
const catalogModel = id => catalog?.models.find(item => item.id === id);
const effortItems = id => (catalogModel(id)?.efforts || []).map(level => ({id: level, label: level}));

function showRoles() {
    const container = $("role-settings");
    container.replaceChildren();
    for (const role of (effectiveOptions() === options ? roleLabels : roleNames)) {
        const row = roleRow(role);
        const field = make("fieldset"), grid = make("div");
        field.className = "role";
        field.dataset.role = role;
        grid.className = "role-grid";
        field.append(make("legend", role === "Discussion" ? "Discussion Agent" : role));
        const hint = make("small");
        hint.className = "warn";
        const indicate = (...fields) => {
            hint.textContent = blocks(row);
            hint.hidden = !hint.textContent;
            startButton();
            settingsChanged(role,...fields);
        };
        const models = (catalog?.models || []).map(item => ({id: item.id, label: item.display_name && item.display_name !== item.id ?
            `${item.display_name} (${item.id})` : item.id}));
        const model = roleInput("模型", role + "-model", row.model, models, value => {
            const entry = catalogModel(value);
            row.model = value;
            const adjusted=!entry.efforts.includes(row.effort);
            if (adjusted) row.effort = entry.default_effort;
            populate(effort.querySelector("select"), effortItems(value), row.effort);
            indicate("model", ...(adjusted ? ["effort"] : []));
        });
        const effort = roleInput("推理强度", role + "-effort", row.effort, effortItems(row.model), value => {
            row.effort = value;
            indicate("effort");
        });
        grid.append(model, effort);
        field.append(grid);
        if (role==="Observer") field.append(make("small","按事件唤醒，独立只读，共享额度。旧配置初值取 Planner。"));
        const enable = make("label", "启用");
        enable.className = "check";
        const toggle = make("input");
        toggle.id = role + "-enabled";
        toggle.type = "checkbox";
        toggle.checked = row.enabled;
        toggle.disabled = view === "plan" && !draftOptions;
        toggle.onchange = () => { row.enabled = toggle.checked; indicate("enabled"); };
        enable.prepend(toggle);
        field.append(enable);
        hint.textContent = blocks(row);
        hint.hidden = !hint.textContent;
        field.append(hint);
        container.append(field);
    }
    startButton();
}

function showSettings() {
    const selected = effectiveOptions();
    $("copy-daily").hidden=!(runOptions && selected===runOptions);
    $("config-scope").textContent = view === "plan" ? "本阶段 · 默认使用日常配置，前序仅关联工程成果。修改只用于新 Run。" :
        runOptions ? "原 Run 参数 · 关闭面板后按继续生效，退出编辑将撤销。" : "日常模型与运行设置 · 自动保存，不改变已有 Run。";
    if (view === "plan" && !draftOptions) showSaveStatus("正在读取阶段设置。");
    else if (selected !== options) showSaveStatus(view === "plan" ? "阶段配置只保存在本浏览器。" : "继续原运行后生效。");
    else if (settingsRevision === savedRevision) showSaveStatus("日常设置已保存。");
    showRoles();
    const container = $("limits");
    container.replaceChildren();
    for (const [key, label] of Object.entries(labels)) {
        if (key === "turns") {
            const spent = runOptions && selected === runOptions ? run.turns + (run.observations?.length || 0) : 0;
            const field = make("label", "共享回合总额");
            const input = make("input");
            input.id = "limit-turns";
            input.type = "text";
            input.inputMode = "numeric";
            input.disabled = view === "plan" && !draftOptions;
            input.value = selected.turns === null ? String(Math.max(100, spent)) : String(selected.turns ?? 16);
            field.hidden = selected.turns === null;
            const mode = roleInput(label, "turn-mode", field.hidden ? "unlimited" : "custom",
                [{id:"unlimited", label:"不限"}, {id:"custom", label:"自定义"}], value => {
                    field.hidden = value === "unlimited";
                    selected.turns = field.hidden ? null : Number(input.value);
                    settingsChanged(null, key);
                    if (!field.hidden) input.select();
                });
            input.onchange = () => {
                const n = Number(input.value);
                if (!/^[0-9]+$/.test(input.value) || !Number.isSafeInteger(n) || n < Math.max(1, spent)) {
                    input.setCustomValidity("请输入 " + Math.max(1, spent) + " 至 " + Number.MAX_SAFE_INTEGER + " 的整数，不能低于已用回合。");
                    input.reportValidity();
                    input.value = String(selected.turns);
                    input.setCustomValidity("");
                    return;
                }
                selected.turns = n;
                settingsChanged(null, key);
            };
            field.append(input);
            container.append(mode, field);
            continue;
        }
        const field = make("label", label), input = make("input");
        input.type = "number";
        input.disabled = view === "plan" && !draftOptions;
        input.id = "limit-" + key;
        input.value = selected[key];
        [input.min, input.max] = limits[key];
        input.onchange = () => {
            if (!input.reportValidity() || !input.value) {
                input.value = selected[key];
                return;
            }
            selected[key] = input.valueAsNumber;
            settingsChanged(null,key);
        };
        field.append(input);
        container.append(field);
    }
}

function showSaveStatus(text, failed = false) {
    $("settings-status").textContent = text;
    $("settings-status").classList.toggle("warn", failed);
    $("retry-settings").hidden = !failed;
}

function settingsChanged(role,...fields) {
    if (effectiveOptions() !== options) {
        if (view === "plan" && draftOptions) {
            for (const field of fields) edits.add(role ? role+"."+field : field);
            storeStage();
        }
        startButton();
        return;
    }
    settingsRevision++;
    void saveSettings();
}

async function saveSettings() {
    if (savingSettings || settingsRevision === savedRevision) return;
    savingSettings = true;
    showSaveStatus("正在保存模型与运行设置…");
    try {
        while (settingsRevision !== savedRevision) {
            const revision = settingsRevision;
            try {
                await api("settings", {options: structuredClone(options)});
                savedRevision = revision;
            } catch (error) {
                if (revision !== settingsRevision) continue;
                throw error;
            }
        }
        showSaveStatus("模型与运行设置已保存。");
    } catch (error) {
        showSaveStatus("保存失败，当前选择尚未写入。" + error.message, true);
    } finally {
        savingSettings = false;
    }
}

function fillInitialModels() {
    const entry = catalog.models.find(row => row.default);
    const roles = [...Object.values(options.roles), options.discussion];
    if (!entry || roles.some(row => row.model)) return;
    for (const row of roles) Object.assign(row, {model: entry.id, effort: entry.default_effort});
    settingsRevision++;
    void saveSettings();
}

async function refresh() {
    if (!options) return;
    const version = ++catalogVersion;
    $("refresh").disabled = true;
    $("connection").textContent = "正在检查 Codex";
    try {
        const next = await api("models" + (project ? "?path=" + encodeURIComponent(project.path) : ""));
        if (version !== catalogVersion) return;
        catalog = next;
        fillInitialModels();
        $("connection").textContent = catalog.account ? "Codex 已登录" : "Codex 未登录";
        $("connection").className = "badge " + (catalog.account ? "good" : "warn");
        $("catalog-note").textContent = catalog.version + (catalog.account ? ` · ${catalog.models.length} 个模型` :
            " · 请在本机终端运行 codex login，完成后刷新目录。");
    } catch (error) {
        if (version !== catalogVersion) return;
        catalog = null;
        $("connection").textContent = "模型目录不可用";
        $("connection").className = "badge warn";
        $("catalog-note").textContent = error.message;
    } finally {
        if (version === catalogVersion) {
            $("refresh").disabled = false;
            if (options) showRoles();
        }
    }
}

function showProjects() {
    $("projects").replaceChildren(new Option("选择工程", ""), ...settings.projects.map(path => {
        const entry = new Option(path.split(/[\\/]/).filter(Boolean).at(-1), path);
        entry.title = path;
        return entry;
    }));
    $("projects").value = project?.path || "";
    $("projects").title = project?.path || "选择工程";
    $("remove-project").disabled = !$("projects").value;
}

function showHistory() {
    const list = $("history");
    list.replaceChildren();
    const filter = $("history-search").value.trim().toLowerCase();
    for (const item of (project?.runs || []).filter(row => (row.task + " " + row.id).toLowerCase().includes(filter))) {
        const button = make("button", item.task);
        button.className = item.id === activeId ? "active" : "";
        button.title = `${item.task} · ${states[item.status] || item.status}`;
        button.onclick = () => { showView("work"); openRun(item.id); };
        list.append(button);
    }
    if (!list.childElementCount) list.append(make("small", "暂无开发记录"));
}

function discussionControls() {
    const ready = !!project && !discussionBusy;
    const selection = options?.discussion;
    const canAsk = ready && selection?.enabled && !blocks(selection);
    const hasRun = !!run && run.status !== "COMPLETED";
    $("message").disabled = !ready;
    const filesReady = staged.every(row => row.status === "ready");
    $("ask").disabled = !canAsk || !filesReady || (!$("message").value.trim() && !staged.length);
    $("ask").textContent = discussionBusy ? "处理中…" : "发送";
    $("new-discussion").disabled = !project;
    $("choose-attachments").disabled = !ready;
    $("project-attachments").disabled = !project;
    $("tab-update").disabled = !hasRun;
    $("document-controls").hidden = false;
    $("generate-plan").hidden = $("save-plan").hidden = documentMode === "direct";
    $("plan-attachments").disabled = !project;
    $("isolation-option").hidden = documentMode === "update";
    $("start").hidden = documentMode === "update";
    $("apply-update").hidden = documentMode !== "update";
    $("apply-update").disabled = !ready || !hasRun || !drafts.update.trim();
    $("generate-plan").disabled = !canAsk || !filesReady || !discussion?.messages.some(row => row.role === "user") ||
        (documentMode === "update" && !hasRun);
    $("save-plan").disabled = !ready || (documentMode === "update" && !hasRun);
    $("import-plan").disabled = !ready;
    $("import-stage").hidden = documentMode !== "plan";
    $("import-stage").disabled = !ready || !!stageImporting;
    $("stage-import-note").hidden = documentMode !== "plan" || !$("stage-import-note").textContent;
    $("retry-continuation").disabled = !canAsk;
    $("retry-discussion-knowledge").disabled = !ready;
    $("retry-discussion").disabled = !canAsk;
}

async function attachmentBlob(path, id, preview = false) {
    const query = new URLSearchParams({path, id, preview: preview ? "1" : "0"});
    const response = await fetch("/api/attachment?" + query, {headers: {"X-AIDW-Session": session}});
    if (!response.ok) throw new Error((await response.json()).error);
    return response.blob();
}

async function downloadAttachment(path, row) {
    try {
        downloadBlob(await attachmentBlob(path, row.id), row.name);
    } catch (error) { notice(error.message, true); }
}

function downloadBlob(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = make("a");
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function attachmentRow(row, path) {
    const chip = make("div");
    chip.className = "attachment-row";
    chip.append(make("span", `${row.name} · ${Math.max(1, Math.ceil(row.size / 1024))} KB${row.available === false ? " · 不可用" : ""}`));
    if (row.image && row.available !== false) {
        const preview = make("button", "预览");
        preview.onclick = async () => {
            try {
                const blob = await attachmentBlob(path, row.id, true);
                if (!chip.isConnected || project?.path !== path || !["image/png", "image/jpeg", "image/webp"].includes(blob.type)) return;
                const img = make("img");
                img.alt = row.name;
                const url = URL.createObjectURL(blob);
                img.onload = img.onerror = () => URL.revokeObjectURL(url);
                img.src = url;
                preview.replaceWith(img);
            } catch (error) { notice(error.message, true); }
        };
        chip.append(preview);
    }
    const file = make("button", "下载原件");
    file.disabled = row.available === false;
    file.onclick = () => void downloadAttachment(path, row);
    chip.append(file);
    return chip;
}

function resetAttachments() {
    for (const row of staged) if (row.thumbnail) URL.revokeObjectURL(row.thumbnail);
    staged = [];
    showAttachments();
}

function showAttachments() {
    const list = $("staged-attachments");
    list.replaceChildren();
    for (const row of staged) {
        const chip = make("div");
        chip.className = "attachment-row";
        if (row.thumbnail) {
            const img = make("img");
            img.alt = row.name;
            img.src = row.thumbnail;
            chip.append(img);
        }
        chip.append(make("span", `${row.name} · ${row.type || "文件"} · ${Math.max(1, Math.ceil(row.size / 1024))} KB · ` +
            ({ready: "已保存", uploading: "上传中…", failed: row.error || "上传失败"})[row.status]));
        if (row.status === "failed") {
            const retry = make("button", "重试上传");
            retry.onclick = () => void upload(row);
            chip.append(retry);
        }
        const remove = make("button", "移除");
        remove.onclick = () => {
            if (row.thumbnail) URL.revokeObjectURL(row.thumbnail);
            staged = staged.filter(item => item !== row);
            showAttachments();
        };
        chip.append(remove);
        list.append(chip);
    }
    discussionControls();
}

async function upload(row) {
    row.status = "uploading";
    showAttachments();
    try {
        const params = new URLSearchParams({path: row.path, id: row.id, name: row.name});
        const response = await fetch("/api/attachment?" + params, {method: "POST", body: row.file,
            headers: {"X-AIDW-Session": session, "Content-Type": "application/octet-stream"}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error);
        Object.assign(row, data, {status: "ready"});
    } catch (error) {
        Object.assign(row, {status: "failed", error: error.message});
    }
    if (project?.path === row.path && staged.includes(row)) showAttachments();
}

function addAttachments(files) {
    if (!project || discussionBusy) return;
    for (const file of files) {
        if (staged.length >= 12 || staged.reduce((total, row) => total + row.size, 0) + file.size > 80 * 1024 * 1024) {
            notice("每条最多 12 个附件，合计 80 MiB。", true);
            break;
        }
        const row = {id: crypto.randomUUID().replaceAll("-", ""), name: file.name || "截图.png",
            size: file.size, type: file.type, file, path: project.path};
        if (["image/png", "image/jpeg", "image/webp"].includes(file.type)) row.thumbnail = URL.createObjectURL(file);
        staged.push(row);
        void upload(row);
    }
}

async function attachmentLibrary() {
    if (!project) return;
    const path = project.path;
    $("attachments-dialog").showModal();
    const holder = $("attachment-library");
    holder.replaceChildren(make("p", "正在读取…"));
    try {
        const data = await api("attachments?" + new URLSearchParams({path}));
        if (project?.path !== path) return;
        holder.replaceChildren();
        for (const row of data.files) {
            const item = attachmentRow(row, path);
            const choose = make("button", "引用到输入");
            choose.disabled = !row.available || discussionBusy;
            choose.onclick = () => {
                if (project?.path !== path || staged.some(file => file.id === row.id)) return;
                if (staged.length >= 12 || staged.reduce((total, file) => total + file.size, row.size) > 80 * 1024 * 1024) {
                    notice("每条最多 12 个附件，合计 80 MiB。", true);
                    return;
                }
                staged.push({...row, path, status: "ready"});
                showAttachments();
                $("attachments-dialog").close();
            };
            item.append(choose);
            holder.append(item);
        }
        if (!data.files.length) holder.append(make("p", "此项目暂无附件。"));
    } catch (error) { holder.replaceChildren(make("p", error.message)); }
}

function visibleStream(state) {
    return state && ["processing", "streaming", "stopping"].includes(state.status);
}

function showStream(state) {
    const following = nearDiscussionEnd();
    const previous = streamState;
    streamState = state;
    const panel = $("stream-panel");
    panel.hidden = !state || state.status === "completed";
    if (!state) {
        for (const id of ["stop-discussion", "retry-discussion", "copy-stream"]) $(id).hidden = true;
        return;
    }
    const draft = ["plan", "update"].includes(state.kind);
    if (draft && panel.parentElement !== $("plan-stack")) $("plan-stack").append(panel);
    if (!draft && panel.nextElementSibling !== $("discussion-end")) $("discussion-end").before(panel);
    const label = {processing: "正在读取资料 / 等待正文", streaming: "生成中", stopping: "正在停止…",
        stopped: "已停止 · 内容未完成", failed: "未完成", interrupted: "已中断 · 内容未完成"};
    $("stream-status").textContent = (draft ? "草稿预览 · " : "") + (label[state.status] || "") + (state.error ? " · " + state.error : "");
    $("stop-discussion").hidden = !visibleStream(state);
    $("stop-discussion").disabled = state.status === "stopping";
    $("retry-discussion").hidden = visibleStream(state) || state.status === "completed" || state.retryable === false;
    $("copy-stream").hidden = !state.text;
    if (state.text !== previous?.text || state.request !== previous?.request) {
        renderMarkdown($("stream-content"), state.text || "");
        if (!draft && following) followDiscussionEnd();
    }
    showJump();
}

function showDiscussion() {
    $("discussion-title").textContent = discussion?.title || "项目对话";
    const calls = discussion?.calls || [];
    const completed = calls.filter(call => call.status === "completed").length;
    $("discussion-count").textContent = `前台 ${calls.length} 次 · 完成 ${completed}`;
    const context = discussion?.context_status;
    $("discussion-context").hidden = !context;
    if (context) {
        const count = context.summarized_through ? ` · 已摘要至消息 ${context.summarized_through}` : "";
        $("context-status").textContent = `已保留 ${context.archived_messages} 条消息${count} · 模型窗口未知`;
        const gap = context.boundary_gap ? `尚有 ${context.boundary_gap} 条较早消息可从原文读取。\n\n` : "";
        const error = context.last_error ? `接续：${context.last_error}\n\n` : "";
        renderMarkdown($("context-summary"), gap + error + (discussion.continuation?.markdown || "近期消息与项目知识可直接用于讨论。"));
        $("retry-continuation").hidden = !context.boundary_gap || !["failed", "interrupted"].includes(context.last_attempt);
    }
    const knowledge = discussion?.knowledge_sync;
    $("discussion-knowledge").hidden = !knowledge?.pending;
    $("discussion-knowledge-status").textContent = knowledge?.pending ?
        `${knowledge.pending} 项讨论知识待补存。${knowledge.last_error ? " " + knowledge.last_error : ""}` : "";
    const messages = $("messages"), oldTop = discussionScroller.scrollTop;
    const wasNearEnd = nearDiscussionEnd();
    messages.replaceChildren();
    for (const row of discussion?.messages || []) {
        const item = make("article");
        item.className = "message " + row.role;
        const body = make("div");
        body.className = "markdown";
        renderMarkdown(body, row.text);
        item.append(make("h3", row.role === "user" ? "你" : "Discussion Agent"), body);
        if (row.attachments?.length) {
            const files = make("div");
            files.className = "attachment-list";
            for (const attachment of row.attachments) files.append(attachmentRow(attachment, project.path));
            item.append(files);
        }
        if (row.role === "assistant") {
            const copy = make("button", "复制正文");
            copy.className = "quiet";
            copy.onclick = () => navigator.clipboard.writeText(row.text).catch(error => notice(error.message, true));
            item.append(copy);
        }
        messages.append(item);
    }
    if (!messages.childElementCount) messages.append(make("p", project ? "从一个需求、方案或进度问题开始。" : "接入工程后开始讨论。"));
    else if (wasNearEnd) followDiscussionEnd();
    else discussionScroller.scrollTop = oldTop;
    showJump();
    const list = $("discussions");
    showDiscussionHistory(list);
    discussionControls();
}

function showDiscussionHistory(list = $("discussions")) {
    list.replaceChildren();
    const filter = $("history-search").value.trim().toLowerCase();
    for (const row of (project?.discussions || []).filter(item => item.title.toLowerCase().includes(filter))) {
        const button = make("button", row.title);
        button.className = row.id === discussionId ? "active" : "";
        button.title = row.title;
        button.onclick = () => { showView("discussion"); void openDiscussion(row.id); };
        list.append(button);
    }
    if (!list.childElementCount) list.append(make("small", "暂无讨论"));
}

function adoptDiscussion(state, {documents = false, boundRun = null} = {}) {
    discussion = state;
    discussionId = state.id;
    sessionStorage.setItem("aidw-discussion:" + project.path, state.id);
    const record = {id: state.id, title: state.title, updated_at: state.updated_at};
    project.discussions = [record, ...(project.discussions || []).filter(row => row.id !== state.id)];
    if (documents) {
        $("stage-import-note").textContent = "";
        drafts.plan = cached(draftKey("plan"), state.documents.plan || "");
        drafts.direct = cached(draftKey("direct"), "");
        updateForRun = boundRun && boundRun === run?.id && "update" in state.documents ? boundRun : null;
        drafts.update = updateForRun ? cached(draftKey("update"), state.documents.update) : "";
        draftOptions = null;
        if (view === "plan") void prepareStage();
    }
    showDiscussion();
    if (documents) {
        const mode = cached(draftKey("mode"), documentMode);
        if (mode === "update" && activeId && !updateForRun) {
            drafts.update = cached(draftKey("update"), "");
        }
        showDocument(["plan", "direct", "update"].includes(mode) ? mode : "plan", {saveMode: false});
    }
}

async function openDiscussion(id) {
    const path = project.path, boundRun = run?.id;
    if (discussionId && discussionId !== id && view === "discussion") discussionScroll.set(scrollKey(), discussionScroller.scrollTop);
    const token = ++streamEpoch;
    discussionBusy = false;
    showStream(null);
    if (discussionId !== id) resetAttachments();
    discussionId = id;
    const query = new URLSearchParams({path, id});
    if (boundRun) query.set("run", boundRun);
    try {
        const data = await api("discussion?" + query);
        if (project?.path !== path || discussionId !== id || token !== streamEpoch) return;
        adoptDiscussion(data, {documents: true, boundRun});
        if (view === "discussion" && discussionScroll.has(scrollKey())) {
            const saved = discussionScroll.get(scrollKey());
            requestAnimationFrame(() => { if (token === streamEpoch) discussionScroller.scrollTop = saved; });
        }
        const failure = data.calls.at(-1);
        $("discussion-note").textContent = failure?.status === "failed" ? failure.error : "";
        if (data.stream) {
            showStream(data.stream);
            if (visibleStream(data.stream)) void followDiscussion(path, id, data.stream.request, token);
        }
    } catch (error) {
        if (project?.path === path && discussionId === id) $("discussion-note").textContent = error.message;
    }
}

async function newDiscussion({carry = false} = {}) {
    const path = project.path, version = projectVersion, origin = discussionId;
    const data = await api("discussions", {path});
    if (projectVersion !== version || project?.path !== path || discussionId !== origin) return;
    const prior = carry ? {...drafts} : null, choice = stageReference, priorOptions = draftOptions;
    ++streamEpoch;
    discussionBusy = false;
    showStream(null);
    if (!carry) resetAttachments();
    adoptDiscussion(data, {documents: true});
    if (prior) {
        drafts = prior;
        for (const mode of ["plan", "direct", "update"]) {
            if (drafts[mode]) remember(draftKey(mode), drafts[mode]);
        }
        if (priorOptions) {
            ++stageRequest;
            stageLoading = false;
            stageReference = choice;
            draftOptions = priorOptions;
            stageKey=slot();
            storeStage();
            renderStageContext();
            if (view === "plan") showSettings();
        }
        showDocument(documentMode);
    }
    $("discussion-note").textContent = "";
    return data.id;
}

async function askDiscussion(kind, retry = null) {
    if (discussionBusy || !project) return;
    const path = project.path, selectedRun = retry ? streamState.run : run?.id || null;
    const text = kind === "message" ? $("message").value : null;
    const selection = structuredClone(options.discussion);
    discussionBusy = true;
    discussionControls();
    $("discussion-note").textContent = "Discussion Agent 正在读取上下文…";
    let token = streamEpoch;
    try {
        const id = discussionId || await newDiscussion({carry: true});
        if (!id || project?.path !== path) return;
        token = ++streamEpoch;
        discussionBusy = true;
        const body = {path, id, kind, run: selectedRun, text: retry ? null : text, selection,
            attachments: retry ? [] : staged.map(row => row.id), retry, stream: true};
        const binding = JSON.stringify(body), key = "aidw-pending-discussion:" + id;
        const saved = JSON.parse(sessionStorage.getItem(key) || "null");
        const request = saved?.binding === binding ? saved.request : crypto.randomUUID().replaceAll("-", "");
        sessionStorage.setItem(key, JSON.stringify({binding, request}));
        await api("discussion", {...body, request});
        sessionStorage.removeItem(key);
        if (project?.path !== path || discussionId !== id || token !== streamEpoch) return;
        await followDiscussion(path, id, request, token, {kind, text, retry, priorPlan: drafts[kind]});
    } catch (error) {
        if (project?.path === path && token === streamEpoch) $("discussion-note").textContent = error.message;
    } finally {
        if (token === streamEpoch) {
            discussionBusy = false;
            discussionControls();
        }
    }
}

async function followDiscussion(path, id, request, token, submitted = null) {
    const same = () => project?.path === path && discussionId === id && token === streamEpoch;
    const params = new URLSearchParams({path, id, request});
    discussionBusy = true;
    discussionControls();
    let failures = 0;
    while (same()) {
        try {
            const state = await api("discussion-progress?" + params);
            if (!same()) return;
            failures = 0;
            showStream(state);
            if (!visibleStream(state)) {
                const query = new URLSearchParams({path, id});
                if (state.run) query.set("run", state.run);
                const data = await api("discussion?" + query);
                if (!same()) return;
                adoptDiscussion(data);
                const receipt = data.calls.find(row => row.id === request);
                if (!receipt) showStream({...state, retryable: false});
                if (receipt && submitted && !submitted.retry) {
                    if (submitted.kind === "message" && $("message").value === submitted.text) $("message").value = "";
                    if (submitted.kind === "message" || receipt.status === "completed") resetAttachments();
                }
                const kind = state.kind;
                if (receipt?.status === "completed" && ["plan", "update"].includes(kind) &&
                        (kind !== "update" || state.run === run?.id) &&
                        (submitted ? drafts[kind] === submitted.priorPlan : cached(draftKey(kind), null) === null)) {
                    drafts[kind] = data.documents[kind];
                    remember(draftKey(kind), undefined);
                    if (kind === "update") updateForRun = state.run;
                    showDocument(kind);
                }
                $("discussion-note").textContent = receipt?.status === "completed" ?
                    ({message: "", plan: "PLAN.md 已生成。", update: "PLAN_UPDATE.md 已生成，待你应用。", continuation: "讨论接续状态已更新。"})[kind] :
                    state.error || "讨论未完成，原件已保留。";
                if (view === "insights") Insights.open(view);
                break;
            }
        } catch (error) {
            if (!same()) return;
            $("discussion-note").textContent = "连接暂断，正在重新读取本次请求。";
            if (++failures >= 20) {
                $("discussion-note").textContent = "读取暂时不可用。重新打开此讨论可继续读回原请求。";
                break;
            }
        }
        await new Promise(resolve => setTimeout(resolve, failures ? 330 : 95));
    }
    if (same()) {
        discussionBusy = false;
        discussionControls();
    }
}

async function retryDiscussionKnowledge() {
    if (!project || !discussionId || discussionBusy) return;
    const path = project.path, id = discussionId;
    discussionBusy = true;
    discussionControls();
    try {
        const data = await api("knowledge", {path, id, run: run?.id || null, action: "discussion-replay"});
        if (project?.path === path && discussionId === id) adoptDiscussion(data);
    } catch (error) {
        if (project?.path === path && discussionId === id) $("discussion-note").textContent = error.message;
    } finally {
        discussionBusy = false;
        discussionControls();
    }
}

function showDocument(mode, {saveMode = true} = {}) {
    const switched=documentMode!==mode;
    documentMode = mode;
    if (switched && view==="plan" && project) void prepareStage();
    for (const key of ["direct", "plan", "update"]) $("tab-" + key).setAttribute("aria-pressed", String(mode === key));
    $("task").value = drafts[mode];
    if (saveMode && project) remember(draftKey("mode"), mode);
    $("task").placeholder = {direct: "描述要开发的目标或问题…", plan: "从项目讨论生成、导入或编辑 PLAN.md…",
        update: "记录对当前开发计划的变更…"}[mode];
    Editor.render(true);
    startButton();
}

async function openUpdate() {
    const ident = run?.id, path = project?.path, id = discussionId;
    if (!ident) return;
    if (id && updateForRun !== ident) {
        try {
            const query = new URLSearchParams({path, id, run: ident});
            const receipt = await api("discussion?" + query);
            if (run?.id !== ident || discussionId !== id || project?.path !== path) return;
            drafts.update = cached(draftKey("update"), receipt.documents.update || "");
        } catch (error) {
            notice(error.message, true);
            return;
        }
    }
    updateForRun = ident;
    showDocument("update");
}

async function saveDocument() {
    const kind = documentMode, value = drafts[kind], path = project.path, boundRun = kind === "update" ? run?.id : null;
    const id = discussionId || await newDiscussion({carry: true});
    if (!id || project?.path !== path || (kind === "update" && boundRun !== run?.id)) return;
    const before = await api("discussion?" + new URLSearchParams({path, id, ...(boundRun ? {run: boundRun} : {})}));
    const source = discussion?.id === id ? discussion.documents?.[kind] : undefined;
    if (source !== undefined && documentMode === kind && source !== before.documents[kind] &&
            value !== before.documents[kind]) throw new Error("服务器草稿已改变，已保留本页输入。请核对同一讨论的版本。");
    const base_version = await hashText(before.documents[kind] || "");
    if (project?.path !== path || discussionId !== id || (kind === "update" && boundRun !== run?.id)) return;
    const state = await api("plan", {path, id, kind, run: boundRun, text: value, base_version});
    if (project?.path === path && discussionId === id && (kind !== "update" || boundRun === run?.id)) {
        discussion.documents = state.documents;
        if (drafts[kind] === value) {
            drafts[kind] = state.documents[kind];
            remember(draftKey(kind), undefined);
            if (documentMode === kind) showDocument(kind);
        }
    }
}

async function applyUpdate() {
    const ident = run?.id, value = drafts.update, path = project.path;
    if ($("apply-update").disabled) return;
    discussionBusy = true;
    discussionControls();
    try {
        const id = discussionId || await newDiscussion({carry: true});
        if (!id || project?.path !== path || run?.id !== ident) return;
        updateRequest ||= crypto.randomUUID().replaceAll("-", "");
        const result = await api("plan-update", {path, id, run: ident, text: value, request: updateRequest});
        notice(`更新 ${result.number} 已提交。Planner 将在安全检查点读取，暂停的运行可点击继续。`);
        clearTimeout(pollTimer);
        void poll(ident);
    } catch (error) {
        notice(error.message, true);
    } finally {
        discussionBusy = false;
        discussionControls();
    }
}

async function selectProject(path, register = false) {
    ++networkViewEpoch;
    showNetwork();
    if (!path) return;
    const selection = ++projectVersion;
    const priorRun = activeId;
    resetPoll();
    clearConnection();
    projectLoading = true;
    startButton();
    ++catalogVersion;
    catalog = null;
    if (options) showRoles();
    try {
        const result = register ? await api("project", {path}) : await api("project?path=" + encodeURIComponent(path));
        if (selection !== projectVersion) return;
        project = result;
        sessionStorage.setItem("aidw-selected-project", result.path);
        ++streamEpoch;
        discussionBusy = false;
        showStream(null);
        resetAttachments();
        if ($("attachments-dialog").open) $("attachments-dialog").close();
        if (register) settings.projects = [result.path, ...settings.projects.filter(item => item !== result.path)];
        showProjects();
        $("project-path").textContent = result.path;
        $("knowledge").disabled = false;
        discussion = discussionId = null;
        $("message").value = "";
        drafts = {direct: cached(draftKey("direct"), ""), plan: cached(draftKey("plan"), ""), update: ""};
        draftOptions = stageReference = null;
        stageLoading = false;
        ++stageRequest;
        reset();
        showDiscussion();
        if (result.runs.length) {
            const saved = sessionStorage.getItem("aidw-run:" + result.path);
            openRun((result.runs.find(item => item.id === saved) || result.runs[0]).id);
        }
        if (result.discussions.length) {
            const saved = sessionStorage.getItem("aidw-discussion:" + result.path);
            await openDiscussion((result.discussions.find(item => item.id === saved) || result.discussions[0]).id);
        }
        if (view === "plan") {
            const savedMode = cached(draftKey("mode"), "plan");
            if (savedMode === "update" && activeId) {
                if (run && run.status !== "COMPLETED") await openUpdate();
                else showDocument("update", {saveMode: false});
            } else showDocument(savedMode === "direct" ? "direct" : "plan");
            if (!draftOptions && !stageLoading) void prepareStage();
        }
        if (view === "overview" || view === "insights") Insights.open(view);
    } catch (error) {
        if (selection !== projectVersion) return;
        if (priorRun && priorRun === activeId) void poll(priorRun);
        throw error;
    } finally {
        if (selection === projectVersion) {
            projectLoading = false;
            startButton();
            void refresh();
        }
    }
}

function reset() {
    resetPoll();
    clearConnection();
    activeId = run = null;
    stageDelivery = null;
    runNetwork = null;
    drafts.update = "";
    $("isolated").disabled = false;
    $("isolated").checked = false;
    runOptions = clockSample = null;
    Monitor.setScope(null);
    showDocument("direct", {saveMode: false});
    render([], true);
    showHistory();
}

function openRun(id) {
    resetPoll();
    clearConnection();
    activeId = id;
    run = null;
    stageDelivery = null;
    runNetwork = null;
    deliveryPollUntil = 0;
    if (project) sessionStorage.setItem("aidw-run:" + project.path, id);
    changes = [];
    drafts.update = "";
    updateForRun = updateRequest = null;
    if (documentMode === "update") showDocument("plan", {saveMode: false});
    runOptions = clockSample = null;
    Monitor.setScope(id);
    if (view === "work") showSettings();
    render([], true);
    renderStageDelivery();
    showHistory();
    void poll(id, true);
    if (view === "insights") Insights.open(view);
}

async function readKnowledge(scope = null) {
    if (!project) return;
    const path = project.path, serial = ++knowledgeRequest;
    const params = new URLSearchParams({path});
    if (scope) params.set("run", scope);
    $("knowledge-error").textContent = "";
    try {
        const result = await api("knowledge?" + params);
        if (serial !== knowledgeRequest || path !== project?.path) return;
        knowledgeRun = scope;
        renderKnowledge(result);
    } catch (error) {
        if (serial === knowledgeRequest) $("knowledge-error").textContent = error.message;
    }
}

let skillRun = null, skillRequest = 0;
const skillStatuses = {
    draft: "草案", verified: "已验证", stale: "待复验", disabled: "已停用",
    trial: "可试验", inapplicable: "当前工程不适用", conflict: "同名工程技能优先",
};

function skillParams() {
    const params = new URLSearchParams({path: project.path});
    if (skillRun) params.set("id", skillRun);
    return params;
}

async function readSkills() {
    if (!project) return;
    const serial = ++skillRequest, params = skillParams();
    const current = () => $("skills-dialog").open && serial === skillRequest && project?.path === params.get("path");
    const list = $("skill-list");
    list.replaceChildren();
    $("skill-message").textContent = "正在读取…";
    $("skill-resync").disabled = !skillRun || run?.status === "RUNNING" || !!run?.pending;
    try {
        const response = await api("skills?" + params);
        if (!current()) return;
        $("skill-scope").textContent = (response.scope === "isolated" ? "独立副本 · " : "工程 · ") +
            response.workspace + " · 按需读取。当前目录之外的原生技能由 Codex 管理。";
        $("skill-message").textContent = response.omitted ? "还有 " + response.omitted + " 项未显示。" :
            response.skills.length ? "" : "此作用域暂无技能。实际工种有可复用方法时可在原回合提出。";
        for (const row of response.skills) {
            const entry = document.createElement("details");
            entry.dataset.status = row.status;
            entry.dataset.search = (row.name + " " + row.description + " " + row.stack).toLowerCase();
            const label = document.createElement("summary");
            const description = document.createElement("p");
            label.textContent = row.name + " · " + (row.scope === "general" ? "通用" : "工程") + " · " +
                (skillStatuses[row.status] || row.status) + (row.selected ? "" : " · 未选用");
            description.textContent = row.description + " · " + row.stack + " · " + row.revision;
            entry.append(label, description);
            let loaded = false;
            entry.addEventListener("toggle", async () => {
                if (!entry.open || loaded || !current()) return;
                loaded = true;
                try {
                    const query = new URLSearchParams(params);
                    query.set("skill", row.id);
                    const detail = await api("skills?" + query);
                    if (!current()) return;
                    const info = document.createElement("p");
                    info.textContent = "前置文件 " + row.requires.join("、") + " · " + (detail.reason || "按需查看原件") +
                        " · 最近验证 " + (detail.last_verified?.at ? new Date(detail.last_verified.at * 1000).toLocaleString() : "未知") +
                        " · 最近执行 " + (detail.last_use?.status || "未知");
                    const material = document.createElement("pre");
                    material.textContent = detail.markdown + "\n脚本\n" + detail.script + "\n断言 " + detail.artifact + " 包含 " + detail.expect;
                    const provenance = document.createElement("pre");
                    provenance.textContent = JSON.stringify({source: row.source, revisions: detail.revisions,
                        evidence: detail.evidence}, null, 2);
                    const controls = document.createElement("div");
                    controls.className = "document-controls";
                    entry.append(info, material, provenance, controls);
                    function action(label, value, body) {
                        const button = document.createElement("button");
                        button.type = "button";
                        button.textContent = label;
                        button.onclick = async () => {
                            if (!current()) return;
                            button.disabled = true;
                            try {
                                await api("skills", {path: params.get("path"), id: params.get("id"),
                                    skill: row.id, etag: row.etag, action: value, body: body?.value});
                                if (current()) await readSkills();
                            } catch (error) {
                                if (current()) $("skill-message").textContent = error.message;
                            } finally {
                                button.disabled = false;
                            }
                        };
                        controls.append(button);
                    }
                    if (row.scope === "project") {
                        const body = document.createElement("textarea");
                        body.rows = 4;
                        body.maxLength = 8000;
                        body.setAttribute("aria-label", "编辑技能说明");
                        body.value = detail.markdown.split("\n---\n\n").slice(1).join("\n---\n\n").trim();
                        entry.append(body);
                        action("保存为待验证修订", "update", body);
                        if (row.status === "disabled") action("重新启用", "enable");
                        else action("停用", "disable");
                        if (["draft", "stale"].includes(row.status)) action("选定复验", "retest");
                        if (row.status === "verified" && response.scope !== "isolated") action("共享为通用候选", "share");
                    } else if (row.selected) action("本工程停用", "disable");
                    else if (["trial", "verified"].includes(row.status)) action("本工程选用", "enable");
                } catch (error) {
                    if (current()) $("skill-message").textContent = error.message;
                    loaded = false;
                }
            });
            list.append(entry);
        }
        filterSkills();
    } catch (error) {
        if (current()) $("skill-message").textContent = error.message;
    }
}

$("open-skills").onclick = () => {
    if (!project) return notice("请选择已登记的工程。", true);
    skillRun = run?.id || null;
    $("skills-dialog").showModal();
    void readSkills();
};
$("close-skills").onclick = () => $("skills-dialog").close();
$("skill-refresh").onclick = () => void readSkills();
$("skill-project").onclick = () => { skillRun = null; void readSkills(); };
$("skill-run").onclick = () => { skillRun = run?.id || null; void readSkills(); };
$("skill-resync").onclick = async () => {
    if (!project || !skillRun) return;
    try {
        await api("skills", {path: project.path, id: skillRun, action: "resync"});
        await readSkills();
    } catch (error) {
        $("skill-message").textContent = error.message;
    }
};

function renderKnowledge(data) {
    knowledge = data;
    const docs = $("knowledge-documents"), facts = $("fact-list");
    $("knowledge-source").textContent = (data.isolated ? "独立副本 · " : "工程 · ") + data.project;
    $("work-knowledge").hidden = !run?.isolated;
    $("work-knowledge").textContent = data.isolated ? "返回源工程知识" : "查看副本知识";
    $("replay-knowledge").hidden = !run?.knowledge_issue;
    $("knowledge-error").textContent = (data.issues || []).map(item => item.path + " · " + item.reason).join("\n");
    $("knowledge-edit").hidden = $("fact-form").hidden = !!data.isolated;
    $("knowledge-notes").value = data.notes.text;
    $("knowledge-notes").readOnly = data.notes.version === null;
    $("save-knowledge").disabled = data.notes.version === null;
    docs.replaceChildren();
    for (const item of data.documents) {
        const section = make("details");
        const body = make("div");
        body.className = "markdown";
        renderMarkdown(body, item.text);
        section.append(make("summary", item.kind + " · " + item.path), make("small", item.source + " · " +
            new Date(item.updated_at * 1000).toLocaleString() + (item.partial ? " · 摘录" : "")), body);
        docs.append(section);
    }
    if (!docs.childElementCount) docs.append(make("p", "此工程暂无权威知识文档。"));
    facts.replaceChildren();
    const label = {CONFIRMED: "确认", PENDING: "未决", OBSERVED: "观察", SUPERSEDED: "已替代"};
    const state = {conflict: " · 有冲突", superseded: " · 已替代"};
    const replace = $("fact-replaces"), selected = replace.value, choices = new Set();
    replace.replaceChildren(new Option("新增决定", ""));
    for (const fact of [...data.facts].reverse()) {
        const entry = details(label[fact.kind] + (state[fact.state] || "") + " · " + fact.statement.slice(0, 65), fact.statement);
        const origin = fact.source.user_message ? `用户消息 #${fact.source.user_message} · ${fact.source.excerpt || ""}` : "";
        entry.append(make("small", [fact.source.label, fact.source.path, fact.source.request,
            origin, fact.source.qualification, new Date(fact.at * 1000).toLocaleString(),
            fact.supersedes ? "已关联旧决定" : ""].filter(Boolean).join(" · ")));
        if (fact.source.attachments?.length) {
            const materials = make("div");
            materials.className = "attachment-list";
            if (fact.source.attachment_location) materials.append(make("small", fact.source.attachment_location));
            for (const row of fact.source.attachments) {
                const link = make("button", row.name);
                link.onclick = () => void downloadAttachment(project.path, row);
                materials.append(link);
            }
            entry.append(materials);
        }
        facts.append(entry);
        if (fact.state !== "superseded" && !choices.has(fact.id)) {
            replace.add(new Option(fact.statement.slice(0, 100), fact.id));
            choices.add(fact.id);
        }
    }
    if (choices.has(selected)) replace.value = selected;
    if (!facts.childElementCount) facts.append(make("p", "暂无结构化记录。"));
}

async function writeKnowledge(args) {
    const path = project?.path;
    if (!path) return;
    const serial = ++knowledgeRequest;
    try {
        const result = await api("knowledge", {path, ...args});
        if (path !== project?.path || serial !== knowledgeRequest) return;
        renderKnowledge(result);
        $("knowledge-error").textContent ||= "已保存。";
        if (args.action === "confirm") $("fact-form").reset();
    } catch (error) {
        if (path === project?.path && serial === knowledgeRequest) $("knowledge-error").textContent = error.message;
    }
}

function details(title, content, open = false) {
    const entry = make("details");
    entry.open = open;
    const paragraph = make("p", content);
    paragraph.className = "result-text";
    entry.append(make("summary", title), paragraph);
    return entry;
}

function recordText(row) {
    const result = row.result, evidence = result?.evidence, model = row.model;
    const controller = row.controller;
    return [row.reason,
        row.first_cause ? "首因 · "+row.first_cause.category+" · "+(row.first_cause.detail||"见原始命令") : "",
        row.access ? "本回合命令访问探测 · "+JSON.stringify(row.access.actual?.checks) : "",
        row.observer_review_due ? "尚未应用 · 在途收到新裁定，需重新规划" : "",
        result?.observer_reply?.map(x=>"Observer · "+(x.adopt?"采纳":"未采纳")+" · "+x.reason).join("\n"),
        row.proposal_error ? "模型已结束 · 提案未应用 · " + row.proposal_error.code + " · " + row.proposal_error.field : "",
        row.correction_index ? "技术纠正 " + row.correction_index + "/3 · 原提案 #" + row.correction_of : "",
        result?.summary, result?.basis, row.assignment, row.superseded_by_update ? "由在途计划更新替代" : "",
        Number.isInteger(row.revision) ? "计划修订 " + row.revision : "",
        result?.files?.length ? "修改文件\n" + result.files.join("\n") : "",
        result?.commands?.length ? "已记录命令\n" + result.commands.map(item =>
            (item.sequence ? "#" + item.sequence + " " : "") + "[" + item.exit_code + "] " + item.command).join("\n") : "",
        result?.checks?.length ? "测试引用 " + result.checks.map(n => "#" + n).join("、") : "",
        evidence?.recovered ? "恢复自 #" + (row.source_turn ?? evidence.turn) + " · 原裁定 " +
            (Timeline.verdict[evidence.original_verdict] || evidence.original_verdict || "未记录") +
            " · 应用裁定 " + (Timeline.verdict[result.verdict] || result.verdict || "—") : "",
        evidence?.note, evidence?.gap,
        row.outcome==="plan_update" ? "" : "选择 "+(model?.selected || "未知")+" / "+(model?.effort || "未知")+
            " · 请求 "+(model?.requested || "未知")+" / "+(model?.requested_effort || "未知")+
            " · 提供方路由 "+(model?.provider_model || "未知")+" / "+(model?.provider_effort || "未知"),
        row.outcome !== "plan_update" ? "控制器 " + (controller?.version || "版本未记录") +
            (controller?.source ? " · " + controller.source : "") : "",
    ].filter(Boolean).join("\n\n");
}

$("watch-history").ontoggle=event=>{
    if(event.newState==="open" && run) observationView(run);
};
function observationView(state){
    const list=state.observations||[], last=list.at(-1), btn=$("watch-button"), panel=$("watch-history");
    const running=last?.status==="observing" && state.status==="RUNNING" && !state.recoverable_checkpoint;
    btn.textContent="Observer · "+(running?"观察中":state.options.roles?.Observer?.enabled===false?"已停用":
        last?.status==="unknown"?"退出待核":"休眠")+(list.length?" "+list.length:"");
    btn.classList.toggle("observing",running);
    if(!panel.matches(":popover-open")) return;
    const top=panel.scrollTop, legacy=state.options, pauses=state.pause_events||[];
    const names={complexity:"进展待核",role:"角色长回合",step:"步骤长耗时",repeat:"重复缺陷",dispatch:"步骤多次派发",repair:"多次返修",
        environment:"执行环境异常",failure:"连续命令失败"};
    const outcomes={observing:running?"观察中":"待对账",failed:"评估失败",judged:"已裁定",stale:"目标已失效",unknown:"退出待核"};
    panel.replaceChildren(make("strong","Observer · 独立观察记录"),
        make("p","无异常时休眠。主流程与观察并行时，有效时间只计一次。按 Esc 返回。"),
        make("small","已记录暂停 "+(state.pause_events?pauses.length:"未知")+"　"+pauses.slice(-4).map(x=>"#"+x.turn+" "+x.source).join(" · ")));
    if(legacy.repairs!=null || legacy.timeout!=null || Object.values(legacy.roles||{}).some(x=>x.timeout))
        panel.append(make("p","旧参数仅供追溯 · 返修 "+(legacy.repairs??"—")+" · 时限 "+(legacy.timeout??"—")+" 秒　"+
            Object.entries(legacy.roles||{}).filter(([,v])=>v.timeout).map(([r,v])=>r+" "+v.timeout+"s").join(" ")));
    const why={new_environment:"新的环境异常",new_failure:"重复命令失败",first_risk:"初次风险",
        progress_unclear:"进展待核",new_unresolved_issue:"新增未决问题",unresolved_recheck:"未决复查",
        worsening_failure:"失败加重",progress_unknown:"持续无进展证据",below_threshold:"未达观察条件",
        watch_progress:"等待进展",coalesced:"合并复查",operation_in_progress:"命令在途",evidence_advanced:"已有新证据",
        retry_incomplete:"上次评估未完成",pending_exit:"退出待核",failed_or_stale_backoff:"等待新证据"};
    if(state.observer_watch) panel.append(make("small","最近判断 · "+(why[state.observer_watch.reason]||state.observer_watch.reason)));
    if(!list.length) panel.append(make("p",state.observer_unavailable||"尚无观察调用。长回合、反复缺陷或环境异常可能触发观察。"));
    for(const o of [...list].reverse()){
        const t=o.target, j=o.judgment, card=make("section");
        const main=state.history.find(r=>r.turn===t.turn)|| (state.pending?.turn===t.turn?state.pending:null);
        card.append(make("strong",outcomes[o.status]+" · #"+t.turn+" "+t.stage+" / "+(t.scope[0]||"总体")),
            make("p",Object.keys(o.signals).map(x=>names[x]||x).join(" · ")));
        const now=Date.now()/1000, finish=o.finished_at||now;
        if (main?.started_at && (o.finished_at||running)){
            const start=Math.min(main.started_at,o.started_at), end=Math.max(main.finished_at||now,finish);
            for(const [label,a,b] of [[t.stage,main.started_at,main.finished_at||now],["Observer",o.started_at,finish]]){
                const band=make("div"),bar=make("i");
                band.className="parallel-band";
                bar.style.marginLeft=100*(a-start)/Math.max(.01,end-start)+"%";
                bar.style.width=100*(b-a)/Math.max(.01,end-start)+"%";
                band.append(bar);
                card.append(make("small",label+" · "+Math.max(0,b-a).toFixed(1)+" s"),band);
            }
        }
        card.append(make("small",(t.channel==="live"?"在途观察":"结算边界")+" · "+(o.model.requested||o.model.selected||"未知")+" / "+
            (o.model.requested_effort||o.model.effort||"未知")+" · 输入 "+(o.model.cli_usage?.input_tokens??"未知")+" / 输出 "+(o.model.cli_usage?.output_tokens??"未知")));
        card.append(make("small"," · 快照 "+(o.ref?.slice(0,12) || "未知")+" · "+(o.intervention_at?"请求受控收尾":j?.action||"观察")));
        if(o.level) card.append(make("small",o.level+" · "+(why[o.watch?.reason]||o.watch?.reason||"")));
        if(j) card.append(make("p",j.reason+"　"+j.strategy),make("small","不确定性 · "+j.uncertainty+"　复查 · "+j.condition+" / "+j.seconds+" s"));
        card.append(make("p",o.handled?"Planner #"+o.handled.turn+" · "+(o.handled.adopt?"采纳":"未采纳")+" · "+o.handled.reason:
            o.discarded||o.failure||o.deferred||(o.shown_at?"已提供给 Planner #"+o.shown_at:"")||(o.delivery==="deferred_final"?"随交付保留 · 未作采纳裁定":"")||(j?"待 Planner 复核":"等待结算")));
        panel.append(card);
    }
    panel.scrollTop=top;
}

function modelMap() {
    if (!run || !options) return;
    const box=$("model-map");
    const rows=roleNames.map(role=>{
        const next=run.options.roles?.[role];
        if(role==="Observer" && !next) return [role,"旧配置 · 接续时按 Planner 初始化",describe(options.roles[role])];
        return [role,describe(next),describe(options.roles[role])];
    });
    const difference=rows.filter(([,next,saved])=>next!==saved).length;
    $("role-compare").textContent=difference ? "模型对照 · "+difference+" 项不同" : "模型对照";
    if (!box.matches(":popover-open")) return;
    const table=make("table");
    for (const cells of [["后台角色","本 Run 配置","日常设置"],...rows]) {
        const tr=table.insertRow();
        for (const value of cells) tr.insertCell().textContent=value;
        if (tr.rowIndex>0 && cells[1]!==cells[2]) tr.className="warn";
    }
    const model=run.pending?.model;
    box.replaceChildren(make("strong","执行参数 · 后续派发依据"),table,
        make("p","Discussion · 日常独立配置　"+describe(options.discussion)),
        make("p",$("agent-role").title+" · 提供方路由 "+(model?.provider_model || "未知")+" / "+(model?.provider_effort || "未知")),
        make("small",runOptions ? "编辑尚未应用，按继续后生效。" : "修改日常设置不影响已有 Run。可在检查点编辑本 Run 参数。"));
}
$("model-map").ontoggle=async event=>{
    if (event.newState==="open") {
        modelMap();
        try { await daily(); modelMap(); } catch { notice("日常配置暂未刷新。",true); }
    }
};

function render(activity, first = false) {
    const state = run, status = state?.status;
    const active = Timeline.running(state);
    const role = Timeline.roles[(active && state.pending?.stage) || state?.stage]?.[0];
    const statusText = state?.recoverable_checkpoint ? "待接续" :
        activeId && !state ? "正在登记" : states[status] || status || "未启动";
    $("run-status").textContent = statusText;
    $("run-status").className = "badge " + (status === "COMPLETED" ? "good" : status === "PAUSED" ? "warn" : "");
    $("shared-run").textContent = statusText + (status !== "COMPLETED" && role ? " · " + role + (state.pending && active ? " #" + state.pending.turn : " 待开始") : "");
    $("run-body").hidden = !state;
    $("run-empty").hidden = !!state;
    $("isolated").disabled = !!unresolvedRun();
    $("edit-run-settings").hidden = status !== "PAUSED" && !state?.recoverable_checkpoint;
    $("edit-run-settings").textContent = runOptions ? "退出本 Run 参数编辑" : "编辑本 Run 参数";
    $("resume").disabled = offline || changing || (status !== "PAUSED" && !state?.recoverable_checkpoint);
    const scopedRun = view === "diagnostics" ? Diagnostics.selectedRun() || activeId : activeId;
    $("network-scope").options[1].disabled = !scopedRun;
    if (!scopedRun) $("network-scope").value = "project";
    $("network-check").disabled = !!probeRequest || !project;
    $("stop").disabled = offline || changing || !active;
    $("pause").disabled = $("stop").disabled || !!state?.pause_requested;
    startButton();
    if (!state) return;
    const assigned = Object.values(runNetwork?.actual_roles || {}).map(row =>
        (Timeline.roles[row.role]?.[0] || row.role) + " #" + row.turn + " " + (
            row.status === "native_readback" ? nativeNetworkLabel(row) :
                networkStatuses[row.status] || (networkNames[row.requested] ?? "历史记录")));
    const last = Object.values(runNetwork?.last_checks || {}).sort((a, b) => b.at - a.at)[0];
    $("run-network-result").textContent = [
        networkNames.default, assigned.join("，"),
        last ? "最近诊断 " + new Date(last.at * 1000).toLocaleString() + " · " + networkBrief(last)
             : "本运行暂无诊断记录",
    ].filter(Boolean).join(" · ");
    if (unresolvedRun()) $("isolated").title = "未结运行使用原工作区。";
    else $("isolated").removeAttribute("title");
    $("run-task").textContent = state.task.split("\n")[0].replace(/^#+\s+/,"").slice(0, 160) || "运行 " + state.id;
    $("run-task").title = state.id;
    const agent=$("agent-role"), dispatch=state.pending?.model;
    const assignedNow=active && state.pending;
    const prefix=assignedNow ? role+" · #"+state.pending.turn+" · " :
        state.recoverable_checkpoint ? "上次执行待接续" : status==="COMPLETED" ? "无在途 Agent" :
        (role ? role+" · " : "")+(status==="PAUSED" ? "待继续" : "待开始");
    const identity=dispatch?.requested ? "请求 "+dispatch.requested+" / "+(dispatch.requested_effort || "未知") :
        dispatch?.selected ? "已选 "+describe(dispatch) : "请求未知";
    // The persistent run header already presents the role and turn.
    agent.textContent=assignedNow ? identity : prefix;
    agent.title=assignedNow ? prefix+identity : prefix;
    $("agent-box").setAttribute("aria-label","当前 Agent · "+agent.title);
    modelMap();
    $("run-identity").textContent = "Run " + state.id.slice(0,8);
    $("run-identity").title = state.id;
    $("run-full-id").textContent = "Run " + state.id + (state.plan_document ? " · " + state.plan_document : "");
    const observed=state.observations?.length || 0;
    $("run-metrics").textContent = "共享 "+(state.turns+observed)+"/"+turnLabel(state.options.turns)+" · 主 "+state.turns+" + 观察 "+observed+" · 返修 "+state.repairs;
    observationView(state);
    const corrected = state.history.filter(row=>row.correction_index).length;
    if (corrected) $("run-metrics").textContent += " · 技术纠正 " + corrected;
    const waiting = changes.length - (state.plan_revision || 0);
    $("run-note").textContent = [state.recoverable_checkpoint ? "可从上次检查点继续。" : state.note,
        state.pause_requested ? "当前工种结束后暂停。" : "", waiting > 0 ? waiting + " 项计划更新等待检查点。" : ""].filter(Boolean).join(" ");
    const signature = JSON.stringify([state.id, state.status, state.results, state.progress, state.history, state.pending, state.observations, active, changes]);
    if (signature !== lastResults || first) {
        lastResults = signature;
        Flow.render(state);
    }
    paintClocks();
    const logSignature = JSON.stringify([state.id, activity]);
    if (logSignature !== lastActivity) {
        lastActivity = logSignature;
        const log = $("activity"), scroll = log.scrollTop;
        const following = log.scrollHeight - scroll - log.clientHeight <= 18;
        log.replaceChildren(...activity.map(row => {
            const issue = row.kind === "encoding_warning" ? "CLI 事件不是有效 UTF-8，已跳过该行。" :
                row.output_encoding_issue || /[\ufffd\u0000]/.test(row.output || "") ? "原始工具输出含无法确认的字符。" : "";
            return make("div", "#" + row.turn + (row.sequence ? "/命令 " + row.sequence : "") + " " + row.kind +
                (row.command ? " " + row.command : "") + (row.exit_code !== undefined ? " [退出 " + row.exit_code + "]" : "") +
                [row.message || row.output || row.category, issue, row.output_truncated ? "仅显示输出尾部。" : ""]
                    .filter(Boolean).map(line => "\n" + line).join(""));
        }));
        if (!log.childElementCount) log.append(make("div", "等待实际模型或工具活动…"));
        log.scrollTop = following ? log.scrollHeight : scroll;
    }
}

// One selected run, one timer and one read. No implicit lifecycle actions.
let reading = null, closedSession = false;
function resetPoll() {
    ++runEpoch;
    clearTimeout(pollTimer);
    reading?.abort();
    reading = null;
}

function wakePoll() {
    if (activeId && !closedSession && !projectLoading && !document.hidden && !reading) {
        const id = activeId, epoch = runEpoch;
        clearTimeout(pollTimer);
        pollTimer = setTimeout(() => { if (epoch === runEpoch) void poll(id); }, 60);
    }
}
for (const event of ["online","focus","pageshow"]) window.addEventListener(event,wakePoll);
document.addEventListener("visibilitychange",wakePoll);
window.addEventListener("pagehide",resetPoll);

async function poll(id, first = false) {
    if (!id || id !== activeId || closedSession) return;
    clearTimeout(pollTimer);
    if (reading) {
        reading.refresh = true;
        return;
    }
    const epoch = runEpoch, controller = reading = new AbortController();
    const current = () => id===activeId && epoch===runEpoch && controller===reading;
    const timeout = setTimeout(()=>controller.abort(),15000);
    let delay = 0;
    try {
        let data;
        try {
            data = await api("run?id=" + encodeURIComponent(id),undefined,controller.signal);
        } catch {
            if (current()) {
                connectionFailed();
                delay = 2500;
            }
            return;
        }
        if (!current()) return;
        delay = await applySnapshot(id,first,current,data,controller.signal);
    } finally {
        clearTimeout(timeout);
        if (current()) {
            reading = null;
            if (controller.refresh) delay = 0;
            if (delay || controller.refresh) pollTimer = setTimeout(() => {
                if (epoch === runEpoch) void poll(id,first && offline);
            },delay);
        }
    }
}

async function applySnapshot(id,first,current,data,signal) {
    const previous=run?.status;
    if (offline) {
        clearConnection();
        showNotice("connection","连接已恢复，已读回本 Run 的最新状态。","success");
    }
    run = data.run || null;
    if (runOptions && run && run.status!=="PAUSED" && !run.recoverable_checkpoint) runOptions=null;
    stageDelivery = data.stage_delivery;
    runNetwork = data.network;
    clockSample = Timeline.observeClock(run,clockSample,data.server_time,data.active_time,performance.now());
    if (project && run?.status) {
        const record = project.runs.find(row => row.id === id);
        if (record) {
            const completed=record.status!=="COMPLETED" && run.status==="COMPLETED";
            record.status = run.status;
            if (completed && view==="plan") void prepareStage();
            const selected = $("history").querySelector("button.active");
            if (selected) selected.title = record.task + " · " + (states[record.status] || record.status);
        }
    }
    if (first && documentMode === "update" && run && run.status !== "COMPLETED" && updateForRun !== id) void openUpdate();
    if (run?.status === "COMPLETED" && previous !== "COMPLETED") deliveryPollUntil = Date.now() + 15000;
    showRuntime(data.notifications);
    changes = data.plan_updates || [];
    pending = !!data.queued;
    render(data.activity || [], first && !!run);
    renderStageDelivery();
    if (data.queued || (run?.status === "RUNNING" && !run.recoverable_checkpoint) ||
        (stageDelivery?.status === "pending" && Date.now() < deliveryPollUntil)) {
        return 950;
    } else if (!first && previous !== run?.status && project) {
        const selected = project.path;
        try {
            const refreshed = await api("project?path=" + encodeURIComponent(selected),undefined,signal);
            if (current() && project?.path === selected) {
                project = refreshed;
                showHistory();
                renderStageContext();
            }
        } catch {
            if (current()) notice("运行已读回，暂未刷新工程历史列表。重新选择当前工程可再次读取。",true);
        }
    }
    return run?.status==="PAUSED" || run?.recoverable_checkpoint ? 6000 : 0;
}

function renderStageDelivery() {
    const complete = run?.status === "COMPLETED";
    $("stage-delivery").hidden = !complete;
    if (!complete) return;
    const row = stageDelivery || {status: "pending"};
    $("stage-delivery-status").textContent = ({
        ready: row.historical ? "可下载 · 历史回溯交付" : "可下载 · 总体裁定后的阶段交付",
        historical: "该完成运行可按已有证据导出历史交付。",
        pending: "交付生成中。若上次生成中断，可重试。",
        failed: row.message || "交付生成失败，可重试。"
    })[row.status] || "";
    $("download-stage").hidden = row.status !== "ready";
    $("retry-stage").hidden = !["historical", "failed", "pending"].includes(row.status);
    $("retry-stage").textContent = row.status === "historical" ? "导出历史交付" : "重试生成";
}

$("download-stage").onclick = async () => {
    const id = run?.id, path = project?.path, row = stageDelivery;
    if (!id || !path || row?.status !== "ready") return;
    try {
        const query = new URLSearchParams({path, id});
        const response = await fetch("/api/stage-delivery?" + query, {headers: {"X-AIDW-Session": session}});
        if (!response.ok) {
            if (run?.id === id && project?.path === path) {
                stageDelivery = {status: "failed", message: "交付文件无法下载，请重试生成。"};
                renderStageDelivery();
            }
            throw new Error((await response.json()).error);
        }
        downloadBlob(await response.blob(), row.name);
    } catch (error) { notice(error.message, true); }
};

$("retry-stage").onclick = async () => {
    const id = run?.id, path = project?.path, button = $("retry-stage");
    if (!id || !path || button.disabled) return;
    button.disabled = true;
    try {
        const row = await api("stage-delivery", {id, path});
        if (run?.id === id && project?.path === path) {
            stageDelivery = row;
            renderStageDelivery();
        }
    } catch (error) { notice(error.message, true); }
    finally { button.disabled = false; }
};

async function hashText(text) {
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
}

async function submit(event) {
    event.preventDefault();
    if ($("start").disabled || !project || !options) return;
    const selection = projectVersion, mode = documentMode, origin = discussionId;
    const key=stageKey;
    const payload = {project: project.path, task: drafts[mode], options: structuredClone(draftOptions || options),
        isolated: $("isolated").checked, plan: mode === "plan", preceding: stageReference?.choice ?? ""};
    pending = true;
    startButton();
    notice("");
    try {
        const confirmed=await daily();
        if (!confirmed || settingsRevision!==savedRevision || key!==stageKey || key!==slot() || mode!==documentMode || !draftOptions)
            throw new Error("请等待阶段和日常配置就绪。");
        const fresh=mergeStage({base:options,fields:[...edits],options:draftOptions});
        if (JSON.stringify(fresh)!==JSON.stringify(payload.options)) {
            draftOptions=fresh;
            storeStage();
            showSettings();
            throw new Error("配置刚刚发生变化，已刷新本阶段选项，请按显示配置启动。");
        }
        const invalid=Object.values(fresh.roles).find(blocks);
        if (invalid) throw new Error(blocks(invalid));
        if (payload.plan) await saveDocument();
        if (projectVersion !== selection || project?.path !== payload.project ||
                (origin && origin !== discussionId) || drafts[mode] !== payload.task) return;
        payload.discussion = discussionId;
        const id = (await hashText(JSON.stringify([payload.project, payload.discussion, payload.preceding,
            payload.task, payload.isolated, payload.plan]))).slice(0, 32);
        if (projectVersion !== selection || payload.discussion !== discussionId ||
                payload.preceding!==(stageReference?.choice ?? "") || !draftOptions ||
                JSON.stringify(payload.options)!==JSON.stringify(draftOptions)) {
            notice("阶段内容已变化，未启动。请以当前配置为准。",true);
            return;
        }
        const accepted = await api("start", {id, ...payload});
        if (projectVersion !== selection || project?.path !== payload.project) return;
        remember(key,undefined);
        stageKey=null;
        draftOptions=null;
        showView("work");
        openRun(accepted.id);
        const refreshed = await api("project?path=" + encodeURIComponent(payload.project));
        if (projectVersion === selection && activeId === accepted.id) {
            project = refreshed;
            showHistory();
        }
    } catch (error) {
        notice(error.message, true);
    } finally {
        pending = false;
        startButton();
    }
}

function nativeNetworkLabel(row) {
    return row.network_access === true ? "原生沙箱允许网络" :
        row.network_access === false ? "原生沙箱限制网络" : "原生网络状态未知";
}

function networkBrief(row) {
    if (row.status !== "observed") return networkStatuses[row.status] || "未取得网络证据";
    const count = row.results.filter(item => item.http !== null).length;
    return count ? count + "/" + row.results.length + " 个端点返回 HTTP" :
        row.network_access === false && row.network_disabled === "1" ? "原生限制已观察到，无 HTTP 响应" : "无 HTTP 响应";
}

function showNetwork(row) {
    const container = $("network-result");
    if (!row) {
        container.textContent = "当前范围和工种尚未验证。";
        return;
    }
    const role = row.role === "discussion" ? "Discussion" : Timeline.roles[row.role]?.[0] || row.role;
    container.replaceChildren(make("p", [role, networkNames[row.requested], nativeNetworkLabel(row),
        networkBrief(row), new Date(row.at * 1000).toLocaleString(), row.client_version, row.scope]
        .filter(Boolean).join(" · ")));
    const lines = (row.results || []).map(item => {
        const route = item.hops.length ? item.initial_host + " → " + item.final_host : item.initial_host;
        return route + " · " + (item.http === null ? "—" : "HTTP " + item.http) + " · " +
            (item.error ? (networkStatuses[item.error] || item.error) + " · " : "") + item.elapsed_ms + " ms";
    });
    for (const line of lines) container.append(make("div", line));
    if (row.local_write) container.append(make("div", row.local_write.allowed === false ? "工作目录写入被拒绝" :
        row.local_write.readback && row.local_write.cleaned ? "工作目录写入、读回、清理已验证" : "写入保护证据不完整"));
    if (row.workspace) container.append(make("div", row.workspace));
}

function networkSelection() {
    const selected = $("network-scope").value === "run" && (Diagnostics.selectedRun() || run?.id);
    return {path: project.path, role: $("network-role").value, id: selected || ""};
}

async function readNetwork() {
    const epoch = ++networkViewEpoch;
    if (!project || probeRequest) return;
    const scope = networkSelection();
    try {
        const result = await api("network?" + new URLSearchParams(scope));
        if (epoch === networkViewEpoch && scope.path === project?.path) showNetwork(result.last_checks[scope.role]);
    } catch (error) {
        if (epoch === networkViewEpoch) $("network-result").textContent = error.message;
    }
}

async function testNetwork() {
    if (!project || probeRequest) return;
    const scope = networkSelection();
    const request = probeRequest = crypto.randomUUID().replaceAll("-", "");
    ++networkViewEpoch;
    $("network-check").disabled = true;
    $("network-cancel").disabled = false;
    $("network-result").textContent = "正在执行 Codex 原生网络诊断…";
    try {
        const row = await api("network-check", {...scope, request, url: $("network-url").value.trim()});
        if (scope.path === project?.path && JSON.stringify(networkSelection()) === JSON.stringify(scope)) showNetwork(row);
    } catch (error) {
        if (scope.path === project?.path) $("network-result").textContent = error.message;
    } finally {
        probeRequest = null;
        $("network-check").disabled = !project;
        $("network-cancel").disabled = true;
        if (project && JSON.stringify(networkSelection()) !== JSON.stringify(scope)) void readNetwork();
    }
}

async function changeRun(kind) {
    if (!activeId || changing) return;
    changing = true;
    $("resume").disabled = $("stop").disabled = $("pause").disabled = true;
    try {
        const args = {id: activeId};
        if (kind === "resume" && runOptions) {
            const unavailable = Object.values(runOptions.roles).find(blocks);
            if (unavailable) throw new Error(blocks(unavailable));
            args.options = runOptions;
        }
        await api(kind, args);
        runOptions = null;
        showSettings();
        notice({stop: "已请求停止，正在等待进程退出。", pause: "已请求在工种完成后暂停。", resume: "正在从现有检查点继续。"}[kind]);
    } catch (error) {
        notice(error.message, true);
    } finally {
        changing = false;
        clearTimeout(pollTimer);
        void poll(activeId);
    }
}

$("browse").onclick = async () => {
    if (pickerBusy) return;
    const version = projectVersion, id = discussionId;
    pickerBusy = $("browse").disabled = true;
    try {
        const {path} = await api("pick-project", {path: project?.path});
        if (path && version === projectVersion && id === discussionId && path !== project?.path) {
            await selectProject(path, true);
        }
    } catch (error) {
        if (version === projectVersion) notice(error.message, true);
    } finally {
        pickerBusy = $("browse").disabled = false;
    }
};
$("manual-project").onclick = () => {
    $("folder-input").value = "";
    $("folder-error").textContent = "";
    $("project-dialog").showModal();
};
$("close-project").onclick = () => $("project-dialog").close();
$("project-form").onsubmit = async event => {
    event.preventDefault();
    try {
        await selectProject($("folder-input").value.trim(), true);
        $("project-dialog").close();
    } catch (error) {
        $("folder-error").textContent = error.message;
    }
};
$("projects").onchange = () => {
    $("remove-project").disabled = !$("projects").value;
    selectProject($("projects").value).catch(error => notice(error.message, true));
};
$("remove-project").onclick = () => {
    removePath = $("projects").value;
    if (!removePath) return;
    $("remove-path").textContent = removePath;
    $("remove-dialog").returnValue = "cancel";
    $("remove-dialog").showModal();
};
$("remove-dialog").onclose = async () => {
    if ($("remove-dialog").returnValue !== "confirm" || !removePath) return;
    const target = removePath;
    try {
        const result = await api("project-remove", {path: target});
        settings.projects = result.projects;
        if (project?.path === target && result.projects.length) {
            await selectProject(result.projects[0]);
        } else if (project?.path === target) {
            ++projectVersion;
            ++catalogVersion;
            ++streamEpoch;
            ++stageRequest;
            project = discussion = discussionId = null;
            sessionStorage.removeItem("aidw-selected-project");
            drafts = {direct: "", plan: "", update: ""};
            draftOptions = stageReference = null;
            stageLoading = false;
            showStream(null);
            resetAttachments();
            reset();
            showDiscussion();
            renderStageContext();
            $("project-path").textContent = "请选择一个现有工程";
            $("knowledge").disabled = true;
        }
        showProjects();
        startButton();
        notice("已从 AIDW 列表移除，工程和历史原件保留。");
    } catch (error) { notice(error.message, true); }
};
$("retry-settings").onclick = () => void saveSettings();
$("new").onclick = () => {
    if (!project || pending || changing) return;
    drafts.direct = "";
    remember(draftKey("direct"), undefined);
    remember(slot("direct"),undefined);
    showView("plan");
    showDocument("direct");
    $("task").focus();
};
$("copy-daily").onclick=async () => {
    const target=runOptions;
    try {
        if (!await daily()) throw new Error("日常配置正在刷新，请稍后重试。");
        if (!target || target!==runOptions || changing || !run ||
            (run.status!=="PAUSED" && !run.recoverable_checkpoint)) return;
        if (savedRevision!==settingsRevision) throw new Error("日常设置尚未保存。");
        const next=structuredClone(target);
        for (const role of roleNames) {
            const {model,effort}=options.roles[role];
            Object.assign(next.roles[role],{model,effort});
            const error=blocks(next.roles[role]);
            if (error) throw new Error(role+" · "+error);
        }
        runOptions=next;
        showSettings();
        showSaveStatus("已套用五个后台角色模型和强度。启用状态和额度不变，继续后生效。");
    } catch (error) { $("settings-status").textContent="未套用 · "+error.message; }
};
$("edit-run-settings").onclick = () => {
    if (!run || (run.status !== "PAUSED" && !run.recoverable_checkpoint)) return;
    if (runOptions) runOptions = null;
    else {
        runOptions = structuredClone(run.options);
        runOptions.roles ??= Object.fromEntries(roleNames.map(role => [role, {
            model: runOptions.model, effort: "medium", enabled: true, timeout: null}]));
        runOptions.roles.Observer ??= {...runOptions.roles.Planner,enabled:true,timeout:null};
    }
    showSettings();
    if (runOptions && !$("configuration").open) $("configuration").showModal();
    render([]);
};
$("refresh").onclick = refresh;
$("new-discussion").onclick = () => newDiscussion().catch(error => notice(error.message, true));
$("knowledge").onclick = () => {
    $("knowledge-dialog").showModal();
    $("knowledge-notes").value = "";
    $("save-knowledge").disabled = true;
    knowledge = null;
    void readKnowledge();
};
$("close-knowledge").onclick = () => { ++knowledgeRequest; $("knowledge-dialog").close(); };
$("read-knowledge").onclick = () => void readKnowledge(knowledgeRun);
$("work-knowledge").onclick = () => void readKnowledge(knowledgeRun ? null : run?.id);
$("replay-knowledge").onclick = () => void writeKnowledge({action: "replay", run: run?.id});
$("knowledge-edit").onsubmit = event => {
    event.preventDefault();
    if (knowledge && !knowledge.isolated) void writeKnowledge({text: $("knowledge-notes").value, version: knowledge.notes.version});
};
$("fact-form").onsubmit = event => {
    event.preventDefault();
    if (knowledge && !knowledge.isolated) void writeKnowledge({action: "confirm", request: crypto.randomUUID().replaceAll("-", ""),
        text: $("fact-text").value, replaces: $("fact-replaces").value});
};
$("retry-continuation").onclick = () => void askDiscussion("continuation");
$("retry-discussion-knowledge").onclick = () => void retryDiscussionKnowledge();
$("message").oninput = discussionControls;
$("choose-attachments").onclick = () => $("attachment-input").click();
$("attachment-input").onchange = event => { addAttachments(Array.from(event.target.files)); event.target.value = ""; };
$("project-attachments").onclick = () => void attachmentLibrary();
$("close-attachments").onclick = () => $("attachments-dialog").close();
$("message").onpaste = event => {
    const images = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith("image/"));
    if (images.length && !discussionBusy) { event.preventDefault(); addAttachments(images); }
};
$("discussion-form").ondragover = event => {
    if (event.dataTransfer.types.includes("Files")) {
        event.preventDefault();
        $("discussion-form").classList.toggle("dragging", !discussionBusy);
    }
};
$("discussion-form").ondragleave = () => $("discussion-form").classList.remove("dragging");
$("discussion-form").ondrop = event => {
    if (event.dataTransfer.files.length) { event.preventDefault(); addAttachments(Array.from(event.dataTransfer.files)); }
    $("discussion-form").classList.remove("dragging");
};
$("stop-discussion").onclick = async () => {
    if (!visibleStream(streamState) || !project || !discussionId) return;
    const current = streamState;
    try {
        await api("discussion-stop", {path: project.path, id: discussionId, request: current.request});
        if (streamState?.request === current.request && visibleStream(streamState)) showStream({...streamState, status: "stopping"});
    } catch (error) { notice(error.message, true); }
};
$("retry-discussion").onclick = () => { if (streamState) void askDiscussion(streamState.kind, streamState.request); };
$("copy-stream").onclick = () => { if (streamState?.text) navigator.clipboard.writeText(streamState.text).catch(error => notice(error.message, true)); };
$("discussion-form").onsubmit = event => { event.preventDefault(); if (!$("ask").disabled) void askDiscussion("message"); };
$("tab-plan").onclick = () => showDocument("plan");
$("tab-update").onclick = () => void openUpdate();
$("tab-direct").onclick = () => showDocument("direct");
$("preceding-stage").onchange = () => void prepareStage($("preceding-stage").value, {reset: true});
$("plan-attachments").onclick = () => void attachmentLibrary();
$("generate-plan").onclick = () => void askDiscussion(documentMode);
$("save-plan").onclick = async () => {
    const projectScope=projectVersion, discussionScope=discussionId, kind=documentMode, updateScope=activeId;
    const current=()=>projectScope===projectVersion && kind===documentMode &&
        (!discussionScope || discussionId===discussionScope) && (kind!=="update" || updateScope===activeId);
    try {
        await saveDocument();
        if (current()) notice("已保存文档。");
    } catch (error) {
        if (current()) notice(error.message,true);
    }
};
$("apply-update").onclick = () => void applyUpdate();
$("import-plan").onclick = () => $("plan-file").click();
$("import-stage").onclick = () => $("stage-file").click();
$("stage-file").onchange = async () => {
    const file = $("stage-file").files[0], path = project?.path;
    $("stage-file").value = "";
    if (!file || !path || documentMode !== "plan" || stageImporting) return;
    const token = {};
    stageImporting = token;
    const original = drafts.plan, selection = projectVersion;
    const same = () => project?.path === path && projectVersion === selection && discussionId === id && streamEpoch === epoch;
    let id, epoch;
    startButton();
    try {
        if (file.size > 32 * 1024 * 1024) throw new Error("阶段包上传最多 32 MiB。");
        id = discussionId || await newDiscussion({carry: true});
        epoch = streamEpoch;
        if (!id || !same()) return;
        const saved = await api("discussion?" + new URLSearchParams({path, id}));
        const buffer = await file.arrayBuffer();
        const key = [...new Uint8Array(await crypto.subtle.digest("SHA-256", buffer))]
            .map(value => value.toString(16).padStart(2, "0")).join("");
        const encoder = new TextEncoder();
        const hex = value => [...new Uint8Array(value)].map(byte => byte.toString(16).padStart(2, "0")).join("");
        const attachment = hex(await crypto.subtle.digest("SHA-256", encoder.encode(file.name + "\0" + key))).slice(0, 32);
        const base_version = hex(await crypto.subtle.digest("SHA-256", encoder.encode(saved.documents.plan || "")));
        if (!same()) return;
        const upload = await fetch("/api/attachment?" + new URLSearchParams({path, name: file.name, id: attachment}), {
            method: "POST", body: file, headers: {"X-AIDW-Session": session, "Content-Type": "application/octet-stream"}
        });
        if (!upload.ok) throw new Error((await upload.json()).error);
        if (!same()) return;
        const result = await api("stage-import", {path, id, attachment, base_version});
        if (!same()) return;
        if (drafts.plan !== original && drafts.plan !== (saved.documents.plan || "")) {
            notice("计划包已保存在本讨论。编辑框中较新的输入仍保留。");
            return;
        }
        drafts.plan = result.text;
        discussion.documents.plan = result.text;
        remember(draftKey("plan"), undefined);
        if (original !== result.text && run?.status === "COMPLETED") {
            void prepareStage(run.id, {reset: true});
        }
        $("stage-import-note").textContent = `已保存计划草稿 · ${result.source.name} / ${result.source.plan} · 检查下方执行文本后启动。`;
        if (documentMode === "plan") {

            showView("plan");
            showDocument("plan");
            if (!draftOptions && !stageLoading) void prepareStage();
        }
    } catch (error) {
        if (project?.path === path) notice(error.message, true);
    } finally {
        if (stageImporting === token) stageImporting = null;
        startButton();
    }
};
$("plan-file").onchange = async () => {
    const file = $("plan-file").files[0], path = project?.path, mode = documentMode === "update" ? "update" : "plan";
    const epoch = streamEpoch, id = discussionId, selected = activeId;
    $("plan-file").value = "";
    if (!file || file.size > 192000) { if (file) notice("Markdown 文件过长。", true); return; }
    try {
        const text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
        if (text.length > 48000) throw new Error("Markdown 文档最多 48000 字符。");
        if (path && project?.path === path && streamEpoch === epoch && discussionId === id &&
                (mode !== "update" || activeId === selected)) {
            const changed = drafts[mode] !== text;
            drafts[mode] = text;
            remember(draftKey(mode), text);
            if (changed && mode === "plan" && !stageReference?.choice && run?.status === "COMPLETED") {
                void prepareStage(run.id, {reset: true});
            }
            updateRequest = null;
            showView("plan");
            showDocument(mode);
        }
    } catch (error) {
        notice(error.message, true);
    }
};
$("task").oninput = () => {
    drafts[documentMode] = $("task").value;
    remember(draftKey(documentMode), drafts[documentMode]);
    updateRequest = null;
    Editor.render();
    startButton();
};
$("task-form").onsubmit = submit;
$("view-overview").onclick = () => showView("overview");
$("view-insights").onclick = () => showView("insights");
$("view-discussion").onclick = () => showView("discussion");
$("view-plan").onclick = () => showView("plan");
$("view-work").onclick = () => showView("work");
$("view-diagnostics").onclick = () => showView("diagnostics");
$("view-storage").onclick = () => showView("storage");
$("show-config").onclick = () => { if (options) showSettings(); $("configuration").showModal(); };
$("close-config").onclick = () => $("configuration").close();
$("config-insights").onclick = () => { $("configuration").close(); showView("insights"); };
$("history-search").oninput = () => { showHistory(); showDiscussionHistory(); };
function filterSkills() {
    const query = $("skill-filter").value.trim().toLowerCase(), status = $("skill-status-filter").value;
    for (const entry of $("skill-list").children)
        entry.hidden = !!status && entry.dataset.status !== status || !(entry.dataset.search || "").includes(query);
}
$("skill-filter").oninput = filterSkills;
$("skill-status-filter").onchange = filterSkills;
function sidebar(open) {
    document.body.classList.toggle("sidebar-collapsed", !open);
    $("sidebar-toggle").setAttribute("aria-expanded", String(open));
}
$("sidebar-toggle").onclick = () => sidebar(document.body.classList.contains("sidebar-collapsed"));
$("sidebar-close").onclick = () => { sidebar(false); $("sidebar-toggle").focus(); };
const compactWorkbench = matchMedia("(max-width:720px)");
if (compactWorkbench.matches) sidebar(false);
compactWorkbench.addEventListener("change", event => sidebar(!event.matches));
$("run-diagnostics").onclick = () => {
    $("diagnostic-scope").value = "run";
    $("diagnostic-run").dataset.selection = activeId;
    showView("diagnostics");
};
$("resume").onclick = () => void changeRun("resume");
$("network-role").onchange = $("network-scope").onchange = () => void readNetwork();
$("network-settings").ontoggle = () => { if ($("network-settings").open) void readNetwork(); };
$("network-check").onclick = () => void testNetwork();
$("network-cancel").onclick = async () => {
    if (!probeRequest) return;
    try {
        await api("network-check-stop", {request: probeRequest});
    } catch (error) {
        notice(error.message, true);
    }
};
$("stop").onclick = () => void changeRun("stop");
$("pause").onclick = () => void changeRun("pause");
$("exit").onclick = async () => {
    try {
        await api("exit", {});
        closedSession = true;
        resetPoll();
        document.querySelectorAll("button, input, textarea, select").forEach(element => element.disabled = true);
        notice("工作台已退出，可以关闭此页面。");
    } catch (error) {
        notice(error.message, true);
    }
};

(async () => {
    try {
        const activeView = sessionStorage.getItem("aidw-view");
        showView(Object.hasOwn(viewNames,activeView) ? activeView : "overview");
        runtime = await api("info");
        showRuntime();
        if (runtime.preview) {
            const badge = make("span","隔离预览 · 合成数据");
            badge.className = "badge";
            $("runtime-version").before(badge);
        }
        setInterval(paintClocks, 1000);
        settings = await api("settings");
        options = settings.options;
        const blankSelection = () => ({model: null, effort: null, enabled: true, timeout: null});
        options.roles ??= Object.fromEntries(roleNames.map(role => [role, blankSelection()]));
        options.discussion ??= blankSelection();
        showSettings();
        showProjects();
        showDiscussion();
        showDocument("direct");
        render([]);
        const savedProject = sessionStorage.getItem("aidw-selected-project");
        if (settings.projects.length) await selectProject(settings.projects.includes(savedProject) ? savedProject : settings.projects[0]);
        else await refresh();
    } catch (error) {
        notice(error.message, true);
    }
})();
