from __future__ import annotations

PAN_ZOOM_HEAD = """
<style>
  body { background-color: #1f1f1f; color: #ececec; }
  .sat-card { background-color: #2b2b2b; border: 1px solid #3c3c3c; }
  #graph-viewport {
    width: 100%;
    height: 620px;
    overflow: hidden;
    position: relative;
    cursor: grab;
    user-select: none;
    background: radial-gradient(circle, #2a2a2a 1px, #191919 1px);
    background-size: 22px 22px;
    contain: strict;
  }
  #graph-viewport.dragging { cursor: grabbing; }
  #graph-canvas {
    position: absolute;
    top: 0;
    left: 0;
    transform-origin: 0 0;
    display: inline-block;
  }
  /* Évite le spam d'événements sur les éléments décoratifs ou internes */
  #graph-canvas .stage-columns,
  #graph-canvas .node text,
  #graph-canvas .node circle,
  #graph-canvas .edge-pill text {
    pointer-events: none;
  }
  #graph-canvas .node.step-node { cursor: pointer; }
  #graph-canvas .node.step-node:hover .node-box {
    stroke-width: 3.4;
    stroke: #fa9549;
  }
  #graph-canvas .edge-group { cursor: pointer; }
  #graph-canvas .edge-group.sink-edge { opacity: 0.48; }
  #graph-canvas svg.has-highlight .edge-group { opacity: 0.14; }
  #graph-canvas svg.has-highlight .node { opacity: 0.35; }
  #graph-canvas svg.has-highlight .edge-group.hl,
  #graph-canvas svg.has-highlight .edge-group.sink-edge.hl { opacity: 1; }
  #graph-canvas svg.has-highlight .edge-group.hl .edge-line { stroke-width: 3.2; }
  #graph-canvas svg.has-highlight .node.hl { opacity: 1; }
</style>
<script>
window.SatGraph = (() => {
  const s = {
    scale: 1,
    x: 24,
    y: 24,
    dragging: false,
    moved: false,
    sx: 0,
    sy: 0,
    pendingFit: false,
    observer: null,
    indexedSvg: null,
    nodesByKey: new Map(),
    edgesByNode: new Map(),
    highlighted: [],
    activeEl: null,
    pendingEl: null,
    hoverTimer: null,
  };

  const MIN_SCALE = 0.02;
  const MAX_SCALE = 5.0;
  const HOVER_DELAY_MS = 45;

  function els() {
    return {
      vp: document.getElementById('graph-viewport'),
      cv: document.getElementById('graph-canvas'),
      lbl: document.getElementById('graph-zoom-label'),
    };
  }

  function apply() {
    const { cv, lbl } = els();
    if (cv) cv.style.transform = `translate3d(${s.x}px, ${s.y}px, 0) scale(${s.scale})`;
    if (lbl) lbl.textContent = `${Math.round(s.scale * 100)}%`;
  }

  function cancelHoverTimer() {
    if (s.hoverTimer !== null) {
      clearTimeout(s.hoverTimer);
      s.hoverTimer = null;
    }
  }

  function clearHighlight() {
    cancelHoverTimer();
    const svg = s.indexedSvg || els().cv?.querySelector('svg');
    if (svg) svg.classList.remove('has-highlight');
    for (let i = 0; i < s.highlighted.length; i++) {
      s.highlighted[i].classList.remove('hl');
    }
    s.highlighted.length = 0;
    s.activeEl = null;
  }

  function ensureIndex(svg) {
    if (!svg || s.indexedSvg === svg) return;
    clearHighlight();
    s.indexedSvg = svg;
    s.pendingEl = null;
    s.nodesByKey = new Map();
    s.edgesByNode = new Map();

    svg.querySelectorAll('.node[data-node-key]').forEach((node) => {
      s.nodesByKey.set(node.dataset.nodeKey, node);
    });
    svg.querySelectorAll('.edge-group').forEach((eg) => {
      const src = eg.dataset.src;
      const dst = eg.dataset.dst;
      if (src) {
        if (!s.edgesByNode.has(src)) s.edgesByNode.set(src, []);
        s.edgesByNode.get(src).push(eg);
      }
      if (dst && dst !== src) {
        if (!s.edgesByNode.has(dst)) s.edgesByNode.set(dst, []);
        s.edgesByNode.get(dst).push(eg);
      }
    });
  }

  function applyHighlight(target) {
    const svg = els().cv?.querySelector('svg');
    if (!svg) return;
    ensureIndex(svg);

    // Retire uniquement les anciens éléments surlignés
    for (let i = 0; i < s.highlighted.length; i++) {
      s.highlighted[i].classList.remove('hl');
    }
    s.highlighted.length = 0;

    if (!target) {
      svg.classList.remove('has-highlight');
      s.activeEl = null;
      return;
    }

    const toHighlight = [];
    if (target.classList.contains('node') && target.dataset.nodeKey) {
      const k = target.dataset.nodeKey;
      toHighlight.push(target);
      const edges = s.edgesByNode.get(k) || [];
      for (let i = 0; i < edges.length; i++) {
        const eg = edges[i];
        toHighlight.push(eg);
        const otherKey = eg.dataset.src === k ? eg.dataset.dst : eg.dataset.src;
        const otherNode = s.nodesByKey.get(otherKey);
        if (otherNode) toHighlight.push(otherNode);
      }
    } else if (target.classList.contains('edge-group')) {
      toHighlight.push(target);
      const n1 = s.nodesByKey.get(target.dataset.src);
      const n2 = s.nodesByKey.get(target.dataset.dst);
      if (n1) toHighlight.push(n1);
      if (n2) toHighlight.push(n2);
    }

    if (toHighlight.length === 0) {
      svg.classList.remove('has-highlight');
      s.activeEl = null;
      return;
    }

    svg.classList.add('has-highlight');
    for (let i = 0; i < toHighlight.length; i++) {
      toHighlight[i].classList.add('hl');
      s.highlighted.push(toHighlight[i]);
    }
    s.activeEl = target;
  }

  function normalizeSvg() {
    const { cv } = els();
    if (!cv) return null;
    const svg = cv.querySelector('svg');
    if (!svg) return null;

    let w = 0;
    let h = 0;
    const vb = svg.viewBox?.baseVal;
    if (vb && vb.width > 0 && vb.height > 0) {
      w = vb.width;
      h = vb.height;
    } else if (typeof svg.getBBox === 'function') {
      const box = svg.getBBox();
      w = box.width;
      h = box.height;
    }
    if (w <= 1 || h <= 1) return null;

    if (svg.dataset.normalized !== '1') {
      svg.dataset.normalized = '1';
      svg.removeAttribute('width');
      svg.removeAttribute('height');
      svg.style.width = `${w}px`;
      svg.style.height = `${h}px`;
      svg.style.maxWidth = 'none';
      svg.style.display = 'block';
      ensureIndex(svg);
    }
    return { svg, w, h };
  }

  function fit() {
    const { vp } = els();
    const info = normalizeSvg();
    if (!vp || !info || vp.clientWidth <= 0 || vp.clientHeight <= 0) return false;

    const pad = 32;
    const vw = Math.max(100, vp.clientWidth - pad * 2);
    const vh = Math.max(100, vp.clientHeight - pad * 2);

    s.scale = Math.min(1.2, Math.max(MIN_SCALE, Math.min(vw / info.w, vh / info.h)));
    s.x = (vp.clientWidth - info.w * s.scale) / 2;
    s.y = (vp.clientHeight - info.h * s.scale) / 2;
    apply();
    return true;
  }

  function handleMutation() {
    const info = normalizeSvg();
    if (!info) return;
    if (s.pendingFit) {
      if (fit()) s.pendingFit = false;
    } else {
      apply();
    }
  }

  function init() {
    const { vp, cv } = els();
    if (!vp || !cv) return;

    if (!s.observer) {
      s.observer = new MutationObserver(() => requestAnimationFrame(handleMutation));
      s.observer.observe(cv, { childList: true, subtree: true });
    }

    if (vp.dataset.bound === '1') {
      handleMutation();
      return;
    }
    vp.dataset.bound = '1';

    vp.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = vp.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      const next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s.scale * factor));
      s.x = mx - (mx - s.x) * (next / s.scale);
      s.y = my - (my - s.y) * (next / s.scale);
      s.scale = next;
      apply();
    }, { passive: false });

    vp.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      s.dragging = true;
      s.moved = false;
      s.sx = e.clientX - s.x;
      s.sy = e.clientY - s.y;
      s.pendingEl = null;
      clearHighlight();
      vp.classList.add('dragging');
    });

    window.addEventListener('mousemove', (e) => {
      if (!s.dragging) return;
      const nx = e.clientX - s.sx;
      const ny = e.clientY - s.sy;
      if (Math.hypot(nx - s.x, ny - s.y) > 4) s.moved = true;
      s.x = nx;
      s.y = ny;
      apply();
    });

    window.addEventListener('mouseup', () => {
      if (!s.dragging) return;
      s.dragging = false;
      const { vp: curVp } = els();
      if (curVp) curVp.classList.remove('dragging');
    });

    vp.addEventListener('mouseover', (e) => {
      if (s.dragging) return;
      const target = e.target.closest('.node, .edge-group');
      if (target === s.pendingEl) return;
      s.pendingEl = target;
      cancelHoverTimer();

      if (!target) {
        if (s.activeEl !== null) clearHighlight();
        return;
      }

      s.hoverTimer = setTimeout(() => {
        s.hoverTimer = null;
        if (s.dragging || s.pendingEl !== target) return;
        if (target !== s.activeEl) applyHighlight(target);
      }, HOVER_DELAY_MS);
    });

    vp.addEventListener('mouseleave', () => {
      s.pendingEl = null;
      clearHighlight();
    });

    vp.addEventListener('click', (e) => {
      if (s.moved) {
        s.moved = false;
        return;
      }
      const node = e.target.closest('.node');
      if (!node || !node.id) return;
      const m = node.id.match(/STEP_(\d+)/);
      if (m && typeof emitEvent === 'function') {
        emitEvent('graph_step_click', { idx: parseInt(m[1], 10) });
      }
    });

    handleMutation();
  }

  function onRender(autoFit) {
    s.pendingFit = Boolean(autoFit);
    init();
    setTimeout(handleMutation, 40);
    setTimeout(handleMutation, 180);
  }

  function zoomBy(factor) {
    const { vp } = els();
    if (!vp) return;
    normalizeSvg();
    const cx = vp.clientWidth / 2;
    const cy = vp.clientHeight / 2;
    const next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s.scale * factor));
    s.x = cx - (cx - s.x) * (next / s.scale);
    s.y = cy - (cy - s.y) * (next / s.scale);
    s.scale = next;
    apply();
  }

  function reset() {
    normalizeSvg();
    s.scale = 1;
    s.x = 24;
    s.y = 24;
    apply();
  }

  return { init, onRender, apply, zoomBy, reset, fit };
})();
</script>
"""