"use strict";

const Insights = (() => {
    const id = key => document.getElementById(key);
    const element = (tag, content, css) => {
        const node = document.createElement(tag);
        if (content !== undefined) node.textContent = content;
        if (css) node.className = css;
        return node;
    };
    const units = new Intl.NumberFormat("zh-CN");
    const compact = new Intl.NumberFormat("en", {notation:"compact",maximumFractionDigits:1});
    const names = {input_tokens:"总输入",cached_input_tokens:"缓存输入",uncached_input_tokens:"非缓存输入",
        output_tokens:"输出",prompt_bytes:"输入字节",seconds:"调用耗时"};
    const tones = {RUNNING:["进行中","good"],PAUSED:["已暂停","warn"],COMPLETED:["内部完成","good"],
        FAILED:["失败","warn"],CANCELLED:["已取消","warn"]};
    const namesByChannel = {discussion:"Discussion",backend:"后台 Agent"};
    const which = {message:"主消息",plan:"计划生成",update:"计划更新",continuation:"接续摘要"};
    const roles = {Planner:"var(--planner)",Developer:"var(--developer)",Reviewer:"var(--reviewer)",
        Tester:"var(--tester)",Discussion:"var(--discussion)"};
    const valueOf = value => typeof value === "string" && /^\d+$/.test(value) ? BigInt(value) : value;
    const exact = value => value == null ? "未知" : units.format(valueOf(value));
    const shortened = value => value == null ? "未知" : compact.format(valueOf(value));
    const elapsed = value => value == null ? "未知" : Timeline.timeLabel(Math.floor(value));
    const at = value => Number.isFinite(value) && value > 0 ? new Date(value * 1000).toLocaleString("zh-CN") : "时间未知";
    const known = (stat, key) => (stat.coverage[key] || 0) + "/" + stat.calls + " 次有观测";
    const pct = (part, whole) => {
        if (part == null || whole == null || whole === "0" || whole === 0) return null;
        if (typeof whole === "bigint") return Number(10000n * BigInt(part) / whole) / 100;
        return Math.max(0,Math.min(100,Number(part) / Number(whole) * 100));
    };
    let sequence = 0, detailSequence = 0, projectKey, overview, usage, overviewOffset = 0;
    let usageOffset = 0, projectOffset = 0, stagesOffset = 0, sortKey = null, sortReverse = true, tick;

    function button(label, action, primary = false) {
        const node = element("button",label,primary ? "primary" : "");
        node.type = "button";
        node.onclick = action;
        return node;
    }

    function tile(label, value, context, {exactValue, accent = false} = {}) {
        const node = element("article",undefined,"metric-tile"+(accent ? " canonical" : ""));
        const strong = element("strong",value);
        if (exactValue) strong.title = exactValue;
        node.append(element("span",label),strong,element("small",context));
        return node;
    }

    function pager(out, page, action, unit) {
        if (!page || page.total <= page.size) { out.replaceChildren(); return; }
        const back = button("上一页",() => action(Math.max(0,page.offset-page.size)));
        const next = button("下一页",() => action(page.offset+page.size));
        back.disabled = page.offset === 0;
        next.disabled = page.offset+page.size >= page.total;
        out.replaceChildren(back,element("span",[(page.offset+1),Math.min(page.offset+page.size,page.total)].join("–")+" / "+page.total+" "+unit),next);
    }

    function barChart(out, rows) {
        out.replaceChildren();
        out.classList.add("comparisons");
        const maxima = rows.map(row => valueOf(row.value));
        let max = null;
        for (const n of maxima) if (n != null && (max === null || n > max)) max = n;
        for (const [index,row] of rows.entries()) {
            const block = element("div",undefined,"bar-line");
            const caption = element("span",row.label,"bar-label");
            caption.title = row.label;
            const track = element("span",undefined,"bar-track");
            track.setAttribute("aria-hidden","true");
            const width = pct(maxima[index],max);
            for (const part of row.parts || [{value:row.value,role:row.role}]) {
                const fill = element("span",undefined,"bar-fill");
                if (part.role) fill.dataset.role = part.role;
                fill.style.width = String(width == null ? 0 : pct(valueOf(part.value),max) || 0)+"%";
                track.append(fill);
            }
            const number = element("span",row.display ?? shortened(row.value),"bar-value");
            number.title = row.exact ?? exact(row.value);
            if (row.coverage) number.title += " · "+row.coverage;
            block.append(caption,track,number);
            out.append(block);
        }
        if (!rows.length) out.append(element("p","当前筛选范围没有可比较的观测。","note"));
    }

    function renderOverview(result) {
        const active = result.active[0];
        const heading = element("div",undefined,"hero-project");
        const symbol = element("img");
        symbol.src = "/aidw-symbol.svg"; symbol.alt = ""; symbol.width = symbol.height = 44;
        const name = element("div");
        name.append(element("h2",result.name),element("p",active?.goal ||
            "查看工程的实际阶段、累计开发时间和已登记成果。"));
        heading.append(symbol,name);
        id("overview-hero").dataset.empty = "false";
        id("overview-hero").replaceChildren(heading);
        if (active) {
            const open = button("打开当前工作台",() => goRun(active.id),true);
            open.className += " hero-action";
            id("overview-hero").append(open);
        }
        const actual = result.active_time;
        const totals = result.usage;
        id("overview-summary").replaceChildren(
            tile("累计开发时间",(actual.partial && actual.seconds != null ? "≥ " : "") + elapsed(actual.seconds),
                 actual.known + "/" + result.total_runs + " 条 Run 有记录",{accent:true}),
            tile("已完成 Run",exact(result.complete),"全部可读 Run "+result.total_runs),
            tile("运行中",exact(result.active_count),active?.current_step ? "当前步骤 "+active.current_step : "实际账本状态"),
            tile("后台回合",exact(result.turns),"业务返修 "+exact(result.repairs)),
            tile("后台输入 Token",shortened(totals.totals.input_tokens),known(totals,"input_tokens"),
                 {exactValue:exact(totals.totals.input_tokens)}));
        id("overview-status").textContent = [
            "更新 "+at(result.at),
            "阶段按可确认的 Run 身份展示",
            result.unreadable_ledgers ? result.unreadable_ledgers+" 条账本无法归属或读取" : "",
        ].filter(Boolean).join(" · ");
        const route = id("overview-stages"), savedFocus = document.activeElement?.dataset.run;
        const items = result.rows.map(row => {
            const item = element("div",undefined,"stage-item");
            item.dataset.status = row.status;
            const point = element("span",undefined,"stage-point");
            point.setAttribute("aria-hidden","true");
            const entry = button("",() => void drill(row));
            entry.className = "stage-row";
            entry.dataset.run = row.id;
            const [label,tone] = tones[row.status] || [row.status,""];
            entry.append(element("span",label,"badge "+tone),element("strong",row.title || "未命名 Run"),
                element("small",at(row.created_at)+" · "+row.id.slice(0,8)+" · "+
                (row.steps ? row.passed_steps+"/"+row.steps+" 步通过" : "历史未记录结构化步骤")+
                (row.delivery === "ready" ? " · 有阶段交付" : "")));
            item.append(point,entry);
            return item;
        });
        route.replaceChildren(...items);
        if (savedFocus) [...route.querySelectorAll("[data-run]")].find(el => el.dataset.run === savedFocus)?.focus({preventScroll:true});
        if (!items.length) route.append(element("p","没有符合当前条件的运行记录。","note"));
        pager(id("overview-pages"),result.page,value => { overviewOffset=value; void open("overview"); },"条记录");
        drawOverview();
        const storage = result.storage;
        id("overview-storage").replaceChildren(element("h3","受管存储"),
            element("p",storage ? "采样分配下界 "+bytes(storage.allocated_lower_bound)+" · 样本 "+storage.samples+
                "/"+storage.live+" · 完整 "+storage.complete_samples+" · 复用 "+storage.reuse+" · 释放 "+storage.released :
                "此工程暂无可用的受管资源记录。","note"),
            element("p","扫描 "+at(result.scan.at)+"。历史峰值和结束残留未记录。共享缓存只在工程合计出现。","note"),
            button("打开存储管理",() => showView("storage")));
    }

    function bytes(value) {
        return value == null ? "未知" : (Number(value)/1048576).toLocaleString("zh-CN",{maximumFractionDigits:2})+" MiB";
    }

    function drawOverview() {
        if (!overview) return;
        const metric = id("overview-metric").value;
        const rows = overview.rows.map(row => {
            if (metric === "active") return {label:row.title,value:row.active_time.seconds,
                display:(row.active_time.partial && row.active_time.seconds != null ? "≥ " : "")+elapsed(row.active_time.seconds)};
            if (metric === "roles") {
                const parts = Object.entries(row.role_times).filter(([,value]) => value != null)
                    .map(([role,value]) => ({role,value}));
                const value = parts.length ? parts.reduce((a,b) => a+b.value,0) : null;
                return {label:row.title,value,parts,display:elapsed(value),
                        exact:parts.map(part => part.role+" "+elapsed(part.value)).join(" · ") || "没有调用时长"};
            }
            const value = row.usage.totals[metric] ?? row[metric];
            return {label:row.title,value,coverage:metric.endsWith("tokens") ? known(row.usage,metric) : ""};
        });
        const out = id("overview-bars");
        barChart(out,rows.slice(0,12));
        if (metric === "roles") out.append(legend(Object.entries(roles)) ,element("p","按调用用时累加，单位为时长。","note"));
        if (rows.length > 12) out.append(element("p","图中展示本页最近 12 条。阶段履历可查看本页全部记录。","note"));
    }

    function goRun(ident) {
        if (id("stage-detail").open) id("stage-detail").close();
        showView("work");
        openRun(ident);
    }

    async function drill(row) {
        const ticket = ++detailSequence, path = project?.path, modal = id("stage-detail"), target = id("stage-detail-body");
        id("stage-detail-title").textContent = row.title || "阶段详情";
        target.replaceChildren(element("p","读取实际回执…","note"));
        if (!modal.open) modal.showModal();
        try {
            const data = await api("run?"+new URLSearchParams({id:row.id}));
            if (ticket !== detailSequence || path !== project?.path || !modal.open || data.run?.project !== path) return;
            const state = data.run;
            target.replaceChildren(element("p","Run "+row.id,"note"),
                element("p",at(row.created_at)+" · "+(tones[row.status]?.[0] || row.status)+" · "+elapsed(row.active_time.seconds)),
                button("查看原 Run 与工种证据",() => goRun(row.id),true),
                element("h3","范围与裁定"),element("p",row.goal || "目标未记录。"),
                element("p","外部验收未记录 · 业务版本未记录 · Planner "+(row.verdict || "未记录"),"note"),
                element("p",row.outcome || "未记录最终成果摘要。"),
                element("p",row.preceding ? "前序 Run "+row.preceding : "前序关系未记录。","note"),
                element("p",row.sources.length ? "计划源 "+row.sources.join("、") : "无结构化计划包记录。","note"));
            if (row.preceding) target.append(button("查看前序 Run",() => goRun(row.preceding)));
            const details = element("details");
            const doc = element("div",undefined,"markdown");
            details.append(element("summary",state.plan_document || "原任务与计划"),doc);
            let rendered = false;
            details.ontoggle = () => { if (details.open && !rendered) { rendered=true; renderMarkdown(doc,state.task); } };
            target.append(details);
            const tests = state.history.filter(record => ["test","review"].includes(record.stage) && record.result);
            if (tests.length) target.append(element("h3","独立验证"),...tests.slice(-8)
                .map(record => element("p","#"+record.turn+" · "+(Timeline.verdict[record.result.verdict] ||
                    record.result.verdict || "未记录")+" · "+(record.result.summary || ""),"note")));
            if (data.stage_delivery?.status === "ready") target.append(button("阶段交付下载入口",() => goRun(row.id)));
            target.append(element("p","回合 "+row.turns+" · 返修 "+row.repairs+" · 计划修订 "+(row.revision ?? "未知"),"note"),
                element("p","输入 "+exact(row.usage.totals.input_tokens)+" Token · "+known(row.usage,"input_tokens"),"note"),
                element("p",row.storage ? "本阶段受管采样下界 "+bytes(row.storage.allocated_lower_bound) :
                    "本阶段无可归属的存储读数。","note"));
        } catch(error) {
            if (ticket === detailSequence && modal.open) target.replaceChildren(element("p",error.message,"note warn"));
        }
    }

    function legend(entries) {
        const box = element("div",undefined,"chart-legend");
        for (const [label,color] of entries) {
            const entry = element("span",label);
            entry.style.setProperty("--swatch",color);
            box.append(entry);
        }
        return box;
    }

    function options(select, entries) {
        const before = select.value;
        if (before && !entries.some(entry => entry.id === before)) entries.push({id:before,label:before});
        const signature = JSON.stringify(entries);
        if (select.dataset.signature === signature) return;
        select.dataset.signature = signature;
        select.replaceChildren(new Option("全部",""),...entries.map(row => new Option(row.label,row.id)));
        select.value = before;
    }

    function summary(data) {
        const total = data.total;
        const find = (key,label) => tile(label,shortened(total.totals[key]),known(total,key),{exactValue:exact(total.totals[key])});
        id("insights-summary").replaceChildren(tile("已观察调用",exact(total.calls),
             "未确认 "+total.unconfirmed+" · 未派发 "+total.not_dispatched,{accent:true}),
            find("input_tokens","总输入 Token"),find("uncached_input_tokens","非缓存输入 Token"),
            find("output_tokens","输出 Token"),find("prompt_bytes","输入字节"),
            tile("累计调用耗时",elapsed(total.totals.seconds),known(total,"seconds")));
        const paired = total.paired;
        const percentage = pct(BigInt(paired.cached),BigInt(paired.input));
        const ring = element("div",undefined,"ring-meter");
        ring.style.setProperty("--percent",String(percentage || 0));
        const middle = element("div");
        middle.append(element("strong",percentage != null ? percentage.toFixed(2)+"%" : "未知"),element("span","缓存占比"));
        ring.append(middle);
        const text = "配对有效观测 "+paired.calls+"/"+total.calls+" 次";
        id("insights-cache").replaceChildren(ring,legend([["缓存输入","var(--accent)"],["非缓存输入","var(--ring-track)"]]),
            element("p",text+(percentage == null ? " · 分母未知或为零" :
                " · 缓存 "+exact(paired.cached)+" / 总输入 "+exact(paired.input)+" Token"),"note"),
            element("p","全部已观察缓存输入 "+exact(total.totals.cached_input_tokens)+" Token · "+known(total,"cached_input_tokens"),"note"),
            ...Object.entries(data.channels).map(([channel,stat]) => element("p",
                namesByChannel[channel]+" · "+stat.calls+" 次 · 输入 "+exact(stat.totals.input_tokens)+" Token","note")));
    }

    function renderUsage(data) {
        const form = id("insights-filter");
        options(form.elements.role,data.role_options.map(value => ({id:value,label:which[value] || value})));
        options(form.elements.model,data.model_options.map(value => ({id:value,label:value})));
        options(form.elements.stage,data.stage_options.map(value => ({id:value.id,label:value.title+" · "+value.id.slice(0,8)})));
        id("insights-status").textContent = ["更新 "+at(data.at),"输入已含缓存，明细列标注实测覆盖",
            data.unavailable_projects ? "当前页有 "+data.unavailable_projects+" 个工程不可读" : "",
            data.unreadable ? data.unreadable+" 条记录未核验" : ""].filter(Boolean).join(" · ");
        summary(data);
        const pages = id("insights-pages");
        pages.replaceChildren();
        if (data.scope === "all") {
            const nav = element("div",undefined,"pagination");
            pager(nav,data.projects,value => { projectOffset=value; usageOffset=0; stagesOffset=0; void open("insights"); },"个登记工程");
            pages.append(element("span","汇总范围为当前工程分页中的已登记项目。"),nav);
        }
        if (data.stage_page.total > data.stage_page.size) {
            const nav = element("div",undefined,"pagination");
            pager(nav,data.stage_page,value => { stagesOffset=value; void open("insights"); },"个可筛选阶段");
            pages.append(nav);
        }
        drawUsage();
        pager(id("insights-detail-pages"),data.page,value => { usageOffset=value; void open("insights"); },"项明细");
    }

    function drawUsage() {
        if (!usage) return;
        const metric = id("insights-metric").value;
        const agentRows = usage.roles || [];
        barChart(id("insights-roles"),agentRows.map(row => ({label:which[row.role] || row.role,
            role:which[row.role] ? "Discussion" : row.role,value:row.stats.totals[metric],coverage:known(row.stats,metric)})));
        id("insights-roles").append(element("p","当前指标 "+names[metric]+" Token","note"));
        barChart(id("insights-stage-bars"),usage.stages.slice(0,6).map(row => ({
            label:row.title,value:row.stats.totals[metric],coverage:known(row.stats,metric)})));
        const dated = usage.days.filter(row => row.stats.totals[metric] != null);
        const trend = id("insights-trend");
        trend.replaceChildren(element("h3","累计 "+names[metric]));
        if (dated.length < 2) trend.append(element("p","有效时间点不足，无法显示趋势。","note"));
        else {
            let total = 0n;
            const chart = element("div");
            barChart(chart,dated.map(row => ({label:row.day,value:(total+=BigInt(row.stats.totals[metric])).toString()})));
            trend.append(chart,element("p","UTC 日期，近 30 个有记录日的已观察合计。","note"));
        }
        renderTable();
    }

    function renderTable() {
        const wrapper = element("div",undefined,"table-scroller");
        wrapper.tabIndex = 0;
        wrapper.setAttribute("aria-label","用量明细横向滚动区");
        const table = element("table",undefined,"data-table"), head = table.createTHead().insertRow();
        const keys = ["role","model","channel","calls",...Object.keys(names)];
        const labels = {role:"角色 / 类型",model:"模型",channel:"渠道",calls:"已观察调用", ...names,
            input_tokens:"总输入 Token",cached_input_tokens:"缓存 Token",uncached_input_tokens:"非缓存 Token",
            output_tokens:"输出 Token"};
        for (const key of keys) {
            const cell = element("th");
            cell.scope = "col";
            if (sortKey === key) cell.setAttribute("aria-sort",sortReverse ? "descending" : "ascending");
            cell.append(button(labels[key],() => { sortReverse=sortKey === key ? !sortReverse : true; sortKey=key; renderTable(); }));
            head.append(cell);
        }
        const body = table.createTBody();
        const entries = usage.rows.slice();
        const value = (row,key) => row[key] ?? row.stats.totals[key] ?? row.stats.calls;
        if (sortKey) entries.sort((a,b) => {
            const left = valueOf(value(a,sortKey)), right = valueOf(value(b,sortKey));
            const order = left === right ? 0 : left > right ? 1 : -1;
            return sortReverse ? -order : order;
        });
        for (const row of entries) {
            const tr = body.insertRow();
            for (const key of keys) {
                const cell = tr.insertCell();
                if (key in names) {
                    const total = row.stats.totals[key];
                    cell.append(element("span",key === "seconds" ? elapsed(total) : exact(total)), element("small",known(row.stats,key)));
                } else cell.textContent = which[row[key]] || namesByChannel[row[key]] || row[key] || row.stats.calls;
            }
        }
        wrapper.append(table);
        id("insights-table").replaceChildren(entries.length ? wrapper : element("p","暂无匹配的实际用量记录。","note"));
    }

    function empty(whichView) {
        const overviewPage = whichView === "overview";
        if (overviewPage) {
            const logo = element("img",undefined,"brand-lockup");
            logo.src = "/aidw-lockup.svg"; logo.alt = "AIDW Orchestrator";
            logo.width = 176; logo.height = 48;
            const hero = id("overview-hero");
            hero.dataset.empty = "true";
            hero.replaceChildren(logo,element("h2","接入工程"),
                element("p","选择本地工程目录，开始讨论或读取已有开发记录。"),
                button("选择工程目录",()=>id("browse").click(),true));
        } else id("insights-status").replaceChildren(element("span","接入工程后即可读取项目记录。"));
        for (const key of (overviewPage ? ["overview-summary","overview-stages","overview-pages","overview-bars","overview-storage"]
            : ["insights-summary","insights-pages","insights-table","insights-detail-pages","insights-roles","insights-cache","insights-stage-bars","insights-trend"]))
            id(key).replaceChildren();
    }

    async function open(whichView) {
        const ticket = ++sequence, path = project?.path, version = projectVersion;
        clearTimeout(tick);
        const overviewPage = whichView === "overview";
        const form = id(overviewPage ? "overview-filter" : "insights-filter");
        if (projectKey !== path) {
            projectKey = path;
            overview = usage = null;
            overviewOffset = usageOffset = projectOffset = stagesOffset = 0;
            id("overview-filter").reset();
            for (const name of ["role","model","stage"]) id("insights-filter").elements[name].value = "";
            empty(whichView);
        }
        if (!path && (overviewPage || form.elements.scope.value !== "all")) { empty(whichView); return; }
        const query = new URLSearchParams(new FormData(form));
        if (path) query.set("path",path);
        query.set("offset",overviewPage ? overviewOffset : usageOffset);
        if (!overviewPage) {
            query.set("project_offset",projectOffset);
            query.set("stage_offset",stagesOffset);
            if (activeId) query.set("run",activeId);
        }
        const message = id(overviewPage ? "overview-status" : "insights-status");
        if (!(overviewPage ? overview : usage)) message.textContent = "正在读取实际记录…";
        try {
            const data = await api((overviewPage ? "overview?" : "insights?")+query);
            if (ticket !== sequence || view !== whichView || version !== projectVersion) return;
            if (overviewPage) {
                overview = data;
                renderOverview(data);
                if (data.active_count) tick = setTimeout(() => { if (view === whichView) void open(whichView); },13000);
            } else { usage = data; renderUsage(data); }
        } catch (error) {
            if (ticket === sequence && view === whichView && version === projectVersion) message.textContent = error.message;
        }
    }

    document.addEventListener("DOMContentLoaded",() => {
        id("overview-filter").onsubmit = event => { event.preventDefault(); overviewOffset=0; void open("overview"); };
        id("overview-refresh").onclick = () => void open("overview");
        id("overview-metric").onchange = drawOverview;
        id("insights-filter").onsubmit = event => { event.preventDefault(); usageOffset=0; void open("insights"); };
        id("insights-filter").onchange = event => {
            usageOffset=0;
            if (event.target.name === "scope") {
                projectOffset=stagesOffset=0;
                for (const name of ["role","model","stage"]) id("insights-filter").elements[name].value = "";
            }
            void open("insights");
        };
        id("insights-metric").onchange = drawUsage;
        id("close-stage-detail").onclick = () => id("stage-detail").close();
    });
    return {open};
})();
