function sourcePdfUrl(source) {
  return `/documents/${encodeURIComponent(source.document_id)}/sources/${encodeURIComponent(source.source_id)}/highlight#page=${source.page}`;
}

function appendInlineFormatting(parent, text, sources = []) {
  const tokenPattern = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*]+\*|_[^_]+_|\[(?:p\.\s*\d+|[AB]\d+|\d+)\])/g;
  let cursor = 0;
  for (const match of text.matchAll(tokenPattern)) {
    if (match.index > cursor) parent.appendChild(document.createTextNode(text.slice(cursor, match.index)));
    const token = match[0];
    let element;
    let content;
    if (token.startsWith("**") || token.startsWith("__")) {
      element = document.createElement("strong");
      content = token.slice(2, -2);
    } else if (token.startsWith("*") || token.startsWith("_")) {
      element = document.createElement("em");
      content = token.slice(1, -1);
    } else if (token.startsWith("`")) {
      element = document.createElement("code");
      content = token.slice(1, -1);
    } else if (/^\[\d+\]$/.test(token)) {
      const citationNumber = Number(token.slice(1, -1));
      const source = sources.find(item => item.citation === citationNumber);
      if (source?.source_id) {
        element = document.createElement("a");
        element.href = sourcePdfUrl(source);
        element.target = "_blank";
        element.rel = "noopener noreferrer";
        element.title = `Open ${source.document_name}, page ${source.page}, with the cited text highlighted`;
        element.setAttribute("aria-label", `Open source ${citationNumber} on page ${source.page} in the PDF`);
      } else {
        element = document.createElement("span");
        element.className = "answer-citation";
      }
      content = token;
    } else {
      element = document.createElement("span");
      element.className = "answer-citation";
      content = token;
    }
    element.textContent = content;
    parent.appendChild(element);
    cursor = match.index + token.length;
  }
  if (cursor < text.length) parent.appendChild(document.createTextNode(text.slice(cursor)));
}

function renderAssistantAnswer(container, text, sources = []) {
  const answer = document.createElement("div");
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  let paragraph = [];
  let list = null;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = document.createElement("p");
    appendInlineFormatting(p, paragraph.join(" "), sources);
    answer.appendChild(p);
    paragraph = [];
  };

  for (let lineIndex = 0; lineIndex < lines.length; lineIndex += 1) {
    const trimmed = lines[lineIndex].trim();
    if (!trimmed) {
      flushParagraph();
      list = null;
      continue;
    }
    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      list = null;
      const element = document.createElement(heading[1].length <= 2 ? "h3" : "h4");
      appendInlineFormatting(element, heading[2], sources);
      answer.appendChild(element);
      continue;
    }
    if (trimmed.includes("|") && trimmed.split("|").length >= 3) {
      flushParagraph();
      list = null;
      const tableLines = [trimmed];
      while (lineIndex + 1 < lines.length) {
        const next = lines[lineIndex + 1].trim();
        if (!next.includes("|") || next.split("|").length < 3) break;
        tableLines.push(next);
        lineIndex += 1;
      }
      const rows = tableLines.map(row => row.replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim()));
      const isDivider = cells => cells.length > 0 && cells.every(cell => /^:?-{3,}:?$/.test(cell));
      const headerCells = rows.shift();
      if (rows.length && isDivider(rows[0])) rows.shift();
      const wrapper = document.createElement("div");
      wrapper.className = "answer-table-wrap";
      const table = document.createElement("table");
      table.className = "answer-table";
      const thead = document.createElement("thead");
      const headerRow = document.createElement("tr");
      for (const cell of headerCells) {
        const th = document.createElement("th");
        appendInlineFormatting(th, cell, sources);
        headerRow.appendChild(th);
      }
      thead.appendChild(headerRow);
      table.appendChild(thead);
      const tbody = document.createElement("tbody");
      for (const row of rows) {
        const tr = document.createElement("tr");
        for (let column = 0; column < headerCells.length; column += 1) {
          const td = document.createElement("td");
          appendInlineFormatting(td, row[column] || "", sources);
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrapper.appendChild(table);
      answer.appendChild(wrapper);
      continue;
    }
    const bullet = trimmed.match(/^(?:[-*•])\s+(.+)$/);
    const numbered = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (bullet || numbered) {
      flushParagraph();
      const listType = bullet ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== listType) {
        list = document.createElement(listType);
        answer.appendChild(list);
      }
      const item = document.createElement("li");
      appendInlineFormatting(item, (bullet || numbered)[1], sources);
      list.appendChild(item);
      continue;
    }
    list = null;
    paragraph.push(trimmed);
  }
  flushParagraph();
  container.replaceChildren(answer);
}
