"use strict";

// Model and user Markdown is rendered as DOM text. Raw HTML and remote images
// have no rendering path. Local attachment previews are handled by the app.
function renderMarkdown(target, text) {
    const fragment = document.createDocumentFragment();
    const escapeable = /[\\\x60*_{}[\]()#+.!<>|~-]/;
    const fences = /^\s{0,3}(\x60{3,}|~{3,})([^~\x60]*)$/;
    const heading = /^\s{0,3}(#{1,6})[ \t]+(.+)$/;
    const divider = /^\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/;
    const list = /^([ \t]*)([-+*]|\d{1,7}[.)])\s+(.*)$/;
    const quote = /^\s{0,3}>\s?(.*)$/;
    const escaped = value => value.replace(/\\([\\\x60*_{}[\]()#+.!<>|~-])/g,"$1");
    let anchor = 0;

    function add(parent,tag,content) {
        const node = document.createElement(tag);
        if (content !== undefined) node.textContent = content;
        parent.append(node);
        return node;
    }

    function safeURL(address) {
        if (/^#[\w-]+$/u.test(address)) return address;
        if (!/^https?:\/\//i.test(address) || /[\u0000-\u0020\\]/u.test(address)) return null;
        try {
            const url = new URL(address);
            return !url.username && !url.password ? url.href : null;
        } catch { return null; }
    }

    function inline(parent,value,depth=0) {
        if (depth >= 7) { parent.append(value); return; }
        const token = /\\([\\\x60*_{}[\]()#+.!<>|~-])|(\x60+)([\s\S]*?)\2|(!?)\[([^\]\n]{0,512})\]\(([^\n)]{1,1800}(?:\([^\n()]{0,512}\))?[^\n)]{0,160})\)|(\*\*|__|~~)(?=\S)(.{1,4096}?\S|\S)\7|(\*|_)(?=\S)([^*_]{0,2048}?\S)\9/g;
        let cursor = 0;
        for (const match of value.matchAll(token)) {
            if (match.index < cursor) continue;
            const before = value.slice(cursor,match.index);
            // Do not treat underscores inside identifiers as emphasis.
            if (match[9] === "_" && /[\p{L}\p{N}]/u.test(value[match.index-1] || "")) continue;
            parent.append(before);
            cursor = match.index + match[0].length;
            if (match[1]) parent.append(match[1]);
            else if (match[2]) add(parent,"code",match[3].trim());
            else if (match[5] !== undefined) {
                const href = safeURL(escaped(match[6]));
                if (href && match[4] !== "!") {
                    const anchor = add(parent,"a");
                    anchor.href = href;
                    if (!href.startsWith("#")) {
                        anchor.target = "_blank"; anchor.rel = "noopener noreferrer"; anchor.referrerPolicy = "no-referrer";
                    }
                    inline(anchor,match[5],depth+1);
                } else parent.append(match[4] === "!" ? escaped(match[5]) || "图片附件" : match[0]);
            } else {
                const kind = match[7] ? (match[7] === "~~" ? "del" : "strong") : "em";
                inline(add(parent,kind),match[8] || match[10],depth+1);
            }
        }
        parent.append(value.slice(cursor));
    }

    function cells(value) {
        const parts = [""];
        let code = false;
        for (let i=0;i<value.length;i++) {
            const next = value[i];
            if (next === "\\" && escapeable.test(value[i+1] || "")) parts[parts.length-1] += next+value[++i];
            else if (next === "\x60") { code = !code; parts[parts.length-1] += next; }
            else if (next === "|" && !code) parts.push("");
            else parts[parts.length-1] += next;
        }
        if (!parts[0].trim()) parts.shift();
        if (!parts.at(-1)?.trim()) parts.pop();
        return parts.map(value => value.trim());
    }

    const indent = text => text.replaceAll("\t","    ").length;
    function listing(parent,lines,offset,depth) {
        const first = list.exec(lines[offset]);
        const base = indent(first[1]), ordered = /^\d/.test(first[2]);
        const group = add(parent,ordered ? "ol" : "ul");
        if (ordered) group.start = parseInt(first[2],10);
        let index = offset;
        while (index < lines.length) {
            const row = list.exec(lines[index]);
            if (!row || indent(row[1]) !== base || /^\d/.test(row[2]) !== ordered) break;
            const item = add(group,"li");
            const task = /^\[([xX ])\]\s+(.*)$/.exec(row[3]);
            if (task) {
                const input = add(item,"input");
                input.type = "checkbox"; input.checked = task[1] !== " "; input.disabled = true;
                input.setAttribute("aria-label",input.checked ? "任务已记录为完成" : "任务待做");
            }
            inline(item,task ? task[2] : row[3]);
            while (++index < lines.length) {
                const nested = list.exec(lines[index]);
                if (nested && depth < 8 && indent(nested[1]) > base) {
                    index = listing(item,lines,index,depth+1)-1;
                    continue;
                }
                if (!nested && /^\s+\S/.test(lines[index]) && indent(/^\s*/.exec(lines[index])[0]) > base) {
                    inline(add(item,"p"),lines[index].trim());
                    continue;
                }
                break;
            }
        }
        return index;
    }

    function codeBlock(parent,body,language) {
        const box = add(parent,"div"); box.className = "code-block";
        const tools = add(box,"div"); tools.className = "code-tools";
        add(tools,"span",language || "代码");
        const copy = add(tools,"button","复制");
        copy.type = "button";
        copy.onclick = async () => {
            try { await navigator.clipboard.writeText(body); copy.textContent="已复制"; }
            catch { copy.textContent="复制不可用"; }
        };
        const pre = add(box,"pre");
        pre.tabIndex = 0;
        add(pre,"code",body);
    }

    function blocks(parent,lines,depth=0) {
        for (let i=0;i<lines.length;) {
            const current = lines[i++];
            if (!current.trim()) continue;
            const code = fences.exec(current), title = heading.exec(current);
            if (code) {
                const body = [];
                const closing = new RegExp("^\\s{0,3}"+code[1][0]+"{"+code[1].length+",}\\s*$");
                while (i < lines.length && !closing.test(lines[i])) body.push(lines[i++]);
                if (i < lines.length) i++;
                codeBlock(parent,body.join("\n"),code[2].trim().slice(0,32));
            } else if (title) {
                const node = add(parent,"h"+Math.min(title[1].length+1,6));
                node.id = (target.id || "markdown")+"-heading-"+(++anchor);
                node.dataset.depth = title[1].length;
                inline(node,title[2].replace(/\s+#+\s*$/,""));
            } else if (divider.test(current)) add(parent,"hr");
            else if (quote.test(current) && depth < 8) {
                const body = [quote.exec(current)[1]];
                while (i < lines.length && quote.test(lines[i])) body.push(quote.exec(lines[i++])[1]);
                blocks(add(parent,"blockquote"),body,depth+1);
            } else if (list.test(current)) i = listing(parent,lines,i-1,0);
            else if (current.includes("|") && lines[i]?.includes("|") &&
                    cells(lines[i]).length && cells(lines[i]).every(item => /^:?-{3,}:?$/.test(item))) {
                const labels = cells(current), style = cells(lines[i++]);
                const wrap = add(parent,"div");
                wrap.className = "markdown-table";
                wrap.tabIndex = 0;
                wrap.setAttribute("aria-label","表格横向滚动区");
                const table = add(wrap,"table");
                function append(section,tag,row) {
                    const tr = add(section,"tr");
                    for (let column=0;column<labels.length;column++) {
                        const cell = add(tr,tag), alignment = style[column] || "";
                        if (alignment.endsWith(":")) cell.style.textAlign = alignment.startsWith(":") ? "center" : "right";
                        inline(cell,row[column] || "");
                    }
                }
                append(add(table,"thead"),"th",labels);
                const section = add(table,"tbody");
                while (i < lines.length && /\|/.test(lines[i]) && lines[i].trim() && !fences.test(lines[i])) append(section,"td",cells(lines[i++]));
            } else {
                const body = [current];
                while (i<lines.length && lines[i].trim() && ![fences,heading,divider,list,quote].some(rule=>rule.test(lines[i]))) {
                    body.push(lines[i++]);
                }
                inline(add(parent,"p"),body.join("\n"));
            }
        }
    }

    const source = String(text ?? "").slice(0,240000).replace(/\r\n?/g,"\n");
    blocks(fragment,source.split("\n"));
    if (source.length === 240000 && String(text).length > source.length) add(fragment,"p","内容较长，原文仍保留。");
    target.replaceChildren(fragment);
}
