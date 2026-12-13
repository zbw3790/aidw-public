"use strict";

const Monitor = (() => {
    const scroller=document.getElementById("workflow-scroll");
    const results=document.getElementById("results");
    const status=document.getElementById("flow-follow");
    const back=document.getElementById("return-live");
    const states=new Map();
    const following="FOLLOWING", browsing="BROWSING_HISTORY";
    const tolerance=28;
    let scope, state, visible=false, pending=false, frame=0, lastTop=0;
    let reading=null, manualUntil=0, direction=0;

    function active() {
        const node=results.querySelector('.flow-node[data-current="true"] > summary');
        return visibleNode(node) ? node : null;
    }

    function visibleNode(node) {
        return node?.getClientRects().length && !node.closest(".flow-group:not([open]) .flow-node");
    }

    function anchors() {
        return [...scroller.querySelectorAll(".flow-node[data-record],.flow-group[data-step],#results > details,#trace")];
    }

    function identity(node) {
        return node.dataset.record || node.dataset.group || node.id || "source-plan";
    }

    function capture() {
        const bounds=scroller.getBoundingClientRect();
        const selection=[];
        const focused=document.activeElement?.closest(".flow-node[data-record]");
        for (const node of anchors()) {
            const rect=node.getBoundingClientRect();
            if (visibleNode(node) && rect.height && rect.bottom>bounds.top && rect.top<bounds.bottom) {
                const anchor={key:identity(node),delta:rect.top-bounds.top};
                if (node===focused) selection.unshift(anchor);
                else if (selection.length<12) selection.push(anchor);
            }
        }
        if (!focused && selection[0]?.key.startsWith("step:") && selection.length>1) selection.push(selection.shift());
        return {selection,top:scroller.scrollTop};
    }

    function move(top) {
        if (Math.abs(scroller.scrollTop-top)>1) scroller.scrollTop=top;
        lastTop=scroller.scrollTop;
    }

    function restore(snapshot) {
        if (!snapshot) return;
        const byKey=new Map(anchors().map(node=>[identity(node),node]));
        const bounds=scroller.getBoundingClientRect();
        for (const {key,delta} of snapshot.selection) {
            const node=byKey.get(key);
            if (visibleNode(node)) {
                move(scroller.scrollTop+node.getBoundingClientRect().top-bounds.top-delta);
                return;
            }
        }
        move(snapshot.top);
    }

    function target(node) {
        return Math.max(0,Math.min(scroller.scrollHeight-scroller.clientHeight,
            scroller.scrollTop+node.getBoundingClientRect().bottom-scroller.getBoundingClientRect().bottom+12));
    }

    function reveal(node) {
        move(target(node));
        const lane=node.closest(".swim-scroll");
        if (!lane) return;
        const box=lane.getBoundingClientRect(), rect=node.getBoundingClientRect(), edge=8;
        if (rect.left<box.left+edge) lane.scrollLeft+=rect.left-box.left-edge;
        else if (rect.right>box.right-edge) lane.scrollLeft+=rect.right-box.right+edge;
    }

    function paint() {
        if (!state || !visible) return;
        const hidden=pending && !active();
        scroller.dataset.follow=state.mode;
        const message=hidden ? "当前回合被筛选或折叠，可定位查看" :
            state.mode===browsing ? "历史浏览" : pending ? "实时跟随" : "暂无在途回合";
        if (status.textContent!==message) status.textContent=message;
        back.hidden=state.mode===following && !hidden;
    }

    function cancel() {
        cancelAnimationFrame(frame);
        frame=0;
    }

    function schedule() {
        if (frame || !visible || state?.mode!==following) return;
        frame=requestAnimationFrame(()=>{
            frame=0;
            const node=active();
            if (visible && state?.mode===following && node && performance.now()>=manualUntil) reveal(node);
            paint();
        });
    }

    function beforeChange() {
        if (visible && state?.mode===browsing && scroller.clientHeight) reading=capture();
    }

    function afterChange(hasPending) {
        pending=hasPending;
        if (!visible || !state) return;
        if (state.mode===browsing) {
            restore(reading || state.reading);
            state.reading=capture();
        } else schedule();
        reading=null;
        paint();
    }

    function setScope(id) {
        if (scope===id) return;
        if (visible && state?.mode===browsing && scroller.clientHeight) state.reading=capture();
        cancel();
        reading=null;
        pending=false;
        manualUntil=direction=0;
        scope=id;
        if (!states.has(id)) {
            if (states.size>=16) states.delete(states.keys().next().value);
            states.set(id,{mode:following,reading:null});
        }
        state=id ? states.get(id) : null;
        move(0);
    }

    function setVisible(next) {
        if (visible===next) return;
        if (!next && state?.mode===browsing && scroller.clientHeight) state.reading=capture();
        visible=next;
        cancel();
        if (visible) afterChange(pending);
    }

    function browse(header) {
        if (!state || !visibleNode(header)) return;
        cancel();
        state.mode=browsing;
        manualUntil=direction=0;
        move(scroller.scrollTop+header.getBoundingClientRect().top-scroller.getBoundingClientRect().top-5);
        state.reading=capture();
        paint();
    }

    function jump(fallback) {
        if (!state) return;
        state.mode=following;
        state.reading=null;
        manualUntil=direction=0;
        const node=active() || fallback;
        if (visible && visibleNode(node)) reveal(node);
        if (document.activeElement===back) document.getElementById("flow-current").focus({preventScroll:true});
        paint();
    }

    scroller.addEventListener("scroll",()=>{
        if (!visible || !state || Math.abs(scroller.scrollTop-lastTop)<=1) return;
        cancel();
        const delta=scroller.scrollTop-lastTop;
        lastTop=scroller.scrollTop;
        const node=active();
        const user=performance.now()<manualUntil;
        const distance=node ? target(node)-lastTop : Infinity;
        if (user) {
            const returned=Math.abs(distance)<=tolerance && Math.abs(distance)<Math.abs(distance+delta);
            if (!returned || !direction || Math.sign(delta)===direction) state.mode=returned ? following : browsing;
        }
        state.reading=state.mode===browsing ? capture() : null;
        paint();
    },{passive:true});

    function manual(delta=0) {
        cancel();
        direction=Math.sign(delta);
        manualUntil=performance.now()+900;
    }
    scroller.addEventListener("wheel",event=>{
        if (event.ctrlKey || !event.deltaY) return;
        manual(event.deltaY);
        const node=active();
        if (visible && state?.mode===following && node &&
            (target(node)-scroller.scrollTop)*direction<=1) {
            state.mode=browsing;
            state.reading=capture();
            paint();
        }
    },{passive:true});
    for (const event of ["touchstart","touchmove","pointerdown","focusin"])
        scroller.addEventListener(event,()=>manual(),{passive:true});
    scroller.addEventListener("pointermove",event=>{if (event.buttons) manual();},{passive:true});
    scroller.addEventListener("keydown",event=>{
        const delta={ArrowUp:-40,ArrowDown:40,PageUp:-scroller.clientHeight*.88,PageDown:scroller.clientHeight*.88,
            Home:-scroller.scrollHeight,End:scroller.scrollHeight," ":scroller.clientHeight*.88};
        if (!(event.key in delta)) return;
        const current=active();
        if (visible && current && state?.mode===browsing && ["ArrowUp","ArrowDown"].includes(event.key)) {
            const gap=target(current)-scroller.scrollTop;
            if (Math.abs(gap)<=40 && gap*delta[event.key]>0) {
                event.preventDefault();
                jump(current);
                return;
            }
        }
        manual(delta[event.key]*(event.shiftKey && event.key===" " ? -1 : 1));
        if (!event.target.matches(".swim-scroll") || ["Home","End"," "].includes(event.key)) return;
        event.preventDefault();
        scroller.scrollTop+=delta[event.key];
    });

    if (typeof ResizeObserver!=="undefined") {
        const resize=new ResizeObserver(()=>{
            if (visible && state?.mode===following) schedule();
        });
        resize.observe(scroller);
        resize.observe(results);
    }
    return {setScope,setVisible,beforeChange,afterChange,jump,browse};
})();
