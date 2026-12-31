/* NeuralMind AI — Safe Markdown Formatter & Crisp SVG Chart Renderer */
window.NeuralMindRender = (() => {
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderInline(escaped) {
    let out = escaped;
    // Inline code
    out = out.replace(/`([^`]+)`/g, '<code class="inline-code">$1</code>');
    // Bold
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    // Italic
    out = out.replace(/(^|[^\*])\*([^*]+)\*(?!\*)/g, "$1<em>$2</em>");
    // Safe http(s) links only
    out = out.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    return out;
  }

  function renderMarkdown(rawText) {
    let text = String(rawText ?? "");
    const fenceMatches = text.match(/```/g);
    if (fenceMatches && fenceMatches.length % 2 === 1) {
      text += "\n```";
    }
    const codeBlocks = [];
    const tokenized = text.replace(/```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```/g, (_, lang, body) => {
      const idx = codeBlocks.length;
      codeBlocks.push({ lang: lang || "code", body: body.replace(/\r?\n$/, "") });
      return `\n@@CODEBLOCK_${idx}@@\n`;
    });

    const lines = tokenized.split(/\r?\n/);
    const htmlParts = [];
    let inList = false;
    let listType = "ul";
    let tableRows = [];

    const flushList = () => {
      if (inList) {
        htmlParts.push(`</${listType}>`);
        inList = false;
      }
    };

    const flushTable = () => {
      if (!tableRows.length) return;
      const rows = tableRows.filter((r) => !/^\|?\s*[-:| ]+\s*\|?$/.test(r));
      if (rows.length) {
        const parseRow = (r) =>
          r
            .trim()
            .replace(/^\||\|$/g, "")
            .split("|")
            .map((c) => renderInline(escapeHtml(c.trim())));
        const header = parseRow(rows[0]);
        let tbl = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
        tbl += header.map((h) => `<th>${h}</th>`).join("");
        tbl += "</tr></thead><tbody>";
        for (let i = 1; i < rows.length; i++) {
          const cells = parseRow(rows[i]);
          tbl += "<tr>" + cells.map((c) => `<td>${c}</td>`).join("") + "</tr>";
        }
        tbl += "</tbody></table></div>";
        htmlParts.push(tbl);
      }
      tableRows = [];
    };

    for (const line of lines) {
      const trimmed = line.trim();

      const cbMatch = trimmed.match(/^@@CODEBLOCK_(\d+)@@$/);
      if (cbMatch) {
        flushList();
        flushTable();
        const blk = codeBlocks[Number(cbMatch[1])];
        const safeLang = escapeHtml(blk.lang);
        const safeBody = escapeHtml(blk.body);
        htmlParts.push(
          `<div class="code-block"><div class="code-head"><span>${safeLang}</span><button type="button" class="copy-code-btn" data-copy-code="1">Copy</button></div><pre><code>${safeBody}</code></pre></div>`
        );
        continue;
      }

      if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
        flushList();
        tableRows.push(trimmed);
        continue;
      } else {
        flushTable();
      }

      if (!trimmed) {
        flushList();
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.*)$/);
      if (hMatch) {
        flushList();
        const lvl = hMatch[1].length;
        htmlParts.push(`<h${lvl + 1}>${renderInline(escapeHtml(hMatch[2]))}</h${lvl + 1}>`);
        continue;
      }

      if (trimmed.startsWith("> ")) {
        flushList();
        htmlParts.push(`<blockquote>${renderInline(escapeHtml(trimmed.slice(2)))}</blockquote>`);
        continue;
      }

      const ulMatch = trimmed.match(/^[-*•]\s+(.*)$/);
      if (ulMatch) {
        if (!inList || listType !== "ul") {
          flushList();
          listType = "ul";
          htmlParts.push("<ul>");
          inList = true;
        }
        htmlParts.push(`<li>${renderInline(escapeHtml(ulMatch[1]))}</li>`);
        continue;
      }

      const olMatch = trimmed.match(/^\d+\.\s+(.*)$/);
      if (olMatch) {
        if (!inList || listType !== "ol") {
          flushList();
          listType = "ol";
          htmlParts.push("<ol>");
          inList = true;
        }
        htmlParts.push(`<li>${renderInline(escapeHtml(olMatch[1]))}</li>`);
        continue;
      }

      flushList();
      htmlParts.push(`<p>${renderInline(escapeHtml(trimmed))}</p>`);
    }

    flushList();
    flushTable();
    return htmlParts.join("");
  }

  function renderChartSvg(chart) {
    const wrap = document.createElement("div");
    wrap.className = "chart-card";

    const title = document.createElement("div");
    title.className = "chart-title";
    title.textContent = chart.title || "Visualization";
    wrap.appendChild(title);

    const w = 440;
    const h = 190;
    const padL = 42;
    const padR = 16;
    const padT = 14;
    const padB = 34;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;

    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.setAttribute("class", "chart-svg");

    const addEl = (tag, attrs, text) => {
      const el = document.createElementNS(svgNS, tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
      if (text !== undefined) el.textContent = text;
      svg.appendChild(el);
      return el;
    };

    // Baseline grid
    addEl("line", { x1: padL, y1: padT + plotH, x2: padL + plotW, y2: padT + plotH, class: "chart-axis" });
    addEl("line", { x1: padL, y1: padT, x2: padL, y2: padT + plotH, class: "chart-axis" });

    if (chart.type === "bar" && Array.isArray(chart.items) && chart.items.length) {
      const items = chart.items.slice(0, 12);
      const maxVal = Math.max(1, ...items.map((d) => Number(d.value) || 0));
      const bw = Math.max(10, plotW / items.length - 8);
      const step = plotW / items.length;

      addEl("text", { x: padL - 6, y: padT + 8, "text-anchor": "end", class: "chart-label" }, maxVal.toFixed(0));
      addEl("text", { x: padL - 6, y: padT + plotH, "text-anchor": "end", class: "chart-label" }, "0");

      items.forEach((d, i) => {
        const val = Number(d.value) || 0;
        const bh = (val / maxVal) * plotH;
        const x = padL + i * step + (step - bw) / 2;
        const y = padT + plotH - bh;
        const rect = addEl("rect", {
          x: x.toFixed(1),
          y: y.toFixed(1),
          width: bw.toFixed(1),
          height: Math.max(1, bh).toFixed(1),
          rx: "3",
          class: "chart-bar",
        });
        const tip = document.createElementNS(svgNS, "title");
        tip.textContent = `${d.label}: ${val}`;
        rect.appendChild(tip);

        const lbl = String(d.label || "").slice(0, 8);
        addEl(
          "text",
          {
            x: (x + bw / 2).toFixed(1),
            y: (h - 12).toFixed(1),
            "text-anchor": "middle",
            class: "chart-label",
          },
          lbl
        );
      });
    } else if (chart.type === "line" && Array.isArray(chart.points) && chart.points.length >= 1) {
      const pts = chart.points;
      const ys = pts.map((p) => Number(p.y));
      const minY = Math.min(...ys);
      const maxY = Math.max(...ys);
      const spanY = maxY - minY || 1;

      addEl("text", { x: padL - 6, y: padT + 8, "text-anchor": "end", class: "chart-label" }, maxY.toFixed(1));
      addEl("text", { x: padL - 6, y: padT + plotH, "text-anchor": "end", class: "chart-label" }, minY.toFixed(1));

      if (pts.length === 1) {
        const cx = padL + plotW / 2;
        const cy = padT + plotH / 2;
        addEl("circle", { cx: cx.toFixed(1), cy: cy.toFixed(1), r: "4", class: "chart-dot" });
      } else {
        const polyPts = pts
          .map((p, idx) => {
            const x = padL + (idx / Math.max(1, pts.length - 1)) * plotW;
            const y = padT + plotH - ((Number(p.y) - minY) / spanY) * plotH;
            return `${x.toFixed(1)},${y.toFixed(1)}`;
          })
          .join(" ");
        addEl("polyline", { points: polyPts, fill: "none", class: "chart-line" });
      }
      addEl("text", { x: padL + plotW / 2, y: h - 10, "text-anchor": "middle", class: "chart-label" }, chart.x_label || "Index");
    } else if (chart.type === "scatter" && Array.isArray(chart.points) && chart.points.length) {
      const pts = chart.points;
      const xs = pts.map((p) => Number(p.x));
      const ys = pts.map((p) => Number(p.y));
      const minX = Math.min(...xs), maxX = Math.max(...xs), spanX = maxX - minX || 1;
      const minY = Math.min(...ys), maxY = Math.max(...ys), spanY = maxY - minY || 1;

      addEl("text", { x: padL - 6, y: padT + 8, "text-anchor": "end", class: "chart-label" }, maxY.toFixed(1));
      addEl("text", { x: padL - 6, y: padT + plotH, "text-anchor": "end", class: "chart-label" }, minY.toFixed(1));
      addEl("text", { x: padL + plotW / 2, y: h - 10, "text-anchor": "middle", class: "chart-label" }, chart.x_label || "X");

      pts.forEach((p) => {
        const cx = padL + ((Number(p.x) - minX) / spanX) * plotW;
        const cy = padT + plotH - ((Number(p.y) - minY) / spanY) * plotH;
        const c = addEl("circle", { cx: cx.toFixed(1), cy: cy.toFixed(1), r: "3.2", class: "chart-dot" });
        const tip = document.createElementNS(svgNS, "title");
        tip.textContent = `(${p.x}, ${p.y})`;
        c.appendChild(tip);
      });
    }

    wrap.appendChild(svg);
    return wrap;
  }

  return { escapeHtml, renderMarkdown, renderChartSvg };
})();
