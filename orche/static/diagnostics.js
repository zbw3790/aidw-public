"use strict";

const Diagnostics = (() => {
    let epoch = 0, cursor, latest, paged = false, scopeKey = "";
    const byId = id => document.getElementById(id);

    function syncScope() {
        const select = byId("diagnostic-run"), choose = byId("diagnostic-scope");
        const old = select.dataset.selection || select.value || activeId;
        delete select.dataset.selection;
        const known = project?.runs || [];
        if (known.map(row => row.id).join(",") !== select.dataset.runs) {
            select.replaceChildren(...known.map(row => {
                const option = make("option", row.id.slice(0, 8) + " · " + (row.task || row.status || "").slice(0, 55));
                option.value = row.id;
                return option;
            }));
            select.dataset.runs = known.map(row => row.id).join(",");
        }
        if (known.some(row => row.id === old)) select.value = old;
        choose.options[1].disabled = !project;
        choose.options[2].disabled = !known.length;
        if (choose.selectedOptions[0]?.disabled) choose.value = "system";
        select.disabled = choose.value !== "run";
        if (choose.value === "system" || !project) return {};
        return {path: project.path, ...(choose.value === "run" ? {id: select.value} : {})};
    }

    async function download(name, scope) {
        const response = await fetch("/api/diagnostic-download?" + new URLSearchParams({...scope, name}),
            {headers: {"X-AIDW-Session": session}});
        if (!response.ok) throw new Error("无法读取此范围的诊断包。");
        const href = URL.createObjectURL(await response.blob());
        const anchor = make("a");
        anchor.href = href;
        anchor.download = name;
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(href), 1000);
    }

    function failure(error) {
        byId("diagnostic-error").textContent = error.message;
    }

    function eventNode(row) {
        const node = make("details"), title = make("summary");
        node.dataset.eventId = row.id;
        node.className = row.level === "WARNING" || row.level === "ERROR" ? "diagnostic-warning" : "";
        const severity = make("span",row.level || "级别未知");
        severity.className = "badge "+(["ERROR","WARNING","CRITICAL"].includes(row.level) ? "warn" : "");
        title.append(severity,make("strong",row.event),make("small",[new Date(row.at * 1000).toLocaleString(),
            row.module,row.role,row.turn && "#" + row.turn,row.run?.slice(0,8)].filter(Boolean).join(" · ")));
        const body = make("pre", JSON.stringify(row, null, 2));
        const copy = make("button", "复制事件");
        copy.type = "button";
        copy.onclick = () => navigator.clipboard.writeText(body.textContent).catch(failure);
        node.append(title, body, copy);
        return node;
    }

    function render(result, scope, append) {
        latest = result;
        const info = result.runtime, state = result.state;
        byId("diagnostic-health").replaceChildren(...[
            ["工作台版本",info.version,"PID "+info.pid],
            ["在途调用",String(result.active_workers),"实际执行状态"],
            ["恢复",result.fault ? "待核对" : "暂无故障",state ? state.stage+" · #"+state.turns : "系统范围"]
        ].map(([label,value,context]) => {
            const card=make("article");
            card.className="metric-tile";
            card.append(make("span",label),make("strong",value),make("small",context));
            return card;
        }));
        byId("diagnostic-summary").textContent = [info.version, "PID " + info.pid, info.source,
            "在途调用 " + result.active_workers, state && (state.status + " · " + state.stage + " · #" + state.turns),
            result.health?.potential_gap && "日志曾写入失败，可能存在缺失",
            result.damaged && "已跳过 " + result.damaged + " 条不完整记录"].filter(Boolean).join(" · ");
        const fault = result.fault;
        const faults = result.recovery?.faults || [];
        byId("diagnostic-fault").textContent = fault ? [fault.category, fault.role, "#" + fault.turn,
            result.recovery?.faults?.find(item => item.id === fault.id)?.verified_now ? "同角色已复验" :
                fault.probe?.reason === "target_unconfirmed" ? "原依赖端点无法确认" : "尚未证实恢复",
            fault.probe?.general_network_verified && !fault.probe?.dependency_endpoint_verified &&
                fault.endpoint_required ? "已确认通用 HTTPS 可达，原依赖端点仍未验证" : ""].filter(Boolean).join(" · ")
            : faults.length ? "查看此 Run 的故障记录。" : "此范围暂无已登记故障。";
        if (result.git) byId("diagnostic-fault").textContent +=
            " · 历史 Git #" + result.git.turn + " " + result.git.instruction;
        if (result.correction) byId("diagnostic-fault").textContent +=
            " · Planner 提案需纠正 · " + result.correction.errors.at(-1).hint;
        if (result.correction_turns) byId("diagnostic-summary").textContent += " · 已结算技术纠正 " + result.correction_turns;
        byId("diagnostic-record").hidden = !(faults.length || result.git || result.correction);
        byId("diagnostic-record").querySelector("pre").textContent = JSON.stringify({faults, git:result.git, correction:result.correction}, null, 2);
        byId("diagnostic-report").hidden = !fault || state?.status !== "PAUSED";
        const buttons = result.bundles.map((name, index) => {
            const button = make("button", index === 0 ? "下载最近诊断包" : "下载 " + name.slice(-20, -4));
            button.type = "button";
            button.onclick = () => download(name, scope).catch(failure);
            return button;
        });
        byId("diagnostic-bundles").replaceChildren(...buttons);
        const list = byId("diagnostic-events");
        const existing = new Map([...list.children].map(node => [node.dataset.eventId, node]));
        const next = result.events.filter(row => !append || !existing.has(row.id)).map(row => existing.get(row.id) || eventNode(row));
        if (append) list.append(...next);
        else if (next.length) list.replaceChildren(...next);
        else list.replaceChildren(make("p", "此范围没有符合条件的事件。"));
        byId("diagnostic-more").hidden = !cursor;
    }

    async function refresh({older = false, periodic = false} = {}) {
        if (view !== "diagnostics") return;
        const scope = syncScope(), key = JSON.stringify(scope);
        if (scopeKey !== key) {
            scopeKey = key;
            paged = false;
            byId("diagnostic-report").querySelector("textarea").value = "";
        }
        if (periodic && paged) return;
        const request = ++epoch, query = new URLSearchParams(scope);
        for (const [key, value] of new FormData(byId("diagnostic-filters"))) {
            if (value) query.set(key, value);
        }
        if (older && cursor) query.set("cursor", cursor);
        try {
            const result = await api("diagnostics?" + query);
            if (request !== epoch || view !== "diagnostics") return;
            paged = older;
            cursor = result.cursor;
            byId("diagnostic-error").textContent = "";
            render(result, scope, older);
        } catch (error) {
            if (request === epoch) failure(error);
        }
    }

    byId("diagnostic-filters").onsubmit = event => { event.preventDefault(); void refresh(); };
    byId("diagnostic-scope").onchange = byId("diagnostic-run").onchange = () => void refresh();
    byId("diagnostic-more").onclick = () => void refresh({older: true});
    byId("diagnostic-export").onclick = async () => {
        const scope = syncScope(), button = byId("diagnostic-export");
        button.disabled = true;
        try {
            const {name} = await api("diagnostic-bundle", scope);
            await download(name, scope);
            void refresh();
        } catch (error) { failure(error); }
        finally { button.disabled = false; }
    };
    byId("diagnostic-report").onsubmit = async event => {
        event.preventDefault();
        const scope = syncScope(), input = event.currentTarget.querySelector("textarea");
        if (!latest?.fault || latest.state?.id !== scope.id) return;
        try {
            await api("recovery-evidence", {...scope, fault: latest.fault.id, role: latest.fault.role, report: input.value});
            input.value = "";
            void refresh();
        } catch (error) { failure(error); }
    };
    setInterval(() => void refresh({periodic: true}), 5000);
    return {open: () => void refresh(), selectedRun: () => syncScope().id};
})();
