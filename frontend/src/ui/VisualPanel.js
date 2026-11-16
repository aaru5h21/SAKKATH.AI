/**
 * VisualPanel — renders structured explanations from `ui.visual` events.
 *
 * Content is inserted exclusively through textContent / createElement; the
 * backend never sends HTML.
 */

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function svgNode(tag, className) {
  const el = document.createElementNS(SVG_NS, tag);
  if (className) el.setAttribute('class', className);
  return el;
}

function list(items, className) {
  const box = node('ul', className);
  for (const item of items || []) box.appendChild(node('li', null, item));
  return box;
}

function appendTextBlock(parent, className, value) {
  if (value == null || value === '') return;
  parent.appendChild(node('div', className, value));
}

export class VisualPanel {
  constructor(root) {
    this.root = root;
    this.body = root.querySelector('#visualBody');
    this.kind = root.querySelector('#visualKind');
    this.timer = null;
    this.id = null;
    root.querySelector('#btnVisualClose')?.addEventListener('click', () => this.clear());
  }

  show(payload) {
    if (!payload) return;
    if (payload.action === 'clear') {
      this.clear();
      return;
    }
    if (payload.action && payload.action !== 'show') return;

    clearTimeout(this.timer);
    this.timer = null;
    this.id = payload.id || null;
    this.kind.textContent = `VISUAL // ${String(payload.kind || '').toUpperCase()}`;
    this.body.replaceChildren(...this._render(payload));
    this.body.scrollTop = 0;
    this.root.classList.add('show');

    const ttl = Number(payload.ttl_s);
    if (Number.isFinite(ttl) && ttl > 0) {
      this.timer = setTimeout(() => this.clear(), ttl * 1000);
    }
  }

  clear() {
    clearTimeout(this.timer);
    this.timer = null;
    this.id = null;
    this.root.classList.remove('show');
    this.body.replaceChildren();
  }

  _render(visual) {
    const out = [node('div', 'visual-title', visual.title || '')];
    if (visual.subtitle) out.push(node('div', 'visual-subtitle', visual.subtitle));

    switch (visual.kind) {
      case 'card': this._card(out, visual); break;
      case 'steps': this._steps(out, visual); break;
      case 'timeline': this._timeline(out, visual); break;
      case 'bars': this._bars(out, visual); break;
      case 'table': this._table(out, visual); break;
      case 'compare': this._compare(out, visual); break;
      case 'formula': this._formula(out, visual); break;
      case 'diagram': this._diagram(out, visual); break;
      case 'quiz': this._quiz(out, visual); break;
      case 'image': this._image(out, visual); break;
      default: break;
    }
    return out;
  }

  _card(out, visual) {
    if (visual.text) out.push(node('div', 'visual-text', visual.text));
    if (Array.isArray(visual.bullets) && visual.bullets.length) {
      out.push(list(visual.bullets, 'visual-bullets'));
    }
    if (visual.caption) out.push(node('div', 'visual-caption', visual.caption));
  }

  _steps(out, visual) {
    const box = node('div', 'visual-steps');
    (visual.steps || []).forEach((step, index) => {
      const row = node('div', 'visual-step');
      row.appendChild(node('div', 'visual-step-num', index + 1));
      const content = node('div');
      appendTextBlock(content, 'visual-step-title', step.title || `Step ${index + 1}`);
      appendTextBlock(content, 'visual-step-text', step.text);
      row.appendChild(content);
      box.appendChild(row);
    });
    out.push(box);
  }

  _timeline(out, visual) {
    const box = node('div', 'visual-events');
    for (const event of visual.events || []) {
      const row = node('div', 'visual-event');
      appendTextBlock(row, 'visual-event-when', event.when);
      appendTextBlock(row, 'visual-event-text', event.text);
      box.appendChild(row);
    }
    out.push(box);
  }

  _bars(out, visual) {
    const bars = Array.isArray(visual.bars) ? visual.bars : [];
    const max = Math.max(1, ...bars.map((bar) => Number(bar.value) || 0));
    const box = node('div', 'visual-bars');
    for (const bar of bars) {
      const value = Number(bar.value) || 0;
      const row = node('div', 'visual-bar-row');
      row.appendChild(node('div', 'visual-bar-label', bar.label));
      row.appendChild(node('div', 'visual-bar-value', String(bar.value)));
      const track = node('div', 'visual-bar-track');
      const fill = node('div', 'visual-bar-fill');
      fill.style.width = `${Math.max(0, Math.min(100, (value / max) * 100))}%`;
      track.appendChild(fill);
      row.appendChild(track);
      box.appendChild(row);
    }
    out.push(box);
  }

  _table(out, visual) {
    const table = node('table', 'visual-table');
    const thead = document.createElement('thead');
    const headRow = document.createElement('tr');
    for (const column of visual.columns || []) {
      headRow.appendChild(node('th', null, column));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);
    const tbody = document.createElement('tbody');
    for (const row of visual.rows || []) {
      const tr = document.createElement('tr');
      for (const cell of row) tr.appendChild(node('td', null, cell));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    out.push(table);
  }

  _compare(out, visual) {
    const box = node('div', 'visual-compare');
    for (const side of [visual.left, visual.right]) {
      if (!side) continue;
      const col = node('div', 'visual-compare-col');
      appendTextBlock(col, 'visual-compare-title', side.title);
      if (Array.isArray(side.items) && side.items.length) {
        col.appendChild(list(side.items, 'visual-compare-items'));
      }
      box.appendChild(col);
    }
    out.push(box);
  }

  _formula(out, visual) {
    if (visual.expression) out.push(node('div', 'visual-formula', visual.expression));
    if (visual.text) out.push(node('div', 'visual-text', visual.text));
    if (visual.caption) out.push(node('div', 'visual-caption', visual.caption));
  }

  _diagram(out, visual) {
    const nodes = Array.isArray(visual.nodes) ? visual.nodes : [];
    const edges = Array.isArray(visual.edges) ? visual.edges : [];
    if (!nodes.length) return;

    const width = 170;
    const height = 68;
    const gapX = 76;
    const gapY = 18;
    const pad = 14;

    const parents = new Map(nodes.map((item) => [item.id, []]));
    for (const edge of edges) {
      parents.get(edge.to)?.push(edge.from);
    }
    const depth = new Map();
    const visiting = new Set();
    const visit = (id) => {
      if (depth.has(id)) return depth.get(id);
      if (visiting.has(id)) return 0;
      visiting.add(id);
      let level = 0;
      for (const parent of parents.get(id) || []) {
        level = Math.max(level, visit(parent) + 1);
      }
      visiting.delete(id);
      depth.set(id, level);
      return level;
    };
    for (const item of nodes) visit(item.id);

    const layers = [];
    for (const item of nodes) {
      const level = depth.get(item.id) || 0;
      if (!layers[level]) layers[level] = [];
      layers[level].push(item);
    }
    for (let i = 0; i < layers.length; i += 1) layers[i] = layers[i] || [];

    const maxRows = Math.max(1, ...layers.map((layer) => layer.length));
    const svgWidth = pad * 2 + layers.length * width + (layers.length - 1) * gapX;
    const svgHeight = pad * 2 + maxRows * height + (maxRows - 1) * gapY;

    const svg = svgNode('svg', 'visual-diagram');
    svg.setAttribute('width', svgWidth);
    svg.setAttribute('height', svgHeight);
    svg.setAttribute('viewBox', `0 0 ${svgWidth} ${svgHeight}`);

    const defs = svgNode('defs');
    const marker = svgNode('marker', 'visual-diagram-arrow');
    marker.setAttribute('id', 'visualArrowHead');
    marker.setAttribute('markerWidth', '7');
    marker.setAttribute('markerHeight', '7');
    marker.setAttribute('refX', '6');
    marker.setAttribute('refY', '3.5');
    marker.setAttribute('orient', 'auto');
    const arrow = svgNode('path');
    arrow.setAttribute('d', 'M0,0 L7,3.5 L0,7 Z');
    marker.appendChild(arrow);
    defs.appendChild(marker);
    svg.appendChild(defs);

    const positions = new Map();
    layers.forEach((layer, level) => {
      const columnHeight = layer.length * height + (layer.length - 1) * gapY;
      const startY = pad + (svgHeight - pad * 2 - columnHeight) / 2;
      layer.forEach((item, row) => {
        positions.set(item.id, {
          x: pad + level * (width + gapX),
          y: startY + row * (height + gapY),
        });
      });
    });

    for (const edge of edges) {
      const source = positions.get(edge.from);
      const target = positions.get(edge.to);
      if (!source || !target) continue;
      const x1 = source.x + width;
      const y1 = source.y + height / 2;
      const x2 = target.x;
      const y2 = target.y + height / 2;
      const bend = Math.max(26, (x2 - x1) / 2);
      const path = svgNode('path', 'visual-diagram-edge');
      path.setAttribute(
        'd',
        `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`,
      );
      path.setAttribute('marker-end', 'url(#visualArrowHead)');
      svg.appendChild(path);
      if (edge.label) {
        const label = svgNode('text', 'visual-diagram-edge-label');
        label.setAttribute('x', (x1 + x2) / 2);
        label.setAttribute('y', (y1 + y2) / 2 - 5);
        label.setAttribute('text-anchor', 'middle');
        label.textContent = edge.label;
        svg.appendChild(label);
      }
    }

    for (const item of nodes) {
      const position = positions.get(item.id);
      if (!position) continue;
      const group = svgNode('g', 'visual-diagram-node');
      const rect = svgNode('rect');
      rect.setAttribute('x', position.x);
      rect.setAttribute('y', position.y);
      rect.setAttribute('width', width);
      rect.setAttribute('height', height);
      rect.setAttribute('rx', '5');
      group.appendChild(rect);
      const foreign = svgNode('foreignObject');
      foreign.setAttribute('x', position.x + 9);
      foreign.setAttribute('y', position.y + 8);
      foreign.setAttribute('width', width - 18);
      foreign.setAttribute('height', height - 16);
      const content = document.createElement('div');
      content.setAttribute('xmlns', 'http://www.w3.org/1999/xhtml');
      content.className = 'visual-diagram-node-body';
      content.appendChild(node('div', 'visual-diagram-node-title', item.title));
      if (item.text) {
        content.appendChild(node('div', 'visual-diagram-node-text', item.text));
      }
      foreign.appendChild(content);
      group.appendChild(foreign);
      svg.appendChild(group);
    }

    const scroll = node('div', 'visual-diagram-scroll');
    scroll.appendChild(svg);
    out.push(scroll);
    if (visual.caption) out.push(node('div', 'visual-caption', visual.caption));
  }

  _quiz(out, visual) {
    const box = node('div', 'visual-quiz');
    box.appendChild(node('div', 'visual-quiz-question', visual.question || ''));
    const options = Array.isArray(visual.options) ? visual.options : [];
    const listBox = node('div', 'visual-quiz-options');
    const status = node('div', 'visual-quiz-status');
    const buttons = [];

    const reset = () => {
      box.dataset.answered = '';
      status.className = 'visual-quiz-status';
      status.textContent = '';
      for (const button of buttons) {
        button.classList.remove('ok', 'bad');
        button.disabled = false;
      }
      retry.remove();
    };

    const answer = (selected) => {
      if (box.dataset.answered === '1') return;
      box.dataset.answered = '1';
      for (const button of buttons) {
        const correct = button.dataset.correct === '1';
        button.disabled = true;
        if (correct) button.classList.add('ok');
        else if (button === selected) button.classList.add('bad');
      }
      const correct = selected.dataset.correct === '1';
      status.className = `visual-quiz-status ${correct ? 'ok' : 'bad'}`;
      status.textContent = correct ? 'CORRECT' : 'NOT QUITE';
      if (visual.explanation) {
        status.appendChild(node('div', 'visual-quiz-explanation', visual.explanation));
      }
      box.appendChild(retry);
    };

    const retry = node('button', 'visual-quiz-retry', 'TRY AGAIN');
    retry.type = 'button';
    retry.addEventListener('click', reset);

    options.forEach((option) => {
      const button = node('button', 'visual-quiz-option', option.text);
      button.type = 'button';
      button.dataset.correct = option.correct ? '1' : '0';
      button.addEventListener('click', () => answer(button));
      buttons.push(button);
      listBox.appendChild(button);
    });
    box.appendChild(listBox);
    box.appendChild(status);
    out.push(box);
  }

  _image(out, visual) {
    if (!visual.url) return;
    const figure = node('figure', 'visual-image');
    const img = node('img');
    img.src = visual.url;
    img.alt = visual.alt || visual.title || 'Visual';
    img.loading = 'lazy';
    img.referrerPolicy = 'no-referrer';
    img.addEventListener('error', () => {
      figure.classList.add('failed');
      figure.replaceChildren(node('div', 'visual-image-error', 'IMAGE FAILED TO LOAD'));
    });
    figure.appendChild(img);
    if (visual.caption || visual.credit) {
      const figcaption = node('figcaption', 'visual-caption');
      if (visual.caption) figcaption.appendChild(node('div', null, visual.caption));
      if (visual.credit) figcaption.appendChild(node('div', 'visual-credit', visual.credit));
      figure.appendChild(figcaption);
    }
    out.push(figure);
  }
}
