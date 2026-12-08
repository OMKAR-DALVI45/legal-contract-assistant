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

  for (const line of lines) {
    const trimmed = line.trim();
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
