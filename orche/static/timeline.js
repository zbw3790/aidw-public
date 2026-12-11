"use strict";

const Timeline = (() => {
    const roles = {
        plan: ["Planner", "规划"], replan: ["Planner", "计划更新"], accept: ["Planner", "验收"],
        develop: ["Developer", "开发"], review: ["Reviewer", "审查"], test: ["Tester", "测试"],
    };
    const rank = {develop: 0, review: 1, test: 2};
    const verdict = {pass: "通过", changes: "需返修", blocked: "受阻", retest: "替代测试", rereview: "再审查"};
    const duration = (start, end) => Number.isFinite(start) && Number.isFinite(end) ? Math.max(0, Math.floor(end - start)) : null;
    function timeLabel(value) {
        if (value == null) return "—";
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

    function fixedTime(row) {
        const released = row.model?.lifecycle?.resources_released_at;
        return duration(row.started_at, row.outcome === "recovered" ? released : row.finished_at ?? released);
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

    function stepTimes(state, id) {
        const turns = new Map();
        for (const row of state.history || []) {
            if (row.step_id === id && row.outcome !== "plan_update") turns.set(row.source_turn ?? row.turn, row);
        }
        const result = {};
        for (const row of turns.values()) {
            const role = roles[row.stage]?.[0];
            if (!role) continue;
            const entry = result[role] ||= {count: 0, seconds: null};
            entry.count++;
            const elapsed = fixedTime(row);
            if (elapsed !== null) entry.seconds = (entry.seconds ?? 0) + elapsed;
        }
        return result;
    }

    return {roles, timeLabel, duration, clock, fixedTime, running, project, badge, verdict, stepTimes};
})();

if (typeof module !== "undefined") module.exports = Timeline;
