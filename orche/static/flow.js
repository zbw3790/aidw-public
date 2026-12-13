"use strict";

const Flow = (() => {
    const roles = ["Planner","Developer","Reviewer","Tester"];
    const actions = {develop:["develop","dispatch","派发开发"],repair:["develop","repair","业务返修"],
        review:["review","review","派发审查"],test:["test","test","派发测试"]};
    const eventKinds = new Set(["recovered","plan_update"]);
    const svgNS = "http://www.w3.org/2000/svg";
    const groups = new Map(), cards = new Map();
    const foldsByRun=new Map();
    let state, folds, mode = "steps", limit = 44, viewRoot, groupsRoot, footer, totalLabel, older;
    let linkIndex = new Map(), focusedLink, sequence = 0, visibleLinks = [];
    let frame = 0;
    const visibleGraphs = new Set(), dirtyGraphs = new Set(), layouts = new WeakMap();

    function rows(value) {
        const counts = new Map();
        const pending = Timeline.running(value) && value.pending;
        return [...(value.history || []),...(pending ? [{...pending,outcome:"active"}] : [])].map(record => {
            const event = eventKinds.has(record.outcome);
            const target = record.decision_applied ? record.result?.step : null;
            const step = record.step_id || (record.decision_applied ? record.result?.accept_step || target : null);
            const identity = JSON.stringify([value.id,record.turn,record.stage,event ? record.outcome : "turn",record.source_turn]);
            const occurrence = counts.get(identity) || 0;
            counts.set(identity,occurrence+1);
            return {key:identity+":"+occurrence, record, role:Timeline.roles[record.stage]?.[0],
                event,step,target,active:record.outcome==="active"};
        });
    }

    function links(values) {
        const result = [];
        for (let i=1;i<values.length;i++) {
            const from = values[i-1], to = values[i];
            const a = from.record, b = to.record;
            if (from.event || to.event || b.turn !== a.turn+1 || a.outcome !== "completed" ||
                a.superseded_by_update || b.superseded_by_update) continue;
            const dispatch = actions[a.result?.action];
            const sameUpdate = a.revision === b.revision || (a.revision == null && b.revision == null);
            if (from.role === "Planner" && a.decision_applied === true && dispatch && from.target && sameUpdate &&
                dispatch[0] === b.stage && from.target === to.step &&
                (a.generation == null || b.generation == null || a.generation === b.generation)) {
                result.push({from,to,kind:dispatch[1],label:dispatch[2]});
            } else if (roles.slice(1).includes(from.role) && to.role === "Planner" && b.stage === "plan" && a.result &&
                a.result.evidence?.recovered !== "adaptive_unsettled" && from.step && a.step_id === b.step_id &&
                Number.isInteger(a.revision) && a.revision === b.revision &&
                Number.isInteger(a.actual_revision) && a.actual_revision === b.actual_revision &&
                Number.isInteger(a.generation) && b.generation === a.generation + (a.stage === "develop" ? 1 : 0) &&
                Number.isFinite(a.finished_at) && Number.isFinite(b.started_at) && a.finished_at <= b.started_at) {
                // The adaptive controller returns to plan, and that prompt includes the most recent same-step receipt.
                result.push({from,to,kind:"return",label:"回执交给 Planner"});
            }
        }
        return result;
    }

    function groupKey(step) { return step ? "step:"+step : "unassigned"; }

    function summarize(items) {
        const turns = items.filter(item=>!item.event);
        const observed = turns.map(item=>item.active ? null : Timeline.fixedTime(item.record)).filter(value=>value!==null);
        const repairs = new Set(turns.filter(item=>item.role==="Developer" && Number.isInteger(item.record.repair) &&
            item.record.repair>0).map(item=>item.record.repair));
        return {turns:turns.length, samples:observed.length,
            seconds:observed.length ? observed.reduce((a,b)=>a+b,0) : null, repairs:repairs.size,
            roles:roles.filter(role=>turns.some(item=>item.role===role))};
    }

    function compare(parent,children) {
        const keep = new Set(children);
        for (const child of Array.from(parent.children)) if (!keep.has(child)) child.remove();
        for (const [i,child] of children.entries()) {
            if (parent.children[i]!==child) {
                const before=parent.children[i] || null;
                if (parent.moveBefore && child.isConnected && parent.isConnected) parent.moveBefore(child,before);
                else parent.insertBefore(child,before);
            }
        }
    }

    function updateText(node,text) { if (node.textContent !== text) node.textContent=text; }

    function entry(item) {
        let card = cards.get(item.key);
        const parallel=(state.observations||[]).filter(o=>!item.event && o.target.turn===item.record.turn);
        const key = JSON.stringify([item.record,parallel,state.status,state.recoverable_checkpoint,state.progress?.steps.find(row=>row.id===item.step)?.title]);
        if (!card) {
            const box = make("details");
            const summary = make("summary");
            const body = make("div");
            body.className="flow-receipt";
            const raw = make("div");
            raw.className="markdown result-text";
            const relations=make("p");
            relations.className="receipt-relations";
            const copy = make("button","复制原始回执摘要");
            copy.onclick = () => navigator.clipboard.writeText(card.text).catch(error=>notice(error.message,true));
            body.append(relations,raw,copy);
            box.append(summary,body);
            box.dataset.record=item.key;
            card = {box,summary,raw,relations};
            box.addEventListener("toggle",() => {
                if (box.open) paintReceipt(card);
                scheduleGeometry(box.closest(".swim-track")?.flowLayout);
            });
            cards.set(item.key,card);
        }
        if (card.signature !== key) {
            const {record,role,step,event,active} = item;
            const [status,tone] = Timeline.badge(item,state);
            const [,label] = Timeline.roles[record.stage] || ["","历史记录"];
            const action = event ? (record.outcome === "recovered" ? "恢复原回合 #"+(record.source_turn ?? record.turn) : "计划更新") :
                actions[record.result?.action]?.[2] || (record.result?.action === "complete" ? "总体裁定" : label);
            const caption = make("span",action+(parallel.length?" · Observer ×"+parallel.length:""));
            caption.className="node-action";
            const tag = make("span",active ? "当前执行" : status);
            tag.className="node-status";
            const identity = make("span",[event ? "运行事件" : role || "未知角色",
                !event && Number.isInteger(record.turn) ? "#"+record.turn : "",
                mode==="lanes" ? null : step].filter(Boolean).join(" · "));
            identity.className="node-identity";
            const time = make("time",Timeline.fixedTime(record)===null ? "时长未知" : Timeline.timeLabel(Timeline.fixedTime(record)));
            if (active) time.dataset.activeClock="";
            card.box.className="flow-node tone-"+tone;
            card.box.dataset.event=String(event);
            card.box.dataset.role=event ? "" : role || "";
            card.box.dataset.turn=String(record.turn ?? "");
            card.box.dataset.current=String(active);
            const meta=make("span");
            meta.className="node-meta";
            meta.append(identity,tag);
            card.summary.replaceChildren(caption,time,meta);
            const description = record.assignment || record.result?.summary || record.reason;
            if (!event && description) {
                const excerpt = make("span",description.split("\n")[0].slice(0,120));
                excerpt.className="node-excerpt";
                card.summary.append(excerpt);
            }
            card.relation = make("span");
            card.relation.className="node-relation";
            card.summary.append(card.relation);
            card.text=[record.repair ? "返修 "+record.repair : "",recordText(record),
                ...parallel.map(o=>"Observer · "+(o.target.channel==="live"?"并行":"检查点")+" · "+o.status+
                    " · "+(o.judgment?.reason||o.failure||"见观察记录"))].filter(Boolean).join("\n\n");
            card.signature=key;
            if (card.box.open) paintReceipt(card);
        }
        const related = linkIndex.get(item.key) || [];
        const labels = related.map(edge=>edge.to.key===item.key ?
            "← #"+edge.from.record.turn+" "+edge.label : edge.label+" → #"+edge.to.record.turn);
        updateText(card.relations,mode==="lanes" ? labels.join(" · ") : "");
        card.relation.title=labels.join(" · ");
        card.box.dataset.related=String(!!focusedLink && (linkIndex.get(focusedLink)||[]).some(edge=>
            edge.from.key===item.key || edge.to.key===item.key));
        return card.box;
    }

    function paintReceipt(card) {
        if (card.rendered === card.text) return;
        renderMarkdown(card.raw,card.text || "本回合没有更多已保存回执。");
        card.rendered=card.text;
    }

    const matches={
        "flow-search":(item,value)=>[item.record.turn,item.role,item.step,item.record.result?.summary,
            item.record.assignment,item.record.outcome].join(" ").toLowerCase().includes(value.trim().toLowerCase()),
        "flow-role":(item,value)=>!item.event && value===item.role,
        "flow-state":(item,value)=>Timeline.badge(item,state)[1]===value,
    };

    function filters(items) {
        const selected=Object.entries(matches).flatMap(([id,test])=>$(id).value ? [[test,$(id).value]] : []);
        return items.filter(item=>selected.every(([test,value])=>test(item,value)));
    }

    function browseStep(id) {
        if (!state.progress?.steps.some(step=>step.id===id)) return;
        $("all-steps").hidePopover();
        $("step-hint").hidden=true;
        if (mode==="time") document.querySelector('[data-flow="steps"]').click();
        clearFilters();
        const group=getGroup(id);
        folds.set(groupKey(id),true);
        group.box.open=true;
        chart();
        const header=group.box.firstElementChild;
        header.focus({preventScroll:true});
        Monitor.browse(header);
    }

    function routes() {
        const output=$("step-progress"), progress=state.progress, list=$("all-steps");
        const steps=progress?.steps || [];
        output.hidden=!steps.length;
        if (!steps.length) {
            list.hidePopover();
            output.dataset.signature="";
            output.replaceChildren();
            list.replaceChildren();
            $("step-hint").hidden=true;
            return;
        }
        const width=output.clientWidth || innerWidth;
        const count=Math.min(steps.length, Math.max(1,Math.min(6,Math.floor((width-124)/181))));
        const signature=JSON.stringify([count,state.status,progress.current,progress.revision,
            steps.map(step=>[step.id,step.title,stepStatus(step,step.id)])]);
        if (output.dataset.signature===signature) return;
        const focus=document.activeElement, inside=list.contains(focus), wasNode=output.contains(focus), scroll=list.scrollTop;
        const passed=steps.filter(step=>step.status==="passed").length;
        const index=steps.findIndex(step=>step.id===progress.current), current=steps[index];
        const center=index<0 ? Math.min(passed,steps.length-1) : index;
        const start=Math.min(steps.length-count,Math.max(0,center-Math.floor((count-1)/2)));
        const summary=make("div"), meter=make("progress");
        summary.className="route-overview";
        meter.max=steps.length;
        meter.value=passed;
        meter.setAttribute("aria-label","通过步骤数");
        const title=make("strong",current ? stepStatus(current,current.id)+"　"+current.title :
            (state.status==="COMPLETED" ? "阶段已完成" : "等待下一步安排"));
        title.title=title.textContent;
        summary.append(make("span",passed+" / "+steps.length+" 步通过"),meter,title);
        function node(step,position,full) {
            const here=step===current, status=stepStatus(step,step.id);
            const phase=step.status==="passed" ? "done" : here ? "current" : status==="待处置" ? "issue" : "waiting";
            const mark=phase==="done" ? "✓" : status.includes("暂停") ? "Ⅱ" : status.includes("返修") ? "↻" :
                status.includes("待处置") ? "!" : here ? "●" : "○";
            const button=make("button"), label=(position+1)+" · "+step.title+" · "+status;
            button.type="button";
            button.className="route-node";
            button.dataset.stepKey=step.id;
            button.dataset.phase=phase;
            button.setAttribute("aria-label",label);
            if (here) button.setAttribute("aria-current","step");
            button.append(make("span",mark),make("strong",step.title));
            if (full) button.append(make("small",status));
            else {
                button.title=label;
                const hint=$("step-hint");
                button.onfocus=button.onmouseenter=()=>{
                    hint.textContent=label;
                    hint.style.top=(output.getBoundingClientRect().bottom+3)+"px";
                    hint.style.left=output.getBoundingClientRect().left+"px";
                    hint.hidden=false;
                };
                button.onblur=button.onmouseleave=()=>{hint.hidden=true;};
                button.onkeydown=e=>{if (e.key==="Escape") hint.hidden=true;};
            }
            button.onclick=()=>browseStep(step.id);
            return button;
        }
        const bar=make("ol");
        bar.className="step-navigator";
        bar.setAttribute("aria-label","步骤导航");
        steps.slice(start,start+count).forEach((step,i)=>{
            const item=make("li"), button=node(step,start+i,false);
            item.dataset.phase=button.dataset.phase;
            item.append(button);
            bar.append(item);
        });
        const all=make("button","全部 "+steps.length+" 步 ▾");
        all.id="show-steps";
        all.type="button";
        all.popoverTargetElement=list;
        $("step-hint").hidden=true;
        output.replaceChildren(summary,bar,all);
        list.replaceChildren(...steps.map((step,i)=>node(step,i,true)));
        list.scrollTop=scroll;
        if (inside || wasNode) {
            const target=Array.from((inside ? list : bar).querySelectorAll("button")).find(b=>b.dataset.stepKey===focus.dataset.stepKey);
            (target || all).focus({preventScroll:true});
        }
        output.dataset.signature=signature;
    }

    function stepStatus(step,id) {
        if (!step) return id ? "历史步骤" : "未归属";
        if (step.status==="passed") return "已通过";
        const blocked = state.progress?.issues?.some(issue=>issue.step===id && !issue.closed_by);
        if (id===state.progress.current && ["FAILED","STOPPED","CANCELLED"].includes(state.status)) return "已中止";
        if (id===state.progress.current) return state.status==="PAUSED" ? "当前 · 已暂停" :
            state.progress.repair ? "当前 · 返修 "+state.progress.repair : blocked ? "当前 · 待处置" : "当前步骤";
        return blocked ? "待处置" : "待执行";
    }

    function getGroup(id) {
        const key=groupKey(id);
        if (groups.has(key)) return groups.get(key);
        const box=make("details"), header=make("summary"), body=make("div");
        box.className="flow-group";
        box.dataset.step=id || "unassigned";
        box.dataset.group=key;
        const title=make("strong"), status=make("span"), stats=make("small");
        title.className="flow-group-title"; status.className="flow-group-status"; stats.className="flow-group-stats";
        header.append(title,status,stats);
        const history=make("div"), step=details("目标与验收","",false);
        step.className="flow-step-detail";
        const empty=make("p","此组暂无符合筛选条件的记录。");
        empty.className="note";
        body.append(step,empty,history);
        box.append(header,body);
        const group={box,title,status,stats,step,history,empty};
        header.onclick=()=>{ folds.set(key,!box.open); };
        box.ontoggle=()=>{
            if (box.open) refreshGroup(group);
            Monitor.afterChange(rows(state).some(item=>item.active));
        };
        groups.set(key,group);
        return group;
    }

    function stageGroups(all,values) {
        const known = new Map((state.progress?.steps || []).map(step=>[step.id,step]));
        const grouped = new Map([...known.keys()].map(id=>[id,[]]));
        const shown = new Map();
        for (const item of all) {
            if (!grouped.has(item.step)) grouped.set(item.step,[]);
            grouped.get(item.step).push(item);
        }
        for (const item of values) {
            if (!shown.has(item.step)) shown.set(item.step,[]);
            shown.get(item.step).push(item);
        }
        const boxes=[];
        for (const [id,items] of grouped) {
            const group=getGroup(id), step=known.get(id), stats=summarize(items);
            if (!group.initialized || !group.hadRecords && items.length) {
                group.initialized=true;
                group.box.open=folds.get(groupKey(id)) ?? !!items.length;
            }
            group.hadRecords ||= !!items.length;
            group.box.dataset.current=String(!!id && id===state.progress?.current);
            updateText(group.title,step ? step.id+" · "+step.title : id ? id+" · 历史步骤" :
                state.progress ? "总体规划与未归属记录" : "原始执行历史");
            updateText(group.status,stepStatus(step,id));
            updateText(group.stats,[stats.turns+" 回合",items.length!==stats.turns ? (items.length-stats.turns)+" 事件" : "",
                "已观察工种耗时 "+(stats.seconds===null ? "未知" : Timeline.timeLabel(stats.seconds))+
                    "（"+stats.samples+"/"+stats.turns+"）",stats.repairs ? stats.repairs+" 次返修" : "",
                stats.roles.join(" / ")].filter(Boolean).join(" · "));
            group.items=shown.get(id) || [];
            updateText(group.empty,items.length ? "暂无符合筛选条件的记录。" : "计划步骤 · 尚未执行，无工种记录。");
            group.step.hidden=!step;
            if (step) updateText(group.step.querySelector(".result-text"),[
                "目标 "+(step.goal || step.title),"验收 "+(step.acceptance || "未记录"),
                "依据 "+(step.accepted?.evidence || step.source || "未记录")].join("\n"));
            if (group.box.open) refreshGroup(group);
            boxes.push(group.box);
        }
        compare(groupsRoot,boxes);
    }

    function refreshGroup(group) {
        if (!group.items) return;
        const visible=group.items;
        group.empty.hidden=!!visible.length;
        if (mode==="lanes") laneGroup(group,visible);
        else compare(group.history,visible.map(entry));
    }

    function locate() {
        if (!state) return;
        const all=rows(state);
        const active=all.find(item=>item.active);
        const step=active ? active.step : state.progress?.current;
        const wanted=active || all.findLast(item=>item.step===step) || all.at(-1);
        if (wanted) for (const [id,test] of Object.entries(matches)) {
            const control=$(id);
            if (control.value && !test(wanted,control.value)) control.value="";
        }
        if (mode==="time" && wanted) {
            const shown=filters(all);
            limit=Math.max(limit,shown.length-shown.indexOf(wanted));
        } else if (wanted || step) {
            const key=groupKey(wanted ? wanted.step : step);
            folds.set(key,true);
            if (groups.has(key)) groups.get(key).box.open=true;
        }
        chart();
        Monitor.jump((wanted && cards.get(wanted.key)?.box.firstElementChild) ||
            groups.get(groupKey(step))?.box.firstElementChild);
    }

    function clearFilters() {
        $("flow-search").value=$("flow-role").value=$("flow-state").value="";
    }

    function svg(tag,attrs={}) {
        const node=document.createElementNS(svgNS,tag);
        for (const [name,value] of Object.entries(attrs)) node.setAttribute(name,value);
        return node;
    }

    function laneGroup(group,items) {
        if (!group.graph) {
            const scroll=make("div"), sticky=make("div"), labels=make("div"), track=make("div"), rows=make("div"), links=svg("svg",{"aria-hidden":"true"});
            const defs=svg("defs");
            const serial=++sequence;
            for (const kind of ["dispatch","repair","review","test","return"]) {
                const arrow=svg("marker",{id:"flow-"+serial+"-"+kind,viewBox:"0 0 10 10",refX:9,refY:5,
                    markerWidth:8,markerHeight:8,markerUnits:"userSpaceOnUse",orient:"auto"});
                arrow.append(svg("path",{d:"M 0 0 L 10 5 L 0 10 Z",class:"arrow-"+kind}));
                defs.append(arrow);
            }
            links.append(defs);
            scroll.className="swim-scroll";
            scroll.tabIndex=0;
            scroll.setAttribute("aria-label","四角色泳道。可向右滚动查看其余工种。");
            labels.className="swim-headings";
            const headings=roles.map(role=>{
                const label=make("div");
                label.className="lane-heading"; label.dataset.role=role;
                label.append(make("strong",role),make("small"));
                labels.append(label);
                return label;
            });
            track.className="swim-track"; rows.className="swim-rows";
            track.append(rows,links);
            sticky.className="swim-sticky";
            sticky.append(labels);
            scroll.append(track);
            scroll.addEventListener("scroll",()=>{ labels.style.transform="translateX("+(-scroll.scrollLeft)+"px)"; },{passive:true});
            group.history.append(sticky,scroll);
            group.graph={serial,scroll,sticky,track,rows,links,headings,segments:new Map(),paths:new Map()};
            layouts.set(track,group.graph);
            track.flowLayout=group.graph;
            geometryObserver.observe(track);
            visibleGraphs.add(group.graph);
        }
        const graph=group.graph;
        graph.scroll.hidden=graph.sticky.hidden=!items.length;
        const inView=new Set(items.map(item=>item.key));
        graph.edges=visibleLinks.filter(edge=>inView.has(edge.from.key) && inView.has(edge.to.key));
        const next = new Map(graph.edges.map(edge=>[edge.from.key,edge.to.key]));
        const batches=[];
        for (const item of items) {
            const last=batches.at(-1)?.at(-1);
            if (last && !last.event && !item.event && next.get(last.key)===item.key &&
                roles.indexOf(last.role)<roles.indexOf(item.role)) batches.at(-1).push(item);
            else batches.push([item]);
        }
        const keys=new Set(batches.map(batch=>batch[0].key));
        for (const key of graph.segments.keys()) if (!keys.has(key)) graph.segments.delete(key);
        const segments=batches.map(batch=>{
            const key=batch[0].key;
            if (!graph.segments.has(key)) {
                const segment=make("div"); segment.className="swim-row";
                graph.segments.set(key,segment);
            }
            const segment=graph.segments.get(key);
            compare(segment,batch.map(item=>{
                const node=entry(item);
                const references=(linkIndex.get(item.key)||[]).filter(edge=>!inView.has(edge.from.key)||!inView.has(edge.to.key));
                const turns=references.map(edge=>edge.to.key===item.key ? "← #"+edge.from.record.turn : "→ #"+edge.to.record.turn);
                updateText(cards.get(item.key).relation,turns.join("  "));
                node.style.gridColumn=item.event || !roles.includes(item.role) ? "1/-1" : roles.indexOf(item.role)+1;
                return node;
            }));
            return segment;
        });
        compare(graph.rows,segments);
        for (const [index,node] of graph.headings.entries()) {
            const all=group.items.filter(item=>!item.event && item.role===roles[index]).length;
            const seen=items.filter(item=>!item.event && item.role===roles[index]).length;
            updateText(node.lastElementChild,all ? seen+" / "+all+" 回合" : "本范围无回合");
        }
        const signature=JSON.stringify(graph.edges.map(({from,to})=>[from.key,to.key,to.active]));
        if (graph.signature!==signature) {
            graph.signature=signature;
            scheduleGeometry(graph);
        }
    }

    function scheduleGeometry(graph) {
        if (!graph) return;
        dirtyGraphs.add(graph);
        if (frame) return;
        frame=requestAnimationFrame(()=>{
            frame=0;
            for (const item of dirtyGraphs) if (item.track.isConnected && item.track.getClientRects().length) draw(item);
            dirtyGraphs.clear();
        });
    }

    function draw(graph) {
        const origin=graph.track.getBoundingClientRect();
        graph.links.setAttribute("viewBox","0 0 "+origin.width+" "+origin.height);
        const paths=graph.edges.flatMap(edge=>{
            const from=cards.get(edge.from.key)?.box, to=cards.get(edge.to.key)?.box;
            if (!graph.track.contains(from) || !graph.track.contains(to)) return [];
            const a=from.getBoundingClientRect(), b=to.getBoundingClientRect();
            const horizontal=from.parentElement===to.parentElement;
            const x1=(horizontal ? a.right : a.left+a.width/2)-origin.left;
            const x2=(horizontal ? b.left : b.left+b.width/2)-origin.left;
            const y1=(horizontal ? a.top+24 : a.bottom)-origin.top;
            const y2=(horizontal ? b.top+24 : b.top)-origin.top;
            const bend=(y1+y2)/2;
            const key=edge.from.key+"→"+edge.to.key;
            let path=graph.paths.get(key);
            if (!path) {
                path=svg("path",{class:"flow-arrow arrow-"+edge.kind,"marker-end":"url(#flow-"+graph.serial+"-"+edge.kind+")"});
                path.dataset.from=edge.from.key; path.dataset.to=edge.to.key;
                path.dataset.kind=edge.kind;
                graph.paths.set(key,path);
            }
            path.dataset.focused=String(focusedLink===edge.from.key || focusedLink===edge.to.key || edge.to.active);
            path.setAttribute("d",horizontal ? "M "+x1+" "+y1+" H "+x2 :
                "M "+x1+" "+y1+" V "+bend+" H "+x2+" V "+y2);
            return [[key,path]];
        });
        const used=new Set(paths.map(([key])=>key));
        for (const key of graph.paths.keys()) if (!used.has(key)) graph.paths.delete(key);
        compare(graph.links,[graph.links.firstElementChild,...paths.map(([,path])=>path)]);
    }

    const geometryObserver = typeof ResizeObserver==="undefined" ? null :
        new ResizeObserver(entries=>{for (const entry of entries) scheduleGeometry(layouts.get(entry.target));});

    function timeline(items) {
        const max=Math.max(1,...items.map(item=>Timeline.fixedTime(item.record)||0));
        compare(groupsRoot,items.map(item=>{
            const entryNode=entry(item);
            let row=entryNode.parentElement;
            if (!row?.classList.contains("execution-time")) {
                row=make("div"); row.className="execution-time";
                const caption=make("div"), track=make("span");
                track.className="bar-track"; track.setAttribute("aria-hidden","true");
                const fill=make("span"); fill.className="bar-fill"; fill.dataset.role=item.role || "";
                track.append(fill);
                caption.append(make("strong"),make("small"));
                row.append(caption,track,entryNode);
            }
            const value=Timeline.fixedTime(item.record);
            const caption=row.firstElementChild;
            updateText(caption.firstElementChild,value==null ? item.active ? "当前 Agent" : "时长未知" : Timeline.timeLabel(value));
            const stamp = value=>Number.isFinite(value) ? new Date(value*1000).toLocaleString("zh-CN") : "未知";
            updateText(caption.lastElementChild,stamp(item.record.started_at ?? item.record.at)+" → "+stamp(item.record.finished_at));
            row.children[1].firstElementChild.style.width=(value==null ? 0 : 100*value/max)+"%";
            return row;
        }));
    }

    function resetView() {
        geometryObserver?.disconnect();
        visibleGraphs.clear(); dirtyGraphs.clear(); groups.clear(); cards.clear();
        focusedLink=null;
        viewRoot=make("div"); viewRoot.dataset.mode=mode;
        groupsRoot=make("div");
        footer=make("div"); footer.className="pagination";
        totalLabel=make("small"); older=make("button","加载更早记录");
        older.type="button"; older.onclick=()=>{ limit+=44; chart(); };
        footer.append(totalLabel,older);
        if (mode==="lanes") {
            viewRoot.addEventListener("focusin",event=>highlight(event.target.closest("[data-record]")?.dataset.record));
            viewRoot.addEventListener("click",event=>highlight(event.target.closest("[data-record]")?.dataset.record));
        }
        viewRoot.append(groupsRoot,footer);
        const doc=details(state.plan_document || "原始任务","",false);
        doc.ontoggle=()=>{
            if (!doc.open || doc.dataset.rendered) return;
            doc.dataset.rendered="yes";
            const body=doc.querySelector(".result-text");
            body.classList.add("markdown");
            renderMarkdown(body,state.task);
        };
        const revisions=details("计划修订","",false);
        revisions.id="flow-revisions";
        $("results").replaceChildren(viewRoot,doc,revisions);
    }

    function highlight(key) {
        if (focusedLink===key) return;
        focusedLink=key;
        const related=new Set((linkIndex.get(key)||[]).flatMap(edge=>[edge.from.key,edge.to.key]));
        for (const [ident,card] of cards) card.box.dataset.related=String(related.has(ident));
        for (const graph of visibleGraphs) scheduleGeometry(graph);
    }

    function chart() {
        if (!state) return;
        Monitor.beforeChange();
        if (!viewRoot || viewRoot.dataset.mode!==mode) resetView();
        const all=rows(state), shown=filters(all);
        visibleLinks=mode==="lanes" ? links(all) : [];
        linkIndex=new Map();
        for (const edge of visibleLinks) for (const end of [edge.from,edge.to]) {
            if (!linkIndex.has(end.key)) linkIndex.set(end.key,[]);
            linkIndex.get(end.key).push(edge);
        }
        const used=new Set(all.map(item=>item.key));
        for (const key of cards.keys()) if (!used.has(key)) cards.delete(key);
        if (mode==="time") timeline(shown.slice(-limit));
        else stageGroups(all,shown);
        updateText($("flow-revisions").querySelector(".result-text"),changes.length ? changes.map(row=>
            "修订 "+row.number+" · "+(row.number<=(state.plan_revision || 0) ? "已交接" : "等待检查点")).join("\n") :
            "无已记录的计划更新。");
        updateText(totalLabel,shown.length+" / "+all.length+" 条实际记录"+
            (mode==="time" ? " · 显示最近 "+Math.min(limit,shown.length)+" 条" : ""));
        older.hidden=mode!=="time" || shown.length<=limit;
        $("flow-legend").hidden=mode!=="lanes";
        $("flow-filter-toggle").dataset.count=["flow-search","flow-role","flow-state"].filter(id=>$(id).value).length || "";
        Monitor.afterChange(all.some(item=>item.active));
    }

    function render(next) {
        if (state?.id!==next.id) {
            viewRoot=null; limit=44;
            if (!foldsByRun.has(next.id)) {
                if (foldsByRun.size>=16) foldsByRun.delete(foldsByRun.keys().next().value);
                foldsByRun.set(next.id,new Map());
            }
            folds=foldsByRun.get(next.id);
            $("step-progress").dataset.signature="";
        }
        state=next;
        routes();
        chart();
    }

    if (typeof document!=="undefined") document.addEventListener("DOMContentLoaded",()=>{
        for (const button of document.querySelectorAll("[data-flow]")) button.onclick=()=>{
            mode=button.dataset.flow;
            for (const other of document.querySelectorAll("[data-flow]"))
                other.setAttribute("aria-pressed",String(other.dataset.flow===mode));
            chart();
        };
        $("flow-search").oninput=$("flow-role").onchange=$("flow-state").onchange=chart;
        $("flow-clear").onclick=()=>{ clearFilters(); chart(); };
        new ResizeObserver(()=>{ if (state && $("step-progress").clientWidth) routes(); }).observe($("step-progress"));
        $("all-steps").addEventListener("toggle",event=>{
            if (event.newState==="open") {
                const target=event.target.querySelector('[aria-current]') || event.target.firstElementChild;
                target?.focus({preventScroll:true});
                target?.scrollIntoView({block:"center"});
            }
        });
        $("flow-current").onclick=$("return-live").onclick=locate;
        $("flow-filters").addEventListener("beforetoggle",event=>{
            if (event.newState==="open") {
                const button=$("flow-filter-toggle").getBoundingClientRect();
                event.target.style.setProperty("--filter-top",Math.max(8,Math.min(button.bottom+5,innerHeight-160))+"px");
            }
        });
    });
    return {render,rows,links,summarize};
})();
if (typeof module!=="undefined") module.exports=Flow;
