/* ZimRose offline widgets (zimrose graft widgets), GPL-3.0-or-later.
   MediaWiki page widgets for ZIMs that carry no MediaWiki JavaScript, with no
   network and no library:
   - collapsibles (.mw-collapsible on tables and divs), starting in the live
     site's default state (collapsed when the markup says mw-collapsed), with
     MediaWiki's own toggle markup and classes;
   - PortableInfobox media tabs (.pi-media-collection, .pi-tab-link,
     .pi-media-collection-tab-content);
   - sortable tables (table.sortable) with MediaWiki's header classes
     (headerSort, headerSortUp, headerSortDown).
   A reader that runs no script shows everything expanded. Sorting is skipped
   for tables with row or column spans in the body. Elements that MediaWiki's
   own scripts already set up are left alone. */
(function () {
  'use strict';
  var d = document;
  function qa(root, sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); }
  function has(el, c) { return (' ' + el.className + ' ').indexOf(' ' + c + ' ') > -1; }
  function add(el, c) { if (!has(el, c)) el.className += ' ' + c; }
  function del(el, c) { el.className = (' ' + el.className + ' ').replace(' ' + c + ' ', ' ').replace(/^\s+|\s+$/g, ''); }

  function collapsibles() {
    qa(d, '.mw-collapsible').forEach(function (el) {
      if (has(el, 'mw-made-collapsible')) return;
      var tag = el.tagName.toLowerCase(), targets = [], host, i;
      var exp = el.getAttribute('data-expandtext') || 'show';
      var col = el.getAttribute('data-collapsetext') || 'hide';
      var tg = d.createElement('span'), a = d.createElement('a');
      tg.className = 'mw-collapsible-toggle mw-collapsible-toggle-default';
      tg.setAttribute('role', 'button'); tg.tabIndex = 0;
      a.className = 'mw-collapsible-text'; a.href = '#'; tg.appendChild(a);
      if (tag === 'table') {
        var row = el.rows[0];
        if (!row || !row.cells.length) return;
        host = row.cells[row.cells.length - 1];
        host.insertBefore(tg, host.firstChild);
        for (i = 1; i < el.rows.length; i++) targets.push(el.rows[i]);
      } else if (tag === 'div' || tag === 'span' || tag === 'p') {
        var content = null;
        for (i = 0; i < el.children.length; i++) if (has(el.children[i], 'mw-collapsible-content')) { content = el.children[i]; break; }
        if (!content) {
          content = d.createElement('div'); content.className = 'mw-collapsible-content';
          while (el.firstChild) content.appendChild(el.firstChild);
          el.appendChild(content);
        }
        el.insertBefore(tg, el.firstChild);
        targets.push(content);
      } else { return; }
      function set(collapsed) {
        targets.forEach(function (t) { t.style.display = collapsed ? 'none' : ''; });
        if (collapsed) { add(el, 'mw-collapsed'); del(tg, 'mw-collapsible-toggle-expanded'); add(tg, 'mw-collapsible-toggle-collapsed'); }
        else { del(el, 'mw-collapsed'); del(tg, 'mw-collapsible-toggle-collapsed'); add(tg, 'mw-collapsible-toggle-expanded'); }
        a.textContent = collapsed ? exp : col;
        tg.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      }
      function flip(e) { e.preventDefault(); e.stopPropagation(); set(!has(el, 'mw-collapsed')); }
      tg.addEventListener('click', flip);
      tg.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') flip(e); });
      add(el, 'mw-made-collapsible');
      set(has(el, 'mw-collapsed'));
    });
  }

  function tabs() {
    qa(d, '.pi-media-collection').forEach(function (box) {
      if (box.getAttribute('data-zimrose-tabs')) return;
      box.setAttribute('data-zimrose-tabs', '1');
      var links = qa(box, '.pi-tab-link'), panes = qa(box, '.pi-media-collection-tab-content');
      links.forEach(function (l) {
        l.addEventListener('click', function () {
          var id = l.getAttribute('data-pi-tab');
          links.forEach(function (x) { del(x, 'current'); });
          panes.forEach(function (p) { del(p, 'current'); if (p.id === id) add(p, 'current'); });
          add(l, 'current');
        });
      });
    });
  }

  function num(s) {
    var t = s.replace(/[\s, $%]/g, '');
    return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(t) ? parseFloat(t) : null;
  }

  function sortables() {
    qa(d, 'table.sortable').forEach(function (t) {
      if (has(t, 'jquery-tablesorter')) return;
      var hr = t.rows[0];
      if (!hr || !hr.cells.length) return;
      var i, j, hc = [], pos = 0;
      for (i = 0; i < hr.cells.length; i++) {
        if (hr.cells[i].tagName.toLowerCase() !== 'th') return;
        if (hr.cells[i].rowSpan > 1) return;
        hc.push({ th: hr.cells[i], col: pos }); pos += hr.cells[i].colSpan;
      }
      var rows = [], parent = null;
      for (i = 1; i < t.rows.length; i++) {
        var r = t.rows[i];
        if (r.parentNode.tagName.toLowerCase() === 'tfoot') continue;
        if (parent && r.parentNode !== parent) return;
        parent = r.parentNode;
        for (j = 0; j < r.cells.length; j++) if (r.cells[j].rowSpan > 1 || r.cells[j].colSpan > 1) return;
        if (r.cells.length !== pos) return;
        rows.push(r);
      }
      if (rows.length < 2) return;
      add(t, 'jquery-tablesorter');
      hc.forEach(function (h) {
        if (has(h.th, 'unsortable') || h.th.colSpan > 1) return;
        add(h.th, 'headerSort'); h.th.tabIndex = 0;
        function go() {
          var asc = !has(h.th, 'headerSortUp');
          hc.forEach(function (x) { del(x.th, 'headerSortUp'); del(x.th, 'headerSortDown'); });
          add(h.th, asc ? 'headerSortUp' : 'headerSortDown');
          var keys = rows.map(function (r, n) {
            var c = r.cells[h.col], v = c.getAttribute('data-sort-value');
            var s = (v !== null ? v : c.textContent).replace(/^\s+|\s+$/g, '');
            return { r: r, n: n, s: s, x: num(s) };
          });
          var numeric = keys.every(function (k) { return k.s === '' || k.x !== null; });
          keys.sort(function (p, q) {
            var c;
            if (numeric) { c = (p.s === '' ? -Infinity : p.x) - (q.s === '' ? -Infinity : q.x); if (c !== c) c = 0; }
            else c = p.s.toLowerCase().localeCompare(q.s.toLowerCase());
            if (c === 0) return p.n - q.n;
            return asc ? c : -c;
          });
          keys.forEach(function (k) { parent.appendChild(k.r); });
        }
        h.th.addEventListener('click', function (e) { if (e.target.tagName.toLowerCase() === 'a') return; go(); });
        h.th.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
      });
    });
  }

  function run() {
    var de = d.documentElement;
    try { de.className = de.className.replace(/\bclient-nojs\b/, 'client-js'); } catch (e) {}
    try { collapsibles(); } catch (e) {}
    try { tabs(); } catch (e) {}
    try { sortables(); } catch (e) {}
  }
  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', run); else run();
})();
