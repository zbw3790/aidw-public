"use strict";

function inlineMarkdown(target, text) {
    const token = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|(?<!!)\[[^\]\n]+\]\([^\s()]+\))/g;
    let end = 0;
    for (const match of text.matchAll(token)) {
        const fragment = match[0];
        target.append(document.createTextNode(text.slice(end, match.index)));
        if (fragment.startsWith("[")) {
            const [, caption, address] = /^\[([^\]]+)\]\((.+)\)$/.exec(fragment);
            if (/^https?:\/\//i.test(address)) {
                const link = document.createElement("a");
                link.href = address;
                link.textContent = caption;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                target.append(link);
            } else target.append(document.createTextNode(fragment));
        } else {
            const length = fragment.startsWith("**") ? 2 : 1;
            const node = document.createElement(fragment.startsWith("`") ? "code" : length === 2 ? "strong" : "em");
            node.textContent = fragment.slice(length, -length);
            target.append(node);
        }
        end = match.index + fragment.length;
    }
    target.append(document.createTextNode(text.slice(end)));
}

function renderMarkdown(target, text) {
    target.replaceChildren();
    const lines = (text || "").split(/\r\n|\n|\r/);
    const ordered = /^\s*\d+\.\s+(.+)$/;
    const bullet = /^\s*[-+*]\s+(.+)$/;
    const heading = /^\s*(#{1,6})\s+(.+)$/;
    const fence = /^\s*(`{3,}|~{3,})[^`~]*$/;
    const quote = /^\s*>\s?(.*)$/;
    const separator = /^\s*(?:-{3,}|\*{3,})\s*$/;
    const tableRule = /^\s*\|?\s*:?[-]{3,}:?\s*(?:\|\s*:?[-]{3,}:?\s*)+\|?\s*$/;
    let index = 0;

    function block(tag, value, into = target) {
        const node = document.createElement(tag);
        if (value !== undefined) inlineMarkdown(node, value);
        into.append(node);
        return node;
    }

    while (index < lines.length) {
        const line = lines[index++];
        if (!line.trim()) continue;
        const code = fence.exec(line);
        const title = heading.exec(line);
        if (code) {
            const body = [];
            while (index < lines.length && lines[index].trim() !== code[1]) body.push(lines[index++]);
            if (index < lines.length) index++;
            block("code", undefined, block("pre")).textContent = body.join("\n");
        } else if (title) {
            block("h" + Math.min(title[1].length + 1, 6), title[2]);
        } else if (separator.test(line)) {
            block("hr");
        } else if (bullet.test(line) || ordered.test(line)) {
            const list = ordered.test(line) ? ordered : bullet;
            const group = block(list === ordered ? "ol" : "ul");
            block("li", list.exec(line)[1], group);
            while (index < lines.length && list.test(lines[index])) block("li", list.exec(lines[index++])[1], group);
        } else if (quote.test(line)) {
            const body = [quote.exec(line)[1]];
            while (index < lines.length && quote.test(lines[index])) body.push(quote.exec(lines[index++])[1]);
            block("blockquote", body.join("\n"));
        } else if (line.includes("|") && tableRule.test(lines[index] || "")) {
            index++;
            const table = block("table", undefined, block("div"));
            table.parentElement.className = "markdown-table";
            const appendRow = (section, tag, row) => {
                const tr = block("tr", undefined, section);
                const cells = row.trim().replace(/^\||\|$/g, "").split("|");
                for (const cell of cells) block(tag, cell.trim(), tr);
            };
            appendRow(block("thead", undefined, table), "th", line);
            const body = block("tbody", undefined, table);
            while (index < lines.length && lines[index].includes("|")) appendRow(body, "td", lines[index++]);
        } else {
            const body = [line];
            while (index < lines.length && lines[index].trim() &&
                ![heading, fence, bullet, ordered, quote, separator].some(rule => rule.test(lines[index]))) {
                body.push(lines[index++]);
            }
            block("p", body.join("\n"));
        }
    }
}
