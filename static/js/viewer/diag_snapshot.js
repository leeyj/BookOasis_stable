// Viewer diagnostic snapshot (3.2.3). Builds one plain object of layout numbers for the diagnostic log
// (remote_log.js). Numbers and setting keys only: never book text, titles, paths or book ids.
//
// Everything the snapshot reads comes in through `src`, so a test can pass plain objects instead of a DOM.
// Comic/PDF can be added later as another picker next to txtDiagSnapshot.

const MAX_BLOCKS = 5;
const MAX_BLOCK_SCAN = 3000;
const MAX_UA = 200;

const round2 = (n) => (Number.isFinite(n) ? Math.round(n * 100) / 100 : null);
const num = (v) => {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : null;
};

export function envSnapshot(win) {
  const vv = win && win.visualViewport;
  return {
    ua: String((win && win.navigator && win.navigator.userAgent) || '').slice(0, MAX_UA),
    vw: win ? win.innerWidth : null,
    vh: win ? win.innerHeight : null,
    vvw: vv ? round2(vv.width) : null,
    vvh: vv ? round2(vv.height) : null,
    vvs: vv ? round2(vv.scale) : null,
    dpr: win ? win.devicePixelRatio : null,
  };
}

function visibleBlockLefts(wrapper, contentArea) {
  if (!wrapper || !contentArea || !contentArea.querySelectorAll || !wrapper.getBoundingClientRect) return [];
  const wr = wrapper.getBoundingClientRect();
  const out = [];
  const els = contentArea.querySelectorAll('p, h1, h2, h3, h4, h5, h6, img, li, blockquote, pre');
  const limit = Math.min(els.length, MAX_BLOCK_SCAN);
  for (let i = 0; i < limit && out.length < MAX_BLOCKS; i += 1) {
    const r = els[i].getBoundingClientRect();
    if (r.width <= 0 && r.height <= 0) continue;
    if (r.right <= wr.left || r.left >= wr.right || r.bottom <= wr.top || r.top >= wr.bottom) continue;
    out.push({ i, l: round2(r.left - wr.left), t: round2(r.top - wr.top), w: round2(r.width) });
  }
  return out;
}

function firstFamily(fontFamily) {
  return String(fontFamily || '').split(',')[0].trim();
}

// src: { win, doc, wrapper, contentArea, storage, fmt, chunkIdx, chunkCount, open, advanceWidth, settings }
export function txtDiagSnapshot(event, src) {
  const { win, doc, wrapper, contentArea, storage } = src;
  const get = (k, d) => {
    try {
      const v = storage ? storage.getItem(k) : null;
      return v === null || v === undefined ? d : v;
    } catch (e) {
      return d;
    }
  };
  const cs = contentArea && win && win.getComputedStyle ? win.getComputedStyle(contentArea) : null;
  const chunkEl = contentArea ? contentArea.firstElementChild : null;
  const step = num(src.advanceWidth);
  const scrollLeft = wrapper ? wrapper.scrollLeft : null;
  const family = cs ? cs.fontFamily : '';
  let fontLoaded = null;
  try {
    const fam = firstFamily(family);
    if (doc && doc.fonts && doc.fonts.check && fam) fontLoaded = doc.fonts.check(`16px ${fam}`);
  } catch (e) {
    fontLoaded = null;
  }
  const s = src.settings || {};

  return {
    ev: String(event || ''),
    open: src.open || null,
    env: envSnapshot(win),
    fmt: {
      f: src.fmt === 'epub' ? 'epub' : 'txt',
      ci: src.chunkIdx,
      cn: src.chunkCount,
      cls: chunkEl ? String(chunkEl.className || '').slice(0, 80) : null,
      mode: get('viewer_scroll_mode', 'page'),
      step: get('comic_page_step', '1'),
      dir: get('comic_reading_direction', null),
      gap0: get('remove_2page_center_gap', '0'),
    },
    lay: wrapper ? {
      cw: wrapper.clientWidth,
      ch: wrapper.clientHeight,
      rw: wrapper.getBoundingClientRect ? round2(wrapper.getBoundingClientRect().width) : null,
      colW: cs ? cs.columnWidth : null,
      colG: cs ? cs.columnGap : null,
      colN: cs ? cs.columnCount : null,
      sw: contentArea && contentArea.style ? contentArea.style.width : null,
      sl: round2(scrollLeft),
      sW: wrapper.scrollWidth,
      st: round2(wrapper.scrollTop),
      sH: wrapper.scrollHeight,
      adv: step,
      page: step ? Math.round((scrollLeft / step) * 1000) / 1000 : null,
    } : null,
    blocks: visibleBlockLefts(wrapper, contentArea),
    font: {
      key: s.fontFamily || null,
      fam: String(family || '').slice(0, 120),
      st: doc && doc.fonts ? doc.fonts.status : null,
      ok: fontLoaded,
    },
    set: {
      fs: s.fontSize !== undefined ? s.fontSize : null,
      lh: s.lineHeight !== undefined ? s.lineHeight : null,
      ps: s.paragraphSpacing !== undefined ? s.paragraphSpacing : null,
      pad: [get('viewer_padding_top', '40'), get('viewer_padding_right', '20'), get('viewer_padding_bottom', '60'), get('viewer_padding_left', '20')].map(num),
      th: get('viewer_theme', 'dark'),
    },
  };
}
