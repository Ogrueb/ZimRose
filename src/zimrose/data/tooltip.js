/* ZimRose title tooltips (zimrose graft tooltips), GPL-3.0-or-later.
   Shows an element's title attribute in a script tooltip, because the Kiwix
   desktop reader shows the tooltip cursor but never the native tooltip.
   Links, images and iframes keep their native title. Delegated, so it also
   works inside hover popups that a page's own script moves around. Style it
   with #title-tooltip and #title-tooltip.on (see tooltip.css). */
(function () {
  var SEL = '[title]:not(a):not(img):not(iframe), [data-tt]';
  var tip, cur;
  function build() {
    if (tip) return tip;
    tip = document.createElement('div');
    tip.id = 'title-tooltip'; tip.setAttribute('role', 'tooltip');
    document.body.appendChild(tip);
    return tip;
  }
  // The box of the element as the reader shows it: an element clipped by an
  // overflow:hidden ancestor reports its full unclipped size, which would put
  // the tooltip far from what the reader sees. Intersect with the clipping
  // ancestors.
  function visibleRect(el) {
    var r = el.getBoundingClientRect(), l = r.left, t = r.top, rt = r.right, b = r.bottom;
    for (var p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
      var cs = getComputedStyle(p);
      if (cs.overflowX === 'visible' && cs.overflowY === 'visible') continue;
      var pr = p.getBoundingClientRect();
      if (cs.overflowX !== 'visible') { l = Math.max(l, pr.left); rt = Math.min(rt, pr.right); }
      if (cs.overflowY !== 'visible') { t = Math.max(t, pr.top); b = Math.min(b, pr.bottom); }
    }
    if (rt - l <= 0 || b - t <= 0) return r;
    return { left: l, top: t, right: rt, bottom: b, width: rt - l, height: b - t };
  }
  function hide() { if (tip) tip.className = ''; cur = null; }
  function show(el) {
    var t = el.getAttribute('title');
    if (t) { el.setAttribute('data-tt', t); el.removeAttribute('title'); }
    t = el.getAttribute('data-tt');
    if (!t) return;
    var d = build(); d.textContent = t; d.className = 'on'; d.style.left = '0px'; d.style.top = '0px';
    var r = visibleRect(el), w = d.offsetWidth, h = d.offsetHeight, vw = document.documentElement.clientWidth;
    var left = Math.max(4, Math.min(vw - w - 4, r.left + r.width / 2 - w / 2));
    var top = r.top - h - 6; if (top < 4) top = r.bottom + 6;
    d.style.left = left + 'px'; d.style.top = top + 'px';
    cur = el;
  }
  document.addEventListener('mouseover', function (e) {
    var el = e.target.closest ? e.target.closest(SEL) : null;
    if (el === cur) return;
    if (!el) { hide(); return; }
    show(el);
  });
  document.addEventListener('mouseout', function (e) { if (cur && !cur.contains(e.relatedTarget)) hide(); });
  window.addEventListener('scroll', hide, true);
  document.addEventListener('click', hide, true);
})();
