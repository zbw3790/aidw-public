const Storage = (() => {
    const byId = (id) => document.getElementById(id);
    const mib = (bytes) => bytes == null ? "未知" : (bytes / 1048576).toFixed(1) + " MiB";
    const categories = {workspace:"工程副本", temp:"临时区", test:"独立测试", cache:"依赖缓存", base:"只读基础环境"};
    const labels = {PINNED:"固定", IN_USE:"使用中", PREPARING:"准备中", HELD:"保留",
        AVAILABLE:"可复用", RELEASED:"已释放", RELEASING:"释放中", DEFERRED:"等待有限重试"};
    const guards = {io:"文件暂不可访问", io_exhausted:"重试次数已用完", ownership:"身份或证据未通过核验",
        test_failure:"失败待复验", exit_unknown:"进程终态未确认", recovery_reference:"恢复仍引用",
        declared_reference:"现场仍被引用", manual_workspace:"工种自备环境", historical_unknown:"历史终态未知",
        preparation_interrupted:"准备中断", unresolved:"裁定待确认"};
    let status, timer, last, saving = false;
    const message = (text) => { byId("storage-status").textContent = text; };

    function renderResources() {
        const container = byId("storage-resources");
        const filter = byId("storage-filter").value.trim().toLowerCase();
        const kind = byId("storage-kind").value, lifecycle = byId("storage-state").value;
        const resources = status.resources.filter((row) => (!kind || row.kind === kind) &&
            (!lifecycle || (lifecycle === "PINNED" ? row.retained : row.state === lifecycle)) &&
            [row.project, row.run, row.kind, categories[row.kind]].join(" ").toLowerCase().includes(filter));
        const live = resources.filter((row) => row.state !== "RELEASED");
        const totals = live.map((row) => status.scan.measurements?.[row.id]).filter(Boolean);
        const allocated = totals.reduce((sum, row) => sum + (row.allocated_lower_bound ?? 0), 0);
        const compared = totals.filter((row) => typeof row.growth === "number");
        const growth = compared.reduce((sum, row) => sum + row.growth, 0);
        byId("storage-total").textContent = [
            resources.length + " 项匹配 · " + totals.length + "/" + live.length + " 项有读数",
            totals.length ? "当前分配量下界 " + mib(allocated) : "",
            compared.length ? compared.length + " 项同资源相对上次变化 " + mib(growth) : "",
        ].filter(Boolean).join(" · ");
        const signature = JSON.stringify([resources,totals,filter,kind,lifecycle]);
        if (last === signature) return;
        last = signature;
        const focused = document.activeElement?.dataset.resource;
        container.replaceChildren();
        for (const row of resources.slice().reverse()) {
            const card = document.createElement("article");
            const heading = document.createElement("strong");
            heading.textContent = [categories[row.kind], labels[row.state], row.id.slice(0, 8)].join(" · ");
            const details = document.createElement("p");
            const size = status.scan.measurements?.[row.id];
            details.textContent = [
                row.project, row.run + (row.turn ? " · 回合 " + row.turn : ""),
                size ? "逻辑 " + mib(size.logical) + " · 分配下界 " + mib(size.allocated_lower_bound) +
                    (size.complete ? "" : "（盘点不完整）") + " · " + new Date(size.at*1000).toLocaleString() : "尚无资源盘点",
                row.volume_free_delta == null ? "" : "释放前后该卷可用量变化 " + mib(row.volume_free_delta),
                "复用 " + row.reuse + " · 释放 " + row.release, row.note,
                row.retained ? "已固定保留" : "",
                guards[row.guard],
                row.retry_at ? "复查时间 " + new Date(row.retry_at * 1000).toLocaleString() : "",
                row.evidence ? "本机证据 " + row.evidence.source : "",
            ].filter(Boolean).join("\n");
            const keep = document.createElement("button");
            keep.type = "button";
            keep.textContent = row.retained ? "取消固定保留" : "固定保留";
            keep.disabled = Boolean(row.slot_status) || ["RELEASED", "RELEASING"].includes(row.state);
            if (row.slot_status) keep.textContent = "交接保护中";
            keep.dataset.resource = row.id;
            keep.onclick = () => act(async () => {
                keep.disabled = true;
                try {
                await api("storage-retain", {id:row.id, retain:!row.retained});
                await refresh();
                } finally { if (keep.isConnected) keep.disabled = false; }
            });
            card.className = "knowledge-document";
            details.style.whiteSpace = "pre-wrap";
            card.append(heading, details, keep);
            container.append(card);
        }
        if (focused) [...container.querySelectorAll("button")].find(node => node.dataset.resource === focused)?.focus({preventScroll:true});
        if (!resources.length) container.textContent = "当前没有匹配的登记资源。";
    }

    async function refresh({settings = false} = {}) {
        status = await api("storage");
        if (settings) {
            byId("storage-root").value = status.settings.root;
            byId("storage-minimum").value = status.settings.minimum_mib;
            byId("storage-cache-slots").value = status.settings.cache_slots;
            byId("storage-auto").checked = status.settings.auto_reclaim;
        }
        const volumes = byId("storage-volumes");
        volumes.className = "volume-cards";
        volumes.replaceChildren(...Object.entries(status.volumes).map(([volume,data]) => {
            const box=make("article"), track=make("div"), fill=make("span");
            box.className="volume-card"; track.className="volume-track"; fill.className="bar-fill";
            fill.style.width=(data.total && data.free != null ? 100*(data.total-data.free)/data.total : 0)+"%";
            track.setAttribute("aria-hidden","true");
            track.append(fill);
            box.append(make("strong",volume),track,make("p","可用 "+mib(data.free)+" · 总量 "+mib(data.total)),
                make("small","已用 "+mib(data.total != null && data.free != null ? data.total-data.free : null)));
            return box;
        }));
        const scan = status.scan;
        byId("storage-cancel").disabled = scan.status !== "running";
        const descriptions = {idle:"尚未盘点", running:"盘点中", finished:"盘点完成", cancelled:"盘点已停止", error:"盘点失败"};
        message([status.legacy, descriptions[scan.status], scan.at ? new Date(scan.at * 1000).toLocaleString() : "",
            scan.sampled == null ? "" : "范围 " + scan.sampled + "/" + scan.total].filter(Boolean).join(" · "));
        renderResources();
        clearTimeout(timer);
        const maintenance = status.resources.some(row => ["DEFERRED", "RELEASING"].includes(row.state));
        if (!byId("storage").hidden && (scan.status === "running" || maintenance))
            timer = setTimeout(() => act(refresh), scan.status === "running" ? 1000 : 3000);
    }

    async function act(callback) {
        try { await callback(); } catch (error) { message(error.message); }
    }

    byId("storage-form").onsubmit = (event) => {
        event.preventDefault();
        if (saving) return;
        saving = true;
        void act(async () => {
            try {
            await api("storage-settings", {root:byId("storage-root").value.trim(),
                minimum_mib:Number(byId("storage-minimum").value), auto_reclaim:byId("storage-auto").checked,
                cache_slots:Number(byId("storage-cache-slots").value)});
            await refresh({settings:true});
            } finally { saving=false; }
        });
    };
    byId("pick-storage").onclick = () => act(async () => {
        const selected = await api("pick-storage", {path:byId("storage-root").value.trim()});
        if (selected.path) byId("storage-root").value = selected.path;
    });
    byId("storage-refresh").onclick = () => act(async () => { await api("storage-scan", {}); await refresh(); });
    byId("storage-cancel").onclick = () => act(async () => { await api("storage-scan", {cancel:true}); await refresh(); });
    byId("storage-filter").oninput = () => { if (status) renderResources(); };
    byId("storage-kind").onchange = byId("storage-state").onchange = byId("storage-filter").oninput;
    return {open: () => act(() => refresh({settings:true}))};
})();
