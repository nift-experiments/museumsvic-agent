(() => {
  'use strict';
  const form = document.getElementById('search-form');
  const statusEl = document.getElementById('search-status');
  const resultsEl = document.getElementById('results');
  const facetsEl = document.getElementById('search-facets');
  const pagerEl = document.getElementById('pagination');
  const fields = ['q', 'family', 'category', 'discipline', 'collection'];
  if (!form || !statusEl || !resultsEl) return;
  const params = new URLSearchParams(location.search);
  if (!params.has('q') && params.has('query')) params.set('q', params.get('query') || '');
  for (const name of fields) {
    const el = form.elements[name];
    if (el && params.has(name)) el.value = params.get(name) || '';
  }
  const pageSize = 20;
  const state = {q: '', family: '', category: '', discipline: '', collection: '', page: 1, totalPages: 1, total: 0};
  const label = f => ({items: 'Item', specimens: 'Specimen', species: 'Species', articles: 'Article'}[f] || f);
  function setStatus(text) { statusEl.textContent = text; }
  function render(data) {
    resultsEl.replaceChildren();
    facetsEl.replaceChildren();
    state.total = data.total;
    state.totalPages = Math.max(1, Math.ceil(data.total / data.per_page));
    state.page = data.page;
    setStatus(data.total ? `${data.total.toLocaleString()} matching record${data.total === 1 ? '' : 's'} · page ${data.page} of ${state.totalPages}` : 'No records matched those filters.');
    const facets = data.facets || {};
    for (const [kind, rows] of Object.entries(facets)) {
      for (const row of (rows || []).slice(0, 10)) {
        const url = new URL(location.href);
        url.searchParams.set(kind, row.value);
        url.searchParams.delete('page');
        const a = document.createElement('a');
        a.className = 'facet-chip';
        a.href = url.pathname + url.search;
        a.textContent = row.value + ' ';
        const b = document.createElement('b');
        b.textContent = Number(row.count).toLocaleString();
        a.appendChild(b);
        facetsEl.appendChild(a);
      }
    }
    for (const row of data.results || []) {
      const li = document.createElement('li');
      const meta = document.createElement('p');
      meta.className = 'result-meta';
      meta.textContent = [label(row.family), row.category, row.discipline, row.registration_number].filter(Boolean).join(' · ');
      const h2 = document.createElement('h2');
      h2.className = 'result-title';
      const a = document.createElement('a');
      a.href = row.url;
      if (row.title_html) a.innerHTML = row.title_html; else a.textContent = row.title;
      h2.appendChild(a);
      const summary = document.createElement('p');
      summary.className = 'result-summary';
      summary.textContent = row.summary || '';
      li.append(meta, h2, summary);
      resultsEl.appendChild(li);
    }
    renderPager();
  }
  function go(page) {
    const p = new URLSearchParams();
    for (const name of fields) { const v = (form.elements[name]?.value || '').trim(); if (v) p.set(name, v); }
    const url = `/search${p.toString() ? '?' + p.toString() : ''}`;
    history.replaceState(null, '', url);
    run(page);
  }
  function renderPager() {
    pagerEl.replaceChildren();
    if (state.totalPages <= 1) return;
    const add = (text, page, opts = {}) => {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = text;
      if (opts.current) b.setAttribute('aria-current', 'page');
      if (opts.disabled) b.disabled = true;
      b.addEventListener('click', () => { if (!opts.disabled && !opts.current) go(page); });
      pagerEl.appendChild(b);
    };
    add('← Previous', state.page - 1, {disabled: state.page <= 1});
    const start = Math.max(1, state.page - 2), end = Math.min(state.totalPages, state.page + 2);
    if (start > 1) add('1', 1);
    if (start > 2) pagerEl.appendChild(document.createTextNode('…'));
    for (let p = start; p <= end; p++) add(String(p), p, {current: p === state.page});
    if (end < state.totalPages - 1) pagerEl.appendChild(document.createTextNode('…'));
    if (end < state.totalPages) add(String(state.totalPages), state.totalPages);
    add('Next →', state.page + 1, {disabled: state.page >= state.totalPages});
  }
  async function run(page = 1) {
    setStatus('Searching…');
    resultsEl.replaceChildren();
    const p = new URLSearchParams();
    for (const name of fields) { const v = (form.elements[name]?.value || '').trim(); if (v) p.set(name, v); }
    p.set('page', String(Math.max(1, page)));
    p.set('per_page', String(pageSize));
    try {
      const res = await fetch('/api/search?' + p.toString(), {headers: {Accept: 'application/json'}});
      if (!res.ok) throw new Error(`Search service returned HTTP ${res.status}`);
      const data = await res.json();
      render(data);
    } catch (err) {
      setStatus(`Search is unavailable: ${err.message}. Static record pages and direct links remain available.`);
      pagerEl.replaceChildren();
    }
  }
  form.addEventListener('submit', ev => { ev.preventDefault(); go(1); });
  const initialPage = Math.max(1, parseInt(params.get('page') || '1', 10) || 1);
  run(initialPage);
})();
