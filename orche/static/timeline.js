"use strict";

const Timeline = (() => {
    const roles = {
        plan: ["Planner", "规划"], replan: ["Planner", "计划更新"], accept: ["Planner", "验收"],
        develop: ["Developer", "开发"], review: ["Reviewer", "审查"], test: ["Tester", "测试"],
    };
    const rank = {develop: 0, review: 1, test: 2};
    const verdict = {pass: "通过", changes: "需返修", blocked: "受阻", retest: "替代测试", rereview: "再审查"};
    const span = (start, end) => Number.isFinite(start) && start >= 0 && Number.isFinite(end) && end >= start ? end-start : null;
    const duration = (start,end) => Number.isFinite(start) && Number.isFinite(end) ?
        Math.max(0,Math.floor(end-start)) : null;
    function timeLabel(value) {
        if (value == null) return "—";
        value=Math.floor(value);
        const h = Math.floor(value / 3600), m = Math.floor(value / 60) % 60, s = value % 60;
        return h ? `${h}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s` : m ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
    }
    const running = state => state?.status === "RUNNING" && !state.recoverable_checkpoint;

    function clock(state, now) {
        if (!state) return {total: null, current: null};
        const active = running(state);
        return {total: duration(state.started_at ?? state.created_at, active ? now : state.updated_at),
            current: active && state.pending ? duration(state.pending.started_at, now) : null};
    }

    const lifecycleEnd = row => row.model?.lifecycle?.resources_released_at;
    function settledSpan(row) {
        if (row.outcome==="recovered") return span(row.started_at,lifecycleEnd(row));
        if (!["completed","failed","interrupted"].includes(row.outcome)) return null;
        if (["process_unknown","unknown_exit","unverified_exit","unverified_children"].includes(row.failure_kind) ||
            row.exit_unverified===true || row.process_unknown===true)
            return span(row.started_at,lifecycleEnd(row));
        return span(row.started_at,row.finished_at ?? lifecycleEnd(row));
    }
    function fixedTime(row) {
        const elapsed=settledSpan(row);
        return elapsed===null ? null : Math.floor(elapsed);
    }

    function project(state) {
        if (!state) return [];
        if (state.progress) {
            const rows = state.history || [], pending = running(state) && state.pending;
            return [...rows, ...(pending ? [{...pending, outcome: "active"}] : [])].map(record =>
                ({kind: record.outcome === "recovered" ? "recovery" : "event",
                    record, node: {record, active: record.outcome === "active"}}));
        }
        const rows = [], originals = new Map();
        let lane = null, repair = 0, choice = null;
        const pending = running(state) ? state.pending : null;
        const records = [...(state.history || []), ...(pending ? [{...pending, outcome: "active"}] : [])];
        for (const record of records) {
            if (record.outcome === "recovered" && originals.has(record.source_turn ?? record.turn)) {
                originals.get(record.source_turn ?? record.turn).recovered = record;
                // Put the recovery event in chronological position without creating a model node.
                rows.push({kind: "recovery", record});
                lane = null;
                continue;
            }
            const node = {record, active: record.outcome === "active"};
            if (record.outcome !== "plan_update") originals.set(record.turn, node);
            if (!(record.stage in rank)) {
                lane = null;
                rows.push({kind: "event", node});
                if (record.stage === "accept" && ["completed", "recovered"].includes(record.outcome)) {
                    choice = record.result?.verdict;
                } else if (record.stage === "plan" || record.stage === "replan") {
                    choice = null;
                }
                continue;
            }
            const newRepair = choice === "changes" && record.stage === "develop";
            const alternative = (choice === "retest" && record.stage === "test") ? "替代测试" :
                (choice === "rereview" && record.stage === "review") ? "再审查" : null;
            if (newRepair) repair++;
            if (!lane || rank[lane.nodes.at(-1).record.stage] >= rank[record.stage] || newRepair || alternative) {
                const caption = alternative || (newRepair ? `返修 ${repair}` :
                    (record.stage === "develop" && !rows.some(row => row.kind === "lane") ? "初次开发" : "继续执行"));
                lane = {kind: "lane", caption, nodes: [], repair};
                rows.push(lane);
            }
            lane.nodes.push(node);
            // Once the related role is dispatched the decision has served its purpose.
            choice = null;
        }
        if (Number.isInteger(state.repairs) && repair > state.repairs) {
            return rows.flatMap(row => row.kind === "lane" ? row.nodes.map(node => ({kind: "event", node})) : [row]);
        }
        if (choice === "changes" && state.stage === "develop" && !state.pending &&
            state.repairs === repair + 1 && state.results?.repair?.decision?.verdict === "changes") {
            rows.push({kind: "lane", caption: `返修 ${state.repairs} · 待继续`, nodes: [], repair: state.repairs});
        }
        return rows;
    }

    function badge(node, state) {
        const {record, active} = node;
        if (active) return ["进行中", "active"];
        switch (record.outcome) {
        case "failed": return ["执行失败", "warn"];
        case "interrupted": return ["已中断", "warn"];
        case "plan_update": return ["已交接", "neutral"];
        case "recovered": return ["已恢复回执", "neutral"];
        }
        const v = record.result?.verdict;
        if (state.progress && record.result?.action) {
            if (!record.decision_applied) return ["裁定未应用", "neutral"];
            if (record.result.action === "complete" && state.status === "COMPLETED") return ["总体通过", "good"];
            const actions = {develop: "安排开发", review: "安排审查", test: "安排测试",
                repair: "安排返修", decide: "继续裁定", pause: "暂停"};
            const passed = record.result.accept_step ? "步骤通过" : "";
            return [[passed, actions[record.result.action]].filter(Boolean).join(" · ") || "已裁定",
                passed ? "good" : record.result.action === "pause" ? "warn" : "neutral"];
        }
        if (record.stage === "accept" && v === "pass") {
            return state.status === "COMPLETED" && state.results?.accept?.verdict === "pass" &&
                (state.history || []).filter(row => row.stage === "accept").at(-1)?.turn === record.turn ?
                ["最终通过", "good"] : ["建议通过 · 待验收", "warn"];
        }
        if (record.stage === "replan" && record.result?.next_step) {
            return [{develop: "进入开发", review: "进入审查", blocked: "受阻"}[record.result.next_step] || "已裁定",
                record.result.next_step === "blocked" ? "warn" : "neutral"];
        }
        return verdict[v] ? [verdict[v], v === "pass" ? "good" : v === "blocked" || v === "changes" ? "warn" : "neutral"] :
            [record.outcome === "completed" ? "已完成" : "状态未记录", "neutral"];
    }

    const stepSamples = new WeakMap();
    function executedSteps(state) {
        if (stepSamples.has(state)) return stepSamples.get(state);
        const turns=new Map(), steps=new Map();
        for (const row of state.history || []) {
            const turn=row.source_turn ?? row.turn;
            if (row.outcome==="plan_update" || !roles[row.stage] || !Number.isInteger(turn) || turn<1) continue;
            if (!turns.has(turn)) turns.set(turn,[]);
            turns.get(turn).push(row);
        }
        for (const [turn,rows] of turns) {
            const original=rows.find(row=>row.outcome!=="recovered");
            const claim=original || rows.find(row=>row.step_id);
            if (!claim?.step_id) continue; // Planning without an assigned step stays unassigned.
            const consistent=rows.every(row=>row.stage===claim.stage &&
                (!row.step_id || row.step_id===claim.step_id) &&
                (!Number.isFinite(row.started_at) || !Number.isFinite(claim.started_at) || row.started_at===claim.started_at));
            let seconds=consistent && original ? settledSpan(original) : null;
            if (consistent && seconds===null) {
                for (const row of rows) {
                    if (row.outcome!=="recovered") continue;
                    seconds=span(original?.started_at ?? row.started_at,lifecycleEnd(row));
                    if (seconds!==null) break;
                }
            }
            if (!steps.has(claim.step_id)) steps.set(claim.step_id,[]);
            steps.get(claim.step_id).push({turn,role:roles[claim.stage][0],seconds});
        }
        stepSamples.set(state,steps);
        return steps;
    }

    function stepTimes(state, id) {
        const result={};
        for (const {role,seconds} of executedSteps(state).get(id) || []) {
            const sample=result[role] ||= {count:0,seconds:null};
            sample.count++;
            if (seconds!==null) sample.seconds=(sample.seconds ?? 0)+seconds;
        }
        return result;
    }

    const maxClockLead=2;
    const age=(now,then)=>Math.max(0,(now-then)/1000);
    const pendingIdentity=state=> {
        const p=running(state) && state.pending;
        return p && Number.isInteger(p.turn) && p.turn>0 && roles[p.stage] ? p : null;
    };

    function observeClock(state,previous,serverTime,total,now) {
        const p=pendingIdentity(state);
        const same=!!p && previous?.run===state?.id && previous.turn===p.turn &&
            previous.stage===p.stage && previous.started===p.started_at;
        const valid=Number.isFinite(serverTime) && serverTime>=0;
        const jumped=valid && same && Number.isFinite(previous.server) &&
            Math.abs(serverTime-previous.server-age(now,previous.at))>4;
        const held=same && (previous.held || jumped);
        let agent=p && valid ? span(p.started_at,serverTime) : null;
        if (held) {
            agent=previous.agent===null ? null :
                previous.agent+(previous.held ? 0 : Math.min(maxClockLead,age(now,previous.at)));
        }
        return {run:state?.id,turn:p?.turn,stage:p?.stage,started:p?.started_at,
            at:now,server:valid ? serverTime : null,total,agent,held};
    }

    function monitorClock(state,sample,now,offlineAt=null) {
        if (sample?.run!==state?.id) sample=null;
        const p=pendingIdentity(state), at=offlineAt===null ? now : offlineAt;
        const lead=sample ? age(at,sample.at) : 0;
        const bounded=Math.min(maxClockLead,lead);
        const stale=offlineAt!==null || lead>maxClockLead;
        const totalBase=sample?.total?.seconds;
        const live=running(state) && sample?.total?.live;
        const total=Number.isFinite(totalBase) && totalBase>=0 ? totalBase+(live ? bounded : 0) : null;
        const agentBase=p && p.turn===sample?.turn && p.stage===sample.stage && p.started_at===sample.started ? sample.agent : null;
        const agent=agentBase==null ? null : agentBase+(sample.held ? 0 : bounded);
        const id=state?.progress?.current;
        const step=state?.progress?.steps.find(item=>item.id===id);
        const settled=step ? executedSteps(state).get(id) || [] : [];
        const relevant=p && id && p.step_id===id;
        const duplicate=relevant && settled.some(row=>row.turn===p.turn);
        const evidence=settled.filter(row=>!relevant || row.turn!==p.turn || agent===null);
        const values=evidence.map(row=>row.seconds).filter(value=>value!==null);
        if (relevant && agent!==null) values.push(agent);
        const expected=evidence.length+(relevant && (!duplicate || agent!==null) ? 1 : 0);
        return {
            total:{seconds:total,partial:!sample?.total || !!sample.total.partial || !!(live && stale)},
            agent:{seconds:agent,partial:!!p && (stale || !!sample?.held),active:!!p},
            step:{id:step?.id,title:step?.title,seconds:values.length ? values.reduce((a,b)=>a+b,0) : null,
                known:values.length,expected,partial:values.length<expected || !!(relevant && (stale || sample?.held))},
        };
    }

    return {roles, timeLabel, duration, clock, fixedTime, running, project, badge, verdict, stepTimes, observeClock, monitorClock};
})();

if (typeof module !== "undefined") module.exports = Timeline;
