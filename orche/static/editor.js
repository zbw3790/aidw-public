"use strict";

const Editor = (() => {
    let timer, last, moving = false, handledScroll = false;
    const input = () => document.getElementById("task");
    const output = () => document.getElementById("preview-body");
    const root = () => document.getElementById("plan-editor");

    function render(immediate = false) {
        clearTimeout(timer);
        const paint = () => {
            const text = input().value;
            if (text === last) return;
            last = text;
            const pane = output(), left = pane.scrollLeft, top = pane.scrollTop;
            renderMarkdown(pane,text);
            pane.scrollTop=top; pane.scrollLeft=left;
            const links = document.getElementById("outline-links");
            links.replaceChildren(...[...pane.querySelectorAll("[data-depth]")].map(heading => {
                const button = document.createElement("button");
                button.type="button";
                button.textContent=heading.textContent;
                button.style.paddingInlineStart=Math.min(Number(heading.dataset.depth),5)*12+"px";
                button.onclick = () => pane.scrollTop += heading.getBoundingClientRect().top - pane.getBoundingClientRect().top - 8;
                return button;
            }));
            document.getElementById("editor-outline").hidden = !links.childElementCount;
        };
        if (immediate) paint(); else timer=setTimeout(paint,130);
    }

    function initialize() {
        const width = document.getElementById("editor-width"), divider = document.getElementById("editor-divider");
        const modes = document.querySelectorAll("#editor-modes button");
        const setMode = mode => {
            root().dataset.mode=mode;
            for (const button of modes) button.setAttribute("aria-pressed",String(button.dataset.mode===mode));
            sessionStorage.setItem("aidw-editor-mode",mode);
            render(true);
        };
        const setWidth = value => {
            const size = Math.max(28,Math.min(72,value));
            width.value=size;
            divider.setAttribute("aria-valuenow",size);
            root().style.setProperty("--editor-share",size+"fr");
            root().style.setProperty("--preview-share",(100-size)+"fr");
            sessionStorage.setItem("aidw-editor-width",size);
        };
        for (const button of modes) button.onclick=() => setMode(button.dataset.mode);
        setMode(["source","split","read"].includes(sessionStorage.getItem("aidw-editor-mode")) ?
            sessionStorage.getItem("aidw-editor-mode") : "split");
        setWidth(Number(sessionStorage.getItem("aidw-editor-width")) || 52);
        width.oninput=() => setWidth(width.valueAsNumber);
        divider.onkeydown=event => {
            if (!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
            event.preventDefault();
            setWidth(event.key==="Home" ? 28 : event.key==="End" ? 72 : width.valueAsNumber+(event.key==="ArrowLeft" ? -4 : 4));
        };
        divider.onpointerdown=event => { moving=true; divider.setPointerCapture(event.pointerId); };
        divider.onpointermove=event => {
            if (!moving) return;
            const bounds = root().getBoundingClientRect();
            setWidth(Math.round((event.clientX-bounds.left)*100/bounds.width));
        };
        divider.onlostpointercapture=() => { moving=false; };
        const font = document.getElementById("editor-font");
        font.onchange=() => { root().style.setProperty("--editor-font",font.value+"px"); sessionStorage.setItem("aidw-editor-font",font.value); };
        if ([...font.options].some(option => option.value===sessionStorage.getItem("aidw-editor-font"))) {
            font.value=sessionStorage.getItem("aidw-editor-font"); font.onchange();
        }
        function sync(source,target) {
            if (handledScroll || !document.getElementById("editor-sync").checked || root().dataset.mode !== "split") return;
            const max = source.scrollHeight-source.clientHeight;
            if (max<=0) return;
            handledScroll=true;
            target.scrollTop=source.scrollTop/max*(target.scrollHeight-target.clientHeight);
            requestAnimationFrame(() => { handledScroll=false; });
        }
        input().addEventListener("scroll",() => sync(input(),output()),{passive:true});
        output().addEventListener("scroll",() => sync(output(),input()),{passive:true});
    }
    document.addEventListener("DOMContentLoaded",initialize,{once:true});
    return {render};
})();
